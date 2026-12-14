import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

for _entry in (str(_REPO_PATH), str(_FE_PATH), str(_FE_PATH / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import local_images
from local_backend import Library
from workbench.provider_hub import ProviderHub


class V15ImageProviderHubBridgeTests(unittest.TestCase):
    def test_unconfigured_status_exposes_empty_model_and_sanitized_hub_candidates_and_use_hub_binds_without_key_leak(self):
        from image_slot_test_support import isolated_slots

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(isolated_slots(tmp))
        hub = ProviderHub(credentials_dir=tmp / "creds")
        # Save an enabled openai_compatible provider directly into ProviderHub store
        secret_key = "sk-hub-secret-never-echo-9876543210"
        hub._save_store(
            [
                {
                    "id": "lab-img-gw",
                    "name": "课题组多模态网关",
                    "protocol": "openai_compatible",
                    "baseUrl": "https://img-gw.example.edu/v1",
                    "apiKey": secret_key,
                    "enabled": True,
                    "models": [
                        {"slug": "gpt-image-1", "label": "GPT Image 1"},
                        {"slug": "flux-1-schnell", "label": "FLUX.1 Schnell"},
                    ],
                },
                {
                    "id": "claude-only",
                    "name": "Claude 直连",
                    "protocol": "anthropic_compatible",
                    "baseUrl": "https://api.anthropic.com",
                    "apiKey": "sk-ant-secret-11112222",
                    "enabled": True,
                    "models": [{"slug": "claude-sonnet-4-5", "label": "Claude Sonnet 4.5"}],
                },
            ]
        )

        lib = Library(tmp / "projects", [])
        lib._provider_hub = hub
        lib.create("图像网关桥接测试")

        with patch.dict("os.environ", {"SCIAUTO_IMAGES_API_KEY": ""}), patch(
            "sciauto.image_credentials.revision", return_value=None
        ), patch("local_openai_images.read", return_value=None):
            st0 = local_images.provider_status(lib)["providerStatus"]
            self.assertFalse(st0["configured"])
            self.assertEqual("", st0["model"], "Unconfigured status must not pretend 'gpt-image-2' is active")
            self.assertIn("hubCandidates", st0)
            self.assertEqual(1, len(st0["hubCandidates"]), "Only enabled openai_compatible channels should appear")
            cand = st0["hubCandidates"][0]
            self.assertEqual("lab-img-gw", cand["id"])
            self.assertEqual("课题组多模态网关", cand["name"])
            self.assertEqual("https://img-gw.example.edu/v1", cand["baseUrl"])
            self.assertNotIn(secret_key, repr(st0), "Plaintext API key must NEVER appear in providerStatus")

            # Bind ProviderHub channel in 1 click via op='use-hub' without passing apiKey from frontend
            st1 = lib.image_provider(
                "use-hub",
                {
                    "providerId": "lab-img-gw",
                    "model": "gpt-image-1",
                    "admitRoute": True,
                },
            )
            self.assertTrue(st1["configured"])
            self.assertEqual("https://img-gw.example.edu/v1", st1["baseUrl"])
            self.assertEqual("gpt-image-1", st1["model"])
            self.assertEqual("lab-img-gw", st1.get("hubProviderId"))
            self.assertEqual("admitted", st1["dispatchStatus"])
            self.assertNotIn(secret_key, repr(st1))

            # Quality persistence via set-quality works seamlessly alongside hub binding
            st2 = lib.image_provider("set-quality", {"quality": "high"})
            self.assertEqual("high", st2["quality"])
            self.assertEqual("lab-img-gw", st2.get("hubProviderId"))


if __name__ == "__main__":
    unittest.main()
