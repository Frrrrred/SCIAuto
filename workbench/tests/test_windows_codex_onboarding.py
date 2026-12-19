"""Windows first run in a clean child profile. No user settings, credentials or HTTP.

The C# test double is a console executable, so discovery must find, launch and
handshake with it through Windows pipes. Its catalogue and account are synthetic.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
CONFIG = 'openai_base_url = "http://127.0.0.1:15721/v1"\n'
CHECKS = ["initialize", "initialized", "modelProvider/list", "getAuthStatus"]

# -I prevents user site packages, PYTHONPATH and the working directory from
# affecting imports. The application only sees the test's environment.
PROBE = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from workbench.cc_official import discover
from workbench.cc_switch_client import CCSwitchConnection
assert Path.home().resolve() == Path.cwd().parent.resolve()
conn = CCSwitchConnection('127.0.0.1', 15721, app_type='codex', provider='official',
                          stack_enabled=True, official_home=(Path.home()/'.cc-switch').resolve())
details = {}
status, choices = discover(conn, refresh=True, details=details)
print(json.dumps([status, [model.id for model in choices], details]))
"""

APP_SERVER = r"""
using System;
using System.Collections.Generic;
using System.IO;
using System.Web.Script.Serialization;

class OfflineCodex {
    static int Main(string[] args) {
        if (args.Length == 1 && args[0] == "--version") {
            Console.WriteLine("codex-cli 0.178.0");
            return 0;
        }
        if (args.Length == 0 || args[0] != "app-server") return 1;
        var home = Environment.GetEnvironmentVariable("CODEX_HOME")
            ?? Path.Combine(Environment.GetEnvironmentVariable("USERPROFILE"), ".codex");
        var json = new JavaScriptSerializer();
        string line;
        while ((line = Console.ReadLine()) != null) {
            var request = json.Deserialize<Dictionary<string, object>>(line);
            var method = (string)request["method"];
            File.AppendAllText(Path.Combine(home, "steps.txt"), method + "\n");
            object result;
            switch (method) {
                case "initialize": result = new { userAgent = "fixture" }; break;
                case "initialized": continue;
                case "modelProvider/list":
                    bool native = Array.IndexOf(args, "stdio://") >= 0;
                    var provider = new { id = "openai", baseUrl = native ? null : "http://127.0.0.1:15721/v1",
                                         canEdit = false, settings = new { type = "openai" } };
                    result = new { defaultProviderId = "openai", data = new[] { provider } };
                    break;
                case "getAuthStatus":
                    var flags = (Dictionary<string, object>)request["params"];
                    if ((bool)flags["includeToken"] || (bool)flags["refreshToken"]) return 2;
                    bool loggedIn = File.Exists(Path.Combine(home, "signed-in.fixture"));
                    result = new { authMethod = loggedIn ? "chatgpt" : null };
                    break;
                case "account/read":
                    if ((bool)((Dictionary<string, object>)request["params"])["refreshToken"]) return 2;
                    result = new { requiresOpenaiAuth = true, account = new {
                        type = "chatgpt", email = "synthetic@example.test", planType = "plus" } };
                    break;
                case "model/list":
                    result = new { data = new[] {
                        new { model = "fixture-visible", hidden = false },
                        new { model = "fixture-hidden", hidden = true } } };
                    break;
                default: return 3; // No inference or login operations.
            }
            Console.WriteLine(json.Serialize(new { id = request["id"], result }));
        }
        return 0;
    }
}
"""


@unittest.skipUnless(os.name == "nt", "Native Windows CLI discovery and process isolation")
class WindowsOnboarding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        if not cls.compiler.is_file():
            return
        folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.exe = folder / "codex.exe"
        source = folder / "OfflineCodex.cs"
        source.write_text(APP_SERVER, encoding="ascii")
        subprocess.run([str(cls.compiler), "/nologo", "/platform:x64", "/r:System.Web.Extensions.dll",
                        "/out:" + str(cls.exe), str(source)], cwd=folder, check=True, timeout=30)

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "全新 Windows 用户"
        self.local = self.home / "AppData/Local"
        self.workspace = self.home / "科研 项目"
        self.roaming = self.home / "AppData/Roaming"
        self.codex = self.home / "配置 目录"
        self.config = self.codex / "config.toml"
        self.install = self.local / "Programs/OpenAI/Codex/bin/codex.exe"
        temp = self.local / "Temp"
        for folder in (self.codex, self.roaming, temp, self.workspace, self.home / ".cc-switch"):
            folder.mkdir(parents=True)
        self.env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT")}
        self.env.update(USERPROFILE=str(self.home), LOCALAPPDATA=str(self.local),
                        APPDATA=str(self.roaming), CODEX_HOME=str(self.codex),
                        PATH=str(self.local / "bin"), TEMP=str(temp), TMP=str(temp))

    def place_cli(self, path):
        if not self.compiler.is_file():
            self.skipTest("Requires the Windows .NET Framework compiler")
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.exe, path)

    def check(self, status, stage, source=None, *, models=(), steps=()):
        probe = subprocess.run([sys.executable, "-ISB", "-X", "utf8", "-c", PROBE, str(REPO)],
                               cwd=self.workspace, env=self.env, capture_output=True, timeout=60)
        self.assertEqual(probe.returncode, 0, probe.stderr.decode("utf8", "replace"))
        actual, ids, details = json.loads(probe.stdout)
        self.assertEqual((actual, ids), (status, list(models)))
        self.assertEqual((details["stage"], details.get("source")), (stage, source))
        self.assertNotIn(self.home.name, json.dumps(details, ensure_ascii=False))
        log = self.codex / "steps.txt"
        self.assertEqual(log.read_text().splitlines() if log.exists() else [], list(steps))

    def test_first_start_without_cli_or_config(self):
        self.check("cli_missing", "cli")
        self.assertFalse(self.config.exists())

    def test_opt_in_native_without_proxy_or_config(self):
        self.place_cli(self.install)
        (self.home / ".cc-switch").rmdir()
        (self.codex / "signed-in.fixture").touch()
        code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from workbench.provider_hub import ProviderHub
hub = ProviderHub(credentials_dir=Path.home() / "sciauto-fixture")
gw = hub.configure_ccswitch({"nativeCodex": True})["gateway"]
print(json.dumps(gw["nativeCodex"]))
"""
        probe = subprocess.run([sys.executable, "-ISB", "-X", "utf8", "-c", code, str(REPO)],
                               cwd=self.workspace, env=self.env, capture_output=True, timeout=60)
        self.assertEqual(probe.returncode, 0, probe.stderr.decode("utf8", "replace"))
        data = json.loads(probe.stdout)
        self.assertNotIn(b"@example.test", probe.stdout)
        self.assertEqual((data["status"], data["source"]), ("ready", "standalone"))
        self.assertEqual(len(data["models"]), 1)
        self.assertRegex(data["models"][0]["id"], r"^ccs-via-official--~native~[0-9a-f]{16}~fixture-visible$")
        self.assertEqual((self.codex / "steps.txt").read_text().splitlines(), CHECKS + ["account/read", "model/list"])
        self.assertFalse(self.config.exists())
        self.assertFalse((self.home / ".cc-switch").exists())

    def test_first_start_before_configuration(self):
        self.place_cli(self.install)
        self.check("config_missing", "config", "standalone")
        self.assertFalse(self.config.exists())

    def test_invalid_configuration_does_not_launch(self):
        self.place_cli(self.install)
        self.config.write_text("[broken", encoding="utf8")
        self.check("config_invalid", "config", "standalone")
        self.assertEqual(self.config.read_text(), "[broken")

    def test_relative_config_stays_bound_in_ephemeral_working_directory(self):
        self.place_cli(self.install)
        self.env["CODEX_HOME"] = os.path.relpath(self.codex, self.workspace)
        self.config.write_text(CONFIG, encoding="utf8")
        self.check("login_required", "auth", "standalone", steps=CHECKS)

    def test_locked_executable_reports_access_denied(self):
        self.place_cli(self.install)
        self.config.write_text(CONFIG, encoding="utf8")
        # Windows refuses CreateProcess while the image is open for writing.
        with self.install.open("r+b"):
            self.check("cli_denied", "launch", "standalone")

    def test_current_directory_cannot_supply_a_cli(self):
        self.place_cli(self.workspace / "codex.exe")
        self.env["PATH"] = os.pathsep.join([".", str(self.workspace)])
        self.config.write_text(CONFIG, encoding="utf8")
        self.check("cli_missing", "cli")

    def test_no_chatgpt_login_stops_before_catalog(self):
        self.place_cli(self.install)
        self.config.write_text(CONFIG, encoding="utf-8-sig")
        self.check("login_required", "auth", "standalone", steps=CHECKS)

    def test_default_codex_home_and_custom_exe(self):
        self.codex = self.home / ".codex"
        self.codex.mkdir()
        self.env.pop("CODEX_HOME")
        binary = self.local / "自定义 CLI/codex.exe"
        self.place_cli(binary)
        self.env["SCIAUTO_CODEX_EXE"] = str(binary)
        (self.codex / "config.toml").write_text(CONFIG, encoding="utf8")
        (self.codex / "signed-in.fixture").touch()
        self.check("ready", "catalog", "custom", models=["fixture-visible"], steps=CHECKS + ["model/list"])

    def test_npm_launcher_only_on_path_uses_native_package(self):
        npm = self.home / "全局 npm"
        binary = npm / "node_modules/@openai/codex/node_modules/@openai/codex-win32-x64"
        self.place_cli(binary / "vendor/x86_64-pc-windows-msvc/bin/codex.exe")
        (npm / "codex.cmd").write_text("@exit /b 99\n", encoding="ascii")
        self.env["PATH"] = str(npm)
        self.config.write_text(CONFIG, encoding="utf8")
        (self.codex / "signed-in.fixture").touch()
        self.check("ready", "catalog", "npm", models=["fixture-visible"], steps=CHECKS + ["model/list"])
