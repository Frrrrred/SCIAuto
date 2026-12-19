"""Desktop updates stay offline until explicitly requested. Never contact a real service."""
import base64
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Lock
from types import SimpleNamespace
from unittest import TestCase, mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import local_backend
from sciauto import public_http


API = "https://api.github.com/repos/Frrrrred/SCIAuto/releases"
WEB = "https://github.com/Frrrrred/SCIAuto/releases"
FILES = ["SCIAuto-1.0.0-windows-x64" + ext for ext in
         (".exe", "-offline.exe", "-quick.zip", "-offline-quick.zip")] + ["SHA256SUMS"]
NOW = 1_800_000_000


def release(tag="v1.0.0-r17"):
    assets = [dict(name=name, id=n, state="uploaded", size=400 if name == "SHA256SUMS" else 7_000_000,
                   browser_download_url=f"{WEB}/download/{tag}/{name}", url=f"{API}/assets/{n}",
                   digest="sha256:"+str(n)*64) for n, name in enumerate(FILES, 1)]
    return dict(id=17, tag_name=tag, draft=False, prerelease=False, published_at="2020-01-02T00:00:00Z",
                html_url=f"{WEB}/tag/{tag}", url=f"{API}/17", assets=assets)


class UpdateTests(TestCase):
    def setUp(self):
        self.library = SimpleNamespace(endpoint=None)
        self.state = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, SCIAUTO_DESKTOP_STATE=str(self.state)))
        self.dns = self.enterContext(mock.patch.object(public_http, "public_addresses", return_value=("192.0.2.2",)))
        self.proxy = self.enterContext(mock.patch.object(public_http, "configured_proxy", return_value="http://proxy.test"))
        self.connect = self.enterContext(mock.patch.object(public_http, "connection"))
        self.conn = self.connect.return_value.__enter__.return_value
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.headers = {"Content-Type":"application/json; charset=utf-8"}
        self.send(release())

    def send(self, payload):
        self.reply.read.return_value = json.dumps(payload).encode()

    def request(self, op="check-update", args=None):
        return local_backend.Library.release_info_rpc(self.library, "private-project", op, args or {})["update"]

    def test_startup_and_trial_are_offline_even_if_snapshot_contains_arbitrary_args(self):
        self.assertEqual(self.request("snapshot", {"op":"check-update"})["status"], "unchecked")
        self.dns.assert_not_called()
        self.library._trial_build = {}
        self.assertFalse(self.request("snapshot")["assets"])
        with self.assertRaises(ValueError):
            self.request()
        self.dns.assert_not_called()

    def test_unknown_identity_or_legacy_install_never_offers_a_download(self):
        (self.state/"setup-profile.json").write_text(json.dumps({
            "mode":"local-python", "applicationCommit":"a224062abe514e82703a5abd93b0b8b803fed300",
            "wheelSHA256":"b"*64, "version":"1.0.0", "currentTag":"v1.0.0-r3"}))
        result = self.request()
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["latestTag"], "v1.0.0-r17")
        self.assertFalse(result["assets"])
        self.assertFalse(result["releaseUrl"])

    def test_no_untrusted_network_target_or_caller_identity(self):
        for args in ({"url":"https://elsewhere.test"}, {"currentTag":"v1.0.0-r1"}, {"force":True}):
            with self.assertRaises(ValueError):
                self.request(args=args)
        self.dns.assert_not_called()
        self.request()
        self.proxy.assert_called_once_with("api.github.com")
        self.connect.assert_called_once_with("api.github.com", ("192.0.2.2",), 443, "http://proxy.test")
        args, kwargs = self.conn.request.call_args
        self.assertEqual(args, ("GET", "/repos/Frrrrred/SCIAuto/releases/latest"))
        self.assertEqual(set(kwargs), {"headers"})
        self.assertNotIn("private-project", str(kwargs))
        self.assertFalse({"authorization", "cookie"} & {k.lower() for k in kwargs["headers"]})

    def test_only_a_higher_official_desktop_revision_offers_a_download(self):
        with mock.patch("local_update.current_tag", return_value="v1.0.0-r16"):
            for tag in ("v1.0.0-r2", "v1.0.0-r13", "v1.0.0-r16"):
                self.send(release(tag))
                result = self.request()
                self.assertEqual(result["status"], "current")
                self.assertFalse(result["releaseUrl"])
                self.assertFalse(result["assets"])
            self.send(release())
            result = self.request()
            self.assertEqual(result["status"], "available")
            self.assertEqual(set(result["assets"]), set(FILES))
            self.assertEqual(result["releaseUrl"], WEB+"/tag/v1.0.0-r17")

    def test_packaged_build_does_not_offer_its_own_release_or_a_downgrade(self):
        import local_update as updates

        revision = int(updates.TAG.fullmatch(updates.BUILD_TAG)[1])
        self.assertEqual(revision, 20)
        self.assertEqual(updates.BUILD_TAG, updates.release_catalog.WINDOWS_TAG)
        native = Path(__file__).resolve().parents[2]/"release/desktop/DesktopRevision.cs"
        self.assertIn(f'const string Tag = "{updates.BUILD_TAG}";', native.read_text("utf-8"))
        profile = dict(mode="local-python", version=updates.VERSION,
                       applicationCommit="a"*40, wheelSHA256="b"*64)
        (self.state/"setup-profile.json").write_text(json.dumps(profile))
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(updates, "_owned", return_value=True):
            for number in (16, 19, revision, revision+1):
                tag = f"v{updates.VERSION}-r{number}"
                self.send(release(tag))
                result = self.request()
                self.assertEqual(result["currentTag"], updates.BUILD_TAG)
                self.assertEqual(result["status"], "available" if number > revision else "current")
                self.assertEqual(result["releaseUrl"], WEB+"/tag/"+tag if number > revision else "")

    def test_draft_preview_unknown_family_and_invalid_release_metadata_block(self):
        for part in ({"draft": True}, {"prerelease": True}, {"prerelease":0}, {"published_at":None},
                     {"published_at":"2100-01-01T00:00:00Z"}, {"html_url":"https://elsewhere.test"},
                     {"url":API.replace("/Frrrrred/", "/other/")+"/17"},
                     {"assets":release()["assets"][:-1]}, {"assets":release()["assets"]*2},
                     release("v2.0.0-r17"), release("v1.0.0-r017"), release("v1.0.0-r18-rc1")):
            self.send(release() | part)
            with self.subTest(part=list(part)), mock.patch("local_update.current_tag", return_value="v1.0.0-r16"):
                result = self.request()
                self.assertEqual(result["status"], "invalid")
                self.assertFalse(result["latestTag"])
                self.assertFalse(result["assets"])

    def test_forged_unfinished_or_undigested_assets_block_the_update(self):
        for changes in (dict(size=0), dict(size=True), dict(state="starter"), dict(id=2),
                        dict(name="../other"), dict(digest=None), dict(digest="sha256:"+"0"*64),
                        dict(browser_download_url=WEB+"/download/v1.0.0-r13/"+FILES[0]),
                        dict(browser_download_url="https://github.com.attacker.test/asset"),
                        dict(url=API+"/assets/2")):
            body = release()
            body["assets"][0].update(changes)
            self.send(body)
            with self.subTest(changes=changes):
                self.assertEqual(self.request()["status"], "invalid")

    def test_redirect_access_denied_truncated_json_and_bad_response_do_not_leak(self):
        for status, data in ((302, b""), (403, b"private"), (200,b"["), (200,b"null"),
                             (200,b'{"name": "private"}'), (200,b"X"*600000)):
            self.reply.status = status
            self.reply.read.return_value = data
            result = self.request()
            self.assertIn(result["status"], ("offline","invalid"))
            self.assertFalse(result["assets"])
            self.assertNotIn("private", json.dumps(result))
        self.assertEqual(self.conn.request.call_count, 6)

    def test_rate_limits_back_off_until_deadline_then_allow_one_explicit_refresh(self):
        cases = [(429, {}, 60),
                 (403, {"Retry-After": "17"}, 17),
                 (403, {"Retry-After": "19", "X-RateLimit-Reset": str(NOW + 400)}, 19),
                 (403, {"X-RateLimit-Remaining": "0"}, 60),
                 (403, {"x-ratelimit-remaining": " 0 ", "X-RateLimit-Reset": str(NOW + 31)}, 31),
                 (429, {"Retry-After": formatdate(NOW + 78, usegmt=True)}, 78),
                 (429, {"Retry-After": "private", "x-ratelimit-reset": str(NOW + 25)}, 25),
                 (429, {"Retry-After": None, "X-RateLimit-Reset": "unknown"}, 60),
                 (429, {"Retry-After": "0", "X-RateLimit-Reset": str(NOW - 4)}, 60),
                 (429, {"Retry-After": "999999"}, 3600)]
        with mock.patch("local_update.time.time", return_value=NOW) as clock, \
                mock.patch("local_update.current_tag", return_value="v1.0.0-r16"):
            for status, headers, seconds in cases:
                with self.subTest(status=status, headers=headers):
                    self.library = SimpleNamespace(endpoint=None)
                    self.conn.request.reset_mock()
                    self.reply.read.reset_mock()
                    self.dns.reset_mock()
                    clock.return_value = NOW
                    self.reply.status = status
                    self.reply.headers = headers
                    self.reply.read.return_value = b"private"
                    result = self.request()
                    self.assertEqual(result["status"], "limited")
                    self.assertFalse(result["cached"] or result["assets"] or result["releaseUrl"])
                    self.assertEqual(result["retryAfterSeconds"], seconds)
                    self.assertEqual(result["retryAt"], NOW + seconds)
                    self.assertNotIn("private", json.dumps(result))
                    clock.return_value = NOW + seconds - 0.01
                    for op in ("check-update", "snapshot", "check-update"):
                        blocked = self.request(op)
                        self.assertEqual((blocked["status"], blocked["retryAfterSeconds"]), ("limited", 1))
                        self.assertTrue(blocked["cached"])
                        self.assertEqual(blocked["checkedAt"], NOW)
                    clock.return_value = NOW + seconds
                    self.assertEqual(self.request("snapshot")["status"], "unchecked")
                    self.assertEqual(self.dns.call_count, 1)
                    self.assertEqual(self.conn.request.call_count, 1)
                    self.reply.read.assert_not_called()
                    self.reply.headers = {"Content-Type": "application/json"}
                    self.reply.status = 200
                    self.send(release())
                    refreshed = self.request()
                    self.assertEqual(refreshed["status"], "available")
                    self.assertNotIn("retryAt", refreshed)
                    self.assertEqual(self.conn.request.call_count, 2)

    def test_forbidden_without_rate_limit_evidence_allows_manual_retry(self):
        for headers in ({}, {"X-RateLimit-Remaining": "4"}, {"X-RateLimit-Reset": str(NOW + 77)},
                        {"Retry-After": "private"}, {"X-RateLimit-Remaining": "private"}):
            self.reply.status = 403
            self.reply.headers = headers
            self.reply.read.return_value = b"private"
            result = self.request()
            self.assertEqual(result["status"], "offline")
            self.assertNotIn("retryAfterSeconds", result)
            self.assertNotIn("private", json.dumps(result))
        self.assertEqual(self.conn.request.call_count, 5)
        self.reply.read.assert_not_called()

    def test_rate_limit_keeps_only_last_success_and_still_validates_after_expiry(self):
        with mock.patch("local_update.time.time", return_value=NOW) as clock, \
                mock.patch("local_update.current_tag", return_value="v1.0.0-r16"):
            self.assertEqual(self.request()["status"], "available")
            clock.return_value = NOW + 5
            self.reply.status = 403
            self.reply.headers["Retry-After"] = "7"
            limited = self.request()
            self.assertEqual((limited["status"], limited["lastSuccessAt"]), ("limited", NOW))
            self.assertFalse(limited["latestTag"] or limited["assets"] or limited["releaseUrl"])
            clock.return_value = NOW + 12
            self.reply.status = 200
            self.send(release() | {"prerelease": True})
            failed = self.request()
            self.assertEqual((failed["status"], failed["lastSuccessAt"]), ("invalid", NOW))
            self.assertEqual(self.conn.request.call_count, 3)

    def test_no_stale_success_after_expiry_clock_reversal_or_offline_retry(self):
        with mock.patch("local_update.current_tag", return_value="v1.0.0-r16"), \
             mock.patch("local_update.time.time", return_value=NOW) as clock:
            first = self.request()
            self.assertEqual(first["lastSuccessAt"], NOW)
            first["assets"].clear()
            cached = self.request("snapshot")
            self.assertTrue(cached["cached"])
            self.assertEqual(set(cached["assets"]), set(FILES))
            for now in (NOW+3600, NOW-10):
                clock.return_value = now
                self.assertEqual(self.request("snapshot")["status"], "unchecked")
            self.assertEqual(self.conn.request.call_count, 1)
            clock.return_value = NOW+3601
            self.dns.side_effect = TimeoutError("private details")
            failed = self.request()
            self.assertEqual((failed["status"], failed["lastSuccessAt"]), ("offline", NOW))
            self.assertFalse(failed["latestTag"])
            self.assertFalse(self.request("snapshot")["releaseUrl"])
            self.assertNotIn("private", json.dumps(failed))

    def test_ownership_record_must_match_the_running_build(self):
        import local_update as updates
        prefix = self.state/"venv"
        exe = prefix/"Scripts/python.exe"
        installed = prefix/"Lib/site-packages"
        module = installed/"frontend/local_update.py"
        module.parent.mkdir(parents=True)
        module.write_bytes(b"test package")
        record = installed/"sciauto-1.0.0.dist-info/RECORD"
        record.parent.mkdir()
        sha = base64.urlsafe_b64encode(hashlib.sha256(module.read_bytes()).digest()).rstrip(b"=").decode()
        record.write_bytes(f"frontend/local_update.py,sha256={sha},12\n".encode())
        profile = dict(version="1.0.0", mode="local-python", venvPython=str(exe),
                       installedRecordSHA256=hashlib.sha256(record.read_bytes()).hexdigest(),
                       applicationCommit="f"*40, wheelSHA256="b"*64)
        with mock.patch.object(updates, "__file__", str(module)), \
             mock.patch.object(sys, "executable", str(exe)), mock.patch.object(sys, "prefix", str(prefix)), \
             mock.patch.object(sys, "platform", "win32"):
            self.assertEqual(updates.current_tag(profile), updates.BUILD_TAG)
            for changes in (dict(mode="local-docker"), dict(version="9"), dict(installedRecordSHA256="a"*64),
                            dict(venvPython="elsewhere"), dict(applicationCommit="0"*40), dict(wheelSHA256="")):
                self.assertFalse(updates.current_tag(profile | changes))
            module.write_bytes(b"stale module")
            self.assertFalse(updates.current_tag(profile))

    def test_custom_workbench_state_and_overlapping_clicks_do_not_block_snapshots(self):
        import local_update
        profile = {"mode":"local-python", "version":"1.0.0", "venvPython":"private"}
        (self.state/"setup-profile.json").write_text(json.dumps(profile))
        with mock.patch.dict(os.environ, SCIAUTO_DESKTOP_STATE="",
                             SCIAUTO_BROWSER_URL_FILE=str(self.state/"browser-url")):
            self.assertEqual(local_backend._release_setup_profile(), profile)

        first, waiting = Event(), Event()
        lock = Lock()
        class ObservedLock:
            def __enter__(self):
                if lock.locked():
                    waiting.set()
                lock.acquire()

            def __exit__(self, *unused):
                lock.release()

        def latest():
            first.set()
            if not waiting.wait(5):
                raise TimeoutError("Missing concurrent check")
            return "v1.0.0-r17"

        self.library._desktop_updates = local_update.UpdateCheck()
        self.library._desktop_updates.lock = ObservedLock()
        with mock.patch.object(local_update, "_latest", side_effect=latest) as fetch, \
             mock.patch.object(local_update, "current_tag", return_value="v1.0.0-r16"), \
             ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(self.request)
            self.assertTrue(first.wait(5))
            self.assertEqual(self.request("snapshot")["status"], "unchecked")
            b = pool.submit(self.request)
            self.assertEqual(a.result()["status"], "available")
            self.assertEqual(b.result(), a.result())
            fetch.assert_called_once_with()

    def test_duplicate_json_keys_cannot_turn_a_preview_into_an_update(self):
        payload = json.dumps(release()).encode()
        self.reply.read.return_value = b'{"prerelease":true,' + payload[1:]
        self.assertEqual(self.request()["status"], "invalid")
