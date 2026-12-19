"""Execute the exact Windows command offered to users in an empty scratch directory."""
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from workbench.release_catalog import _windows_verify_command


@unittest.skipUnless(shutil.which("pwsh") or shutil.which("powershell"), "PowerShell required")
class VerifyDownload(unittest.TestCase):
    def test_no_success_after_invalid_or_ambiguous_input(self):
        command = _windows_verify_command("1.0.0")
        # Windows PowerShell must discover its own built-ins when launched from pwsh.
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        self.assertTrue(command.startswith("& {") and command.endswith("}"))
        with TemporaryDirectory() as temp:
            file = Path(temp) / "SCIAuto-1.0.0-windows-x64.exe"
            file.write_bytes(b"test only")
            correct = f"{sha256(file.read_bytes()).hexdigest()}  {file.name}"
            different = "1" * 64 + "  " + file.name
            for content in (None, different, correct + "\n" + different, correct):
                if content:
                    (file.parent / "SHA256SUMS").write_text(content + "\n", encoding="ascii")
                result = subprocess.run([shutil.which("powershell") or shutil.which("pwsh"),
                                         "-NoProfile", "-NonInteractive", "-Command", command],
                                        cwd=temp, env=env, capture_output=True, timeout=45)
                self.assertEqual(b"Verified" in result.stdout, content == correct,
                                 (result.stdout[:120], result.stderr[:440].decode("utf8", "replace")))
                self.assertEqual(result.returncode == 0, content == correct)
