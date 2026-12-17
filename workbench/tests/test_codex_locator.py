"""Synthetic installations. Never start a discovered executable or use a real user's profile."""
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench import codex_locator as locator
from workbench.codex_stdio import Unavailable


@unittest.skipUnless(os.name == "nt", "Windows executable discovery")
class WindowsLocator(unittest.TestCase):
    def setUp(self):
        # Hosted Windows can spell TEMP with an 8.3 alias. Build the synthetic
        # profile and expected paths from the same physical directory as cwd.
        folder = self.enterContext(TemporaryDirectory(prefix="新用户 R12 "))
        self.home = Path(folder).resolve(strict=True)
        self.local = self.home / "Local"
        self.prefix = self.home / "Roaming/npm"
        self.standalone = self.local / "Programs/OpenAI/Codex/bin/codex.exe"
        self.current = self.home / ".codex/packages/standalone/current/bin/codex.exe"
        self.enterContext(patch.dict(os.environ, {
            "USERPROFILE": str(self.home), "LOCALAPPDATA": str(self.local),
            "APPDATA": str(self.prefix.parent), "PATH": "", "SCIAUTO_CODEX_EXE": "",
        }))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected launch")))

    def binary(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sys.executable, path)
        return str(path)

    def rejects(self, expected):
        with self.assertRaises(Unavailable) as exc:
            locator.locate()
        self.assertEqual(exc.exception.status, expected)
        self.assertNotIn(str(self.home), str(exc.exception))

    def test_standalone_and_explicit_precedence(self):
        self.binary(self.current)
        self.assertEqual(locator.locate(), (str(self.current), "standalone"))
        self.binary(self.standalone)
        self.assertEqual(locator.locate(), (str(self.standalone), "standalone"))
        manual = self.binary(self.home / "自定义 版本/codex.exe")
        os.environ["SCIAUTO_CODEX_EXE"] = manual
        self.assertEqual(locator.locate(), (manual, "custom"))

    def test_bad_pin_never_falls_back(self):
        self.binary(self.standalone)
        bad = self.home / "bad/codex.exe"
        bad.parent.mkdir()
        bad.write_text("not executable")
        for value in (str(bad), str(bad.with_suffix(".cmd")), str(self.home / "unknown/codex.exe"),
                      r"\\server\share\codex.exe", r"\\?\C:\tools\codex.exe", r".\codex.exe",
                      r"C:codex.exe", str(bad) + ":codex.exe", str(bad) + " --arg"):
            with self.subTest(value=value):
                os.environ["SCIAUTO_CODEX_EXE"] = value
                self.rejects("cli_invalid")

    def test_native_payload_must_be_a_pe_executable(self):
        self.standalone.parent.mkdir(parents=True)
        for signature, flags in ((b"PE\0\0", 0x2002), (b"XX\0\0", 2), (b"PE\0\0", 0)):
            with self.subTest(signature=signature, flags=flags):
                self.standalone.write_bytes(b"MZ" + bytes(58) + (64).to_bytes(4, "little") +
                                            signature + bytes(18) + flags.to_bytes(2, "little"))
                self.rejects("cli_invalid")

    def test_native_install_resolves_local_junction_and_rejects_unc(self):
        target = self.home / "releases/v1"
        exe = self.binary(target / "codex.exe")
        self.standalone.parent.mkdir(parents=True)
        original = Path.lstat

        def fake_link(path):
            if path == self.standalone.parent:
                return type("Junction", (), {"st_file_attributes": 0x400})
            return original(path)

        with patch.object(Path, "lstat", fake_link):
            with patch("os.readlink", return_value="\\\\?\\" + str(target)):
                self.assertEqual(locator.locate(), (exe, "standalone"))
            with patch("os.readlink", return_value=r"\\?\UNC\hostname\share"):
                self.rejects("cli_invalid")

    def test_legacy_and_split_npm_native_packages(self):
        self.prefix.mkdir(parents=True)
        (self.prefix / "codex.cmd").write_text("exit /b 77")
        (self.prefix / "codex.ps1").write_text("throw 'not an executable'")
        self.rejects("cli_missing")
        scoped = self.prefix / "node_modules/@openai"
        platform = "codex-win32-x64/vendor/x86_64-pc-windows-msvc"
        for suffix in ("codex/node_modules/@openai/" + platform + "/bin/codex.exe",
                       platform + "/codex/codex.exe",
                       "codex/vendor/x86_64-pc-windows-msvc/codex/codex.exe"):
            with self.subTest(suffix=suffix):
                target = scoped / suffix
                self.binary(target)
                self.assertEqual(locator.locate(), (str(target), "npm"))
                target.unlink()

    def test_custom_prefix_with_ps1_and_path_exe(self):
        prefix = self.home / "Node Tools"
        prefix.mkdir()
        os.environ["PATH"] = f'".\\";;"{prefix}"'
        (prefix / "codex.ps1").touch()
        native = self.binary(prefix / "node_modules/@openai/codex/vendor/x86_64-pc-windows-msvc/bin/codex.exe")
        self.assertEqual(locator.locate(), (native, "npm"))
        exe = self.binary(prefix / "codex.exe")
        self.assertEqual(locator.locate(), (exe, "path"))

    def test_dont_search_working_directory_or_network(self):
        self.binary(self.home / "codex.exe")
        os.environ["PATH"] = ";.;relative;" + str(self.home) + r";\\server\share"
        with patch.object(Path, "cwd", return_value=self.home):
            self.rejects("cli_missing")

    def test_skip_implicit_project_and_node_bin(self):
        project = self.home / "workspace"
        first = self.binary(project / "tools/codex.exe")
        second = self.binary(self.home / "npm_project/node_modules/.bin/codex.exe")
        good = self.binary(self.home / "user tools/codex.exe")
        os.environ["PATH"] = ";".join(str(Path(p).parent) for p in (first, second, good))
        with patch.object(Path, "cwd", return_value=project):
            self.assertEqual(locator.locate(), (good, "path"))

    def test_installed_package_cannot_redirect_into_project(self):
        project = self.home / "workspace"
        evil = Path(self.binary(project / "injected/codex.exe"))
        npm = self.prefix / "node_modules/@openai/codex/vendor/x86_64-pc-windows-msvc/bin/codex.exe"
        resolve = locator._resolve

        def redirect(candidate):
            return evil if candidate in (self.standalone, npm) else resolve(candidate)

        with patch.object(Path, "cwd", return_value=project), patch.object(locator, "_resolve", redirect):
            self.rejects("cli_missing")

    def test_project_appdata_cannot_supply_a_cli(self):
        project = self.home / "workspace"
        os.environ["APPDATA"] = str(project / "roaming")
        self.binary(project / "roaming/npm/node_modules/@openai/codex/vendor/x86_64-pc-windows-msvc/bin/codex.exe")
        with patch.object(Path, "cwd", return_value=project):
            self.rejects("cli_missing")

    def test_normal_npm_profile_is_usable_from_home(self):
        native = self.binary(self.prefix / "node_modules/@openai/codex/vendor/x86_64-pc-windows-msvc/bin/codex.exe")
        with patch.object(Path, "cwd", return_value=self.home):
            self.assertEqual(locator.locate(), (native, "npm"))

    def test_stale_or_inaccessible_path_does_not_hide_next_install(self):
        first = Path(self.binary(self.home / "blocked/codex.exe"))
        good = self.binary(self.home / "working/codex.exe")
        os.environ["PATH"] = str(first.parent) + ";" + str(Path(good).parent)
        original = Path.open

        def limited(path, *args, **kwargs):
            if path == first:
                raise PermissionError()
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", limited):
            self.assertEqual(locator.locate(), (good, "path"))

    def test_access_denied_is_not_missing(self):
        self.binary(self.standalone)
        with patch.object(Path, "open", side_effect=PermissionError()):
            self.rejects("cli_denied")

    def test_desktop_requires_current_profile_registration(self):
        exe = self.binary(self.home / "Store/app/resources/codex.exe")
        with patch.object(locator, "_desktop_paths", return_value=[Path(exe)]) as registry:
            self.rejects("cli_missing")
            registry.assert_not_called()
            with patch.object(locator, "_native_profile", return_value=True):
                self.assertEqual(locator.locate(), (exe, "desktop"))


@unittest.skipIf(os.name == "nt", "POSIX executable discovery")
class PosixLocator(unittest.TestCase):
    def test_which_requires_an_absolute_command(self):
        with patch("shutil.which", return_value="/opt/bin/codex"):
            self.assertEqual(locator.locate(), ("/opt/bin/codex", "path"))
        with patch("shutil.which", return_value="./codex"), self.assertRaises(Unavailable):
            locator.locate()
