"""Inspect an offline wheel built from a tree containing local-only files."""
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


@unittest.skipUnless(all(find_spec(m) for m in ("pip","wheel","setuptools")), "requires the local wheel toolchain")
class PublicWheel(unittest.TestCase):
    def test_stale_build_and_private_source_are_excluded(self):
        source = Path(__file__).resolve().parents[2]
        required = ("frontend/local_server.py","frontend/ui/brand-logo.svg","release/SCIAutoTray.ico",
                    "workbench/memory_weights/source.json")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("setup.py","pyproject.toml","LICENSE","README.md",*required):
                p = root/name
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes((source/name).read_bytes())
            forbidden = ("frontend/preview-login.png","release/renderer-inventory.json",
                         "workbench/memory_weights/tokenizer.json","workbench/tests/test_internal.py",
                         "workbench/test_local.py")
            for name in forbidden:
                for base in (root,root/"build/lib"):
                    p = base/name
                    p.parent.mkdir(parents=True,exist_ok=True)
                    p.write_text("synthetic local asset")
            out = root/"out"
            subprocess.run([sys.executable,"-m","pip","--isolated","wheel","--no-index","--no-deps",
                            "--no-build-isolation","--disable-pip-version-check","-w",str(out),str(root)],
                           check=True,capture_output=True)
            with ZipFile(next(out.glob("*.whl"))) as wheel:
                self.assertFalse(set(wheel.namelist()).intersection(forbidden))
                for name in required:
                    self.assertEqual(wheel.read(name),(source/name).read_bytes())
            for name in forbidden:
                self.assertTrue((root/"build/lib"/name).is_file())
