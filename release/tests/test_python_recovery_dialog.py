"""Exercise the Windows wizard's real Python subprocess boundary with a disposable launcher."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _LayoutTempDir


SETUP = r"""
import json, sys
from pathlib import Path
state = Path(sys.argv[sys.argv.index("--state") + 1])
case = (state / "case").read_text()
with (state / "calls").open("a", encoding="utf8") as f:
    print(json.dumps(sys.argv[1:]), file=f)
if "--recover-environment" in sys.argv and case in ("allow", "incomplete"):
    if case == "allow":
        profile = json.loads((state / "setup-profile.json").read_text(encoding="utf-8-sig"))
        print(json.dumps(profile))
    sys.exit(0)
receipt = dict(error="environment_conflict", message="依赖冲突，原环境已保留。", recoveryId="a"*64)
if case == "bad-id":
    receipt["recoveryId"] = "A"*64
if case == "other":
    receipt["error"] = "invalid_setup"
if case == "extra":
    receipt["unexpected"] = True
if case == "trace":
    print("Traceback (most recent call last):\n  File 'private.py'\nValueError: 请检查安装目录", file=sys.stderr)
    sys.exit(1)
if case == "noise":
    print("stale")
if case == "warning":
    print("additional error", file=sys.stderr)
if case == "control":
    receipt["message"] += "\nUnexpected"
line = json.dumps(receipt)
if case == "duplicate":
    line = '{"error":"other",' + line[1:]
print(line)
sys.exit(2 if case == "wrong-code" else 23)
"""


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class PythonRecoveryDialog(unittest.TestCase):
    def test_recovery_requires_consent_and_reuses_exact_settings(self):
        repo = Path(__file__).resolve().parents[2]
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with _LayoutTempDir() as temporary:
            work = Path(temporary)
            for dll in (repo / "third_party/webview2").glob("*.dll"):
                shutil.copyfile(dll, work / dll.name)
            exe = work / "Offer.exe"
            subprocess.run([compiler, "/nologo", "/codepage:65001", "/platform:x64", "/main:RecoveryTest",
                            "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
                            *["/r:" + str(dll) for dll in work.glob("Microsoft.*.dll")],
                            "/out:" + str(exe), *desktop_dependencies(), repo / "release/desktop/Desktop.cs",
                            Path(__file__).with_suffix(".cs")], check=True, timeout=45)
            (work / "local_setup.py").write_text(SETUP, encoding="utf8")
            env = dict(os.environ, SCIAUTO_WEB_PORT="", SCIAUTO_PYTHON="")
            result = subprocess.run([exe, sys.executable], cwd=work, env=env, capture_output=True, timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"PASS", result.stdout)
            calls = [json.loads(line) for line in (work/"state"/"calls").read_text("utf8").splitlines()]
            first = calls[0]
            self.assertEqual(first[first.index("--port")+1], "57891")
            self.assertEqual(first[first.index("--projects-dir")+1], str(work/"原有 项目"))
            retry = first + ["--recover-environment", "a"*64]
            self.assertEqual(calls[-1][0], "start-python")
            changed = first.copy()
            changed[changed.index("--port")+1] = "57892"
            changed[changed.index("--projects-dir")+1] = str(work/"new-project")
            self.assertEqual(calls[:-1], [first, first, changed, changed + retry[len(first):],
                                         first, retry, first, retry] + [first]*9)
