"""Offline checks for the native install helper. Never invokes an installer."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from release.desktop import mac_dependencies as deps


class MacDependencies(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.state = self.home / "Library/Application Support/SCIAuto"
        self.state.mkdir(parents=True)
        self.python = self.state / "venv/bin/python"
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        self.enterContext(mock.patch.object(Path, "home", return_value=self.home))
        self.enterContext(mock.patch.object(deps.platform, "mac_ver", return_value=("15.8.3", (), "")))
        self.enterContext(mock.patch.object(deps.platform, "machine", return_value="arm64"))
        self.enterContext(mock.patch.object(deps.sys, "platform", "darwin"))
        self.enterContext(mock.patch.object(deps.sys, "executable", str(self.python)))
        self.profile = {"mode":"local-python", "managedVenv":True, "venvDir":str(self.python.parent.parent),
                        "venvPython":str(self.python), "basePython":str(self.python)}
        self.exec = self.enterContext(mock.patch.object(deps, "run", side_effect=self.fake))
        self.save()

    def fake(self, *args, **kwargs):
        if args[0] == "/usr/bin/curl":
            Path(args[args.index("-o")+1]).write_bytes(b"test-payload")

    def save(self, **options):
        (self.state / "setup-profile.json").write_text(json.dumps(dict(self.profile, **options)))

    def test_no_download_for_incompatible_or_untrusted_target(self):
        for kwargs in ({"mode":"local-docker"}, {"managedVenv":False}, {"venvPython":str(self.home/"python")},
                       {"venvDir":str(self.home)}, {"basePython":str(self.home / "foreign")}):
            self.save(**kwargs)
            self.assertEqual(deps.install("typst", self.state), "unavailable")
        self.save()
        self.assertEqual(deps.install("docker", self.state), "unavailable")
        self.assertEqual(deps.install("r", self.home), "unavailable")
        with mock.patch.object(deps.platform, "mac_ver", return_value=("13.5", (), "")):
            self.assertEqual(deps.install("r", self.state), "unavailable")
        self.exec.assert_not_called()

    def test_arm_and_compatibility_boundary(self):
        with mock.patch.object(deps.platform, "machine", return_value="x86_64"):
            self.assertFalse(deps.supported("r"))
        with mock.patch.object(deps.sys, "platform", "linux"):
            self.assertFalse(deps.supported("typst"))
        with mock.patch.object(deps.platform, "mac_ver", return_value=("14.0", (), "")):
            self.assertTrue(deps.supported("r"))

    def test_untrusted_venv_name_or_wrong_parent_refused_even_if_interpreter_matches(self):
        for root in (self.home / "venv", self.state / "somewhere"):
            python = root / "bin/python"
            python.parent.mkdir(parents=True)
            python.touch()
            self.save(venvDir=str(root), venvPython=str(python), basePython=str(python))
            with mock.patch.object(deps.sys, "executable", str(python)):
                self.assertEqual(deps.install("typst", self.state), "unavailable")
        self.exec.assert_not_called()

    def test_total_download_deadline_applies_to_all_mirrors(self):
        with mock.patch.object(deps, "monotonic", side_effect=[0, 299, 300]):
            self.exec.side_effect = subprocess.TimeoutExpired("curl", 300)
            self.assertEqual(deps.install("xelatex", self.state), "error")
        self.exec.assert_called_once()
        self.assertGreater(self.exec.call_args.kwargs["timeout"], 1)

    def test_rejects_redirected_venv_bin(self):
        with mock.patch.object(Path, "is_symlink", side_effect=[False, True]):
            self.assertEqual(deps.install("typst", self.state), "unavailable")
        self.exec.assert_not_called()

    def test_checksum_failure_never_reaches_installation(self):
        for tool in deps.PACKAGES:
            self.assertEqual(deps.install(tool, self.state), "error")
        self.assertEqual([c.args[0] for c in self.exec.call_args_list], ["/usr/bin/curl"] * 3)

    def stub_downloads(self):
        digest = sha256(b"test-payload").hexdigest()
        return mock.patch.dict(deps.PACKAGES, {k:(digest, urls) for k, (_, urls) in deps.PACKAGES.items()})

    def test_typst_only_installs_pinned_local_wheel_in_venv(self):
        with self.stub_downloads():
            self.assertEqual(deps.install("typst", self.state), "installed")
        get, bootstrap, pip, verify = [c.args for c in self.exec.call_args_list]
        self.assertIn("import typst", verify[-1])
        self.assertIn("=https", get)
        self.assertIn("ensurepip", bootstrap)
        self.assertEqual(pip[0], self.python)
        for flag in ("--no-index", "--require-virtualenv", "--no-deps"):
            self.assertIn(flag, pip)
        self.assertTrue(str(pip[-1]).endswith("arm64.whl"))
        self.assertFalse(Path(pip[-1]).exists())

    def test_silent_rejection_if_signature_fails_before_system_prompt(self):
        def reject(*args, **kwargs):
            self.fake(*args)
            if args[0] == "/usr/sbin/pkgutil":
                raise subprocess.CalledProcessError(1, args)
        self.exec.side_effect = reject
        with self.stub_downloads():
            self.assertEqual(deps.install("r", self.state), "error")
        self.assertEqual(len(self.exec.call_args_list), 2)

    def test_cancelled_admin_prompt_is_not_success(self):
        with self.stub_downloads(), mock.patch.object(deps, "admin_install", return_value="cancelled") as prompt:
            self.assertEqual(deps.install("xelatex", self.state), "cancelled")
            self.assertEqual(self.exec.call_args_list[-1].args[0], "/usr/sbin/pkgutil")
            self.assertTrue(prompt.call_args.args[0].name.endswith(".pkg"))
            self.assertEqual(prompt.call_args.args[1], sha256(b"test-payload").hexdigest())

    def test_staging_uses_fixed_admin_program_and_verifies_copied_pkg(self):
        command = deps.admin_command(Path("/tmp/验收 路径'a/R.pkg"), "b"*64)
        self.assertIn("/usr/bin/shasum", command)
        self.assertLess(command.index("/usr/bin/shasum"), command.index("/usr/sbin/installer"))
        self.assertIn("-target /", command)
        with self.assertRaises(ValueError):
            deps.admin_command(Path("x"), "bad")

    def test_fetch_failure_retries_verified_mirror(self):
        def retry(*args, **kwargs):
            if len(self.exec.call_args_list) == 1:
                raise subprocess.TimeoutExpired(args, 1)
            return self.fake(*args)
        self.exec.side_effect = retry
        with self.stub_downloads(), mock.patch.object(deps, "admin_install", return_value="installed"):
            self.assertEqual(deps.install("r", self.state), "installed")
        self.assertIn("cran.r-project.org", self.exec.call_args_list[1].args[-1])


class AdminPrompt(TestCase):
    def test_prompt_reports_cancellation_and_rejects_unknown_output(self):
        with mock.patch.object(subprocess, "run") as invoked:
            for output, expected in (("installed", "installed"), ("cancelled", "cancelled"), ("", "error")):
                invoked.return_value.stdout = output + "\n"
                self.assertEqual(deps.admin_install(Path("/tmp/test.pkg"), "e"*64), expected)
                args, options = invoked.call_args
                self.assertEqual(args[0][0], "/usr/bin/osascript")
                for key in ("text", "check", "capture_output"):
                    self.assertIs(options[key], True)
