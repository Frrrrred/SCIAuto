"""Offline release-info contracts. Never inspect the user's installation or projects."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import local_backend


class ReleaseIdentity(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SCIAUTO_DESKTOP_STATE=str(self.state)))
        self.profile = self.state / "setup-profile.json"
        self.lib = SimpleNamespace(endpoint=None)

    def snapshot(self):
        # A caller must not be able to label a regular install as an isolated trial.
        return local_backend.Library.release_info_rpc(
            self.lib, args={"isolatedTrial": True, "applicationCommit": "f"*40}
        )["runtime"]

    def test_trial_uses_only_the_bound_build_and_never_the_global_profile(self):
        self.profile.write_text(json.dumps({"applicationCommit": "d"*40, "wheelSHA256": "e"*64}))
        self.lib._trial_build = {"applicationCommit": "a"*40, "wheelSHA256": "b"*64, "extra": "secret"}
        with patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1"), \
                patch.object(Path, "read_text", side_effect=AssertionError("trial read setup")), \
                patch.object(Path, "exists", side_effect=AssertionError("trial probed host")):
            data = self.snapshot()
        self.assertTrue(data["isolatedTrial"])
        self.assertEqual(data["buildSource"], "trial")
        self.assertEqual(data["engineMode"], "trial")
        self.assertEqual(data["applicationCommit"], "a"*40)
        self.assertEqual(data["wheelSha256"], "b"*64)
        self.assertFalse(data["containerMode"])
        self.assertNotIn("secret", json.dumps(data))

    def test_invalid_trial_fields_cannot_fall_back_to_installation(self):
        self.profile.write_text(json.dumps({"applicationCommit": "d"*40, "wheelSHA256": "e"*64}))
        for binding in (None, {}, {"applicationCommit": "0"*40, "wheelSHA256": "0"*64},
                        {"applicationCommit": "a"*39, "wheelSHA256": "f"*65},
                        {"applicationCommit": "x"*40, "wheelSHA256": "g"*64},
                        {"applicationCommit": ["private"], "wheelSHA256": "secret"}):
            with self.subTest(binding=binding):
                self.lib._trial_build = binding
                data = self.snapshot()
                self.assertTrue(data["isolatedTrial"])
                self.assertEqual((data["applicationCommit"], data["wheelSha256"]), ("", ""))

    def test_setup_profile_is_an_install_record_and_allows_missing_legacy_commit(self):
        profile = {"mode": "local-python", "applicationCommit": "c"*40, "wheelSHA256": "b"*64}
        for expected in ("c"*40, ""):
            with self.subTest(expected=expected):
                self.profile.write_text(json.dumps(profile), encoding="utf-8-sig")
                data = self.snapshot()
                self.assertFalse(data["isolatedTrial"])
                self.assertEqual(data["buildSource"], "setup-profile")
                self.assertEqual(data["applicationCommit"], expected)
                self.assertEqual(data["wheelSha256"], "b"*64)
                self.assertEqual(data["engineMode"], "local-python")
                profile.pop("applicationCommit", None)

    def test_legacy_platform_roots_are_resolved_inside_the_fixture(self):
        for platform, key, default, suffix in (
            ("nt", "LOCALAPPDATA", "AppData/Local", "SCIAuto/state"),
            ("posix", "XDG_STATE_HOME", ".local/state", "sciauto-desktop"),
        ):
            for explicit in (True, False):
                path = self.state / (key if explicit else default)
                dest = path / suffix
                dest.mkdir(parents=True)
                (dest / "setup-profile.json").write_text(json.dumps({"applicationCommit": "A"*40}))
                fake_os = SimpleNamespace(name=platform, environ={key: str(path)} if explicit else {})
                with self.subTest(platform=platform, explicit=explicit), \
                        patch.object(local_backend, "os", fake_os), patch.object(Path, "home", return_value=self.state):
                    self.assertEqual(self.snapshot()["applicationCommit"], "a"*40)

    def test_regular_snapshot_preserves_registered_bridge_and_container_mode(self):
        self.lib._host_pair = object()
        with patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1"), patch.object(Path, "exists", return_value=False):
            data = self.snapshot()
        self.assertTrue(data["hostPairBridged"])
        self.assertTrue(data["containerMode"])
        self.assertEqual(data["engineMode"], "local-docker")
        self.assertEqual(data["buildSource"], "unknown")

    def test_missing_or_invalid_profile_is_not_a_verified_local_build(self):
        for contents in (None, "not json", "[]", '{"applicationCommit":"secret","wheelSHA256":42}'):
            with self.subTest(contents=contents):
                if contents is not None:
                    self.profile.write_text(contents)
                data = self.snapshot()
                self.assertFalse(data["isolatedTrial"])
                self.assertEqual((data["applicationCommit"], data["wheelSha256"]), ("", ""))
                self.assertNotIn("secret", json.dumps(data))
