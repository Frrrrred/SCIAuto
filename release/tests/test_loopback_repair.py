"""Compile the exact native resource set. No host firewall writes or UAC."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from release.desktop import windows_package

HERE = Path(__file__).resolve().parent


class LoopbackRepair(unittest.TestCase):
    def test_memory_pins_match_installer(self):
        from release.desktop import local_setup
        import re
        source = (windows_package.HERE / "LoopbackMemory.cs").read_text(encoding="utf8")
        self.assertEqual(set(re.findall(r'"(sha256:[a-f0-9]{64})"', source)),
                         {local_setup.MEMORY_IMAGE_ID, *local_setup.MEMORY_ALTERNATE_IDS})

    def test_shared_policy_and_dialog(self):
        deps = windows_package.loopback_dependencies()
        for entry in (windows_package.desktop_dependencies, windows_package.bootstrap_dependencies):
            self.assertTrue(set(deps).issubset(entry()))
        policy = (windows_package.HERE / "LoopbackPolicy.ps1").read_text(encoding="utf8")
        self.assertNotIn("15721", policy)
        self.assertNotIn("Set-NetFirewall", policy)
        self.assertNotIn("ExecutionPolicy", policy)

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_firewall_policy_with_synthetic_rules(self):
        shell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run([
            shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
            "& ([ScriptBlock]::Create([IO.File]::ReadAllText('LoopbackPolicyTests.ps1'))) '../desktop/LoopbackPolicy.ps1'",
        ], cwd=HERE, capture_output=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b"PASS loopback policy", result.stdout)

    @unittest.skipUnless(os.name == "nt", "Windows desktop")
    def test_native_safety_and_layout(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        # Some Windows runners expose TEMP through an 8.3 alias or redirect.
        # Exercise the real identity guard from a canonical checkout path.
        with tempfile.TemporaryDirectory(dir=HERE) as tmp:
            exe = Path(tmp) / "LoopbackTests.exe"
            subprocess.run([compiler, "/nologo", "/codepage:65001", "/platform:x64",
                            "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
                            "/out:" + str(exe), *windows_package.loopback_dependencies(),
                            HERE / "LoopbackProbeTests.cs", HERE / "LoopbackRepairTests.cs"], check=True, timeout=40)
            result = subprocess.run([exe], cwd=tmp, env=dict(os.environ, TEMP=tmp, TMP=tmp),
                                    capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"PASS", result.stdout)
