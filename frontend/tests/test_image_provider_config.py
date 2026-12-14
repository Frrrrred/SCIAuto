"""Offline configuration contracts using a synthetic hub and an in-memory secret sink."""
from threading import Lock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, call, patch

import local_images as images


DEFAULT = "https://api.openai.com"
BASE = "https://pictures.example/v1"
HUB = {"id": "lab", "protocol": "openai_compatible", "baseUrl": BASE + "/", "apiKey": " hub-fixture "}


class ImageProviderConfigTests(TestCase):
    def setUp(self):
        self.lib = object()
        self.records = [HUB.copy()]
        self.lock = Lock()
        def load():
            self.assertTrue(self.lock.locked())
            return {"providers": self.records}
        hub = SimpleNamespace(_lock=self.lock, _load_store=load)
        self.resolve = self.enterContext(patch.object(images, "_resolve_provider_hub", return_value=hub))
        self.saved = self.enterContext(patch.object(images, "_saved_provider", return_value=None))
        self.manage = self.enterContext(patch.object(images.local_image_secrets, "manage"))
        self.status = self.enterContext(patch.object(images, "provider_status", return_value={"providerStatus": {"ok": True}}))
        policy = images.route_policy
        self.verify = self.enterContext(patch.object(policy, "require_verified_image_provider",
                                                    wraps=policy.require_verified_image_provider))

    def configure(self, op, fields=None):
        self.assertEqual(images.configure_provider(self.lib, op, fields), {"ok": True})
        self.status.assert_called_with(self.lib)

    def assert_saved(self, url, model, key, flag, provider=""):
        self.manage.assert_called_with(self.lib, "save", config=(url, model, key, flag), hub_provider_id=provider)
        self.assertIs(type(self.manage.call_args.kwargs["config"][3]), int)
        self.verify.assert_called_with(url, model, allow_custom=bool(flag or url != DEFAULT or model != images.MODEL))

    def test_status_and_settings_return_only_the_refreshed_status(self):
        observed = Mock()
        observed.attach_mock(self.manage, "manage")
        observed.attach_mock(self.status, "status")
        self.configure("status")
        self.configure("migrate")
        self.configure("clear")
        self.configure("set-quality", {"quality": "  HiGh "})
        self.assertEqual(observed.mock_calls, [
            call.status(self.lib), call.manage(self.lib, "migrate"), call.status(self.lib),
            call.manage(self.lib, "clear"), call.status(self.lib),
            call.manage(self.lib, "set-quality", quality="high"), call.status(self.lib)])
        self.saved.assert_not_called()
        self.verify.assert_not_called()

    def test_bad_inputs_do_not_access_the_hub_or_saved_keys(self):
        for op, fields, msg in [
            ("save", [], "无效的图像"), ("other", {}, "无效的图像"), ("set-quality", None, "画质设置"),
            ("set-quality", {"quality": "unknown"}, "不支持"), ("set-quality", {}, "不支持"),
            ("use-hub", None, "参数无效"), ("use-hub", {"providerId": "  "}, "请选择"),
            ("save", {"baseUrl": "file://example"}, "请输入有效"), ("save", {"endpoint": "https://"}, "请输入有效"),
        ]:
            with self.subTest(op=op, fields=fields), self.assertRaisesRegex(ValueError, msg):
                self.configure(op, fields)
        self.resolve.assert_not_called()
        self.saved.assert_not_called()
        self.verify.assert_not_called()
        self.manage.assert_not_called()

    def test_manual_defaults_alias_precedence_normalization_and_custom_model(self):
        self.configure("save", {"apiKey": "  abcd "})
        self.assert_saved(DEFAULT, images.MODEL, b"abcd", 0)
        self.configure("save", {"apiKey": "abcd", "admitRoute": True})
        self.assert_saved(DEFAULT, images.MODEL, b"abcd", 1)
        self.configure("save", {"apiKey": "abcd", "model": " " + "x"*121})
        self.assert_saved(DEFAULT, "x"*120, b"abcd", 0)
        self.configure("save", {"apiKey": "x"*4096, "endpoint": " "+BASE+"//images/generations/// "})
        self.assert_saved(BASE, images.MODEL, b"x"*4096, 0)
        self.configure("save", {"apiKey": "abcd", "endpoint": BASE, "baseUrl": "http://localhost:8881/"})
        self.assert_saved("http://localhost:8881", images.MODEL, b"abcd", 0)
        self.saved.assert_not_called()

    def test_manual_reuse_requires_a_blank_input_and_a_configured_saved_key(self):
        self.saved.return_value = {"configured": True, "api_key": " kept-fixture "}
        self.configure("save", {"apiKey": "   "})
        self.saved.assert_called_once_with(self.lib, include_key=True)
        self.assert_saved(DEFAULT, images.MODEL, b"kept-fixture", 0)
        for key in ("abc", "a bcd", "a\nbcd", "非ASCII", "x"*4097):
            with self.assertRaisesRegex(ValueError, "有效的 API Key"):
                self.configure("save", {"apiKey": key})
        self.saved.assert_called_once()
        for saved in (None, {}, {"configured": False, "api_key": "hidden"}, {"configured": True}):
            self.saved.return_value = saved
            with self.assertRaisesRegex(ValueError, "有效的 API Key"):
                self.configure("save", {})
        self.manage.assert_called_once()

    def test_manual_route_is_verified_before_any_saved_secret_read(self):
        for url in ("http://pictures.example", "https://169.254.169.254", "https://a6api.example"):
            with self.subTest(url=url), self.assertRaises(PermissionError):
                self.configure("save", {"baseUrl": url, "admitRoute": True})
        self.saved.assert_not_called()
        self.manage.assert_not_called()
        self.status.assert_not_called()

    def test_hub_uses_the_first_eligible_record_and_prefers_image_models(self):
        self.records[:0] = [None, {**HUB, "id": "other"}, {**HUB, "enabled": False}, {**HUB, "protocol": "other"}]
        chosen = self.records[-1]
        self.records.append({**HUB, "apiKey": "wrong-fixture"})
        for slug in ("image", "Flux", "DALL", "SDXL", "Kolors", "CogView"):
            chosen["models"] = [None, {}, {"slug": "chat"}, {"slug": " "+slug+"-1 "}, {"slug": "image-2"}]
            self.configure("use-hub", {"providerId": " lab ", "apiKey": "ignored-fixture"})
            self.assert_saved(BASE, slug+"-1", b"hub-fixture", 1, "lab")
        self.configure("use-hub", {"providerId": "lab", "model": " "+"a"*121, "admitRoute": False})
        self.assert_saved(BASE, "a"*120, b"hub-fixture", 0, "lab")
        self.saved.assert_not_called()

    def test_hub_fallback_and_manual_only_generation_suffix(self):
        self.records[0].update(models=[{"slug": "first"}, {"slug": "next"}], baseUrl=BASE+"/images/generations/")
        self.configure("use-hub", {"providerId": "lab"})
        self.assert_saved(BASE+"/images/generations", "first", b"hub-fixture", 1, "lab")
        self.records[0].update(models=None, baseUrl=DEFAULT)
        self.configure("use-hub", {"providerId": "lab", "admitRoute": False})
        self.assert_saved(DEFAULT, images.MODEL, b"hub-fixture", 0, "lab")

    def test_missing_or_invalid_hub_cannot_use_manual_credentials(self):
        fields = {"providerId": "lab", "apiKey": "ignored-fixture"}
        for changes, error in [
            ({"id": "other"}, "未找到"), ({"protocol": "other"}, "未找到"), ({"enabled": False}, "未找到"),
            ({"baseUrl": "file://lab", "apiKey": ""}, "地址格式"),
            ({"baseUrl": "http://pictures.example", "apiKey": "a bcd"}, "缺少有效密钥"),
            ({"apiKey": ""}, "缺少有效密钥"),
        ]:
            self.records[:] = [{**HUB, **changes}]
            with self.assertRaisesRegex(ValueError, error):
                self.configure("use-hub", fields)
        self.resolve.return_value = None
        with self.assertRaisesRegex(ValueError, "未启用"):
            self.configure("use-hub", fields)
        self.verify.assert_not_called()
        self.saved.assert_not_called()
        self.manage.assert_not_called()

    def test_hub_cannot_admit_a_blocked_route_or_publish_a_failed_save(self):
        self.records[0]["baseUrl"] = "http://pictures.example"
        with self.assertRaises(PermissionError):
            self.configure("use-hub", {"providerId": "lab"})
        self.manage.assert_not_called()
        self.manage.side_effect = OSError("offline")
        with self.assertRaises(OSError):
            self.configure("save", {"apiKey": "abcd"})
        self.status.assert_not_called()


class ImageProviderStatusTests(TestCase):
    def test_hub_status_does_not_return_an_api_key_or_probe_the_service(self):
        hub = Mock()
        hub.status.return_value = {"customProviders": [dict(HUB, hasApiKey=True, apiKeyMasked="***")]}
        lib = SimpleNamespace(_provider_hub=hub)
        with patch.object(images, "_provider_source", return_value=("none", DEFAULT, images.MODEL, None)):
            status = images.configure_provider(lib, "status", {})
        hub.status.assert_called_once_with(live_probe=False)
        self.assertFalse(status["configured"])
        self.assertEqual(status["hubCandidates"][0]["apiKeyMasked"], "***")
        self.assertNotIn("hub-fixture", repr(status))
