"""Exercise the source edition without falling back to the checkout or site-packages."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

if __package__:
    from . import local_edition
else:
    import local_edition


ROOT = Path(__file__).resolve().parents[1]
SSH_HOSTS_PROBE = """
from contextlib import closing, nullcontext
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import patch

product = Path.cwd()
sys.path[:0] = [str(product / "frontend"), str(product)]
from local_desktop_api import DesktopApi

with closing(sqlite3.connect(":memory:")) as db:
    project = SimpleNamespace(transaction=lambda: nullcontext(db), authorize=lambda *_: None)
    library = SimpleNamespace(personal_path=product, profile_scope=lambda _: nullcontext((project, None)))
    with patch("frontend.windows_ssh_client.inventory", return_value={}):
        print(DesktopApi.ssh_hosts(library)["items"])
"""


class SourceEditionRpc(TestCase):
    def test_isolated_edition_lists_ssh_hosts_from_an_empty_database(self):
        product = Path(self.enterContext(TemporaryDirectory()))
        local_edition.copy_frontend(ROOT / "frontend", product / "frontend")
        for name in ("workbench", "sciauto"):
            local_edition.copy_source_tree(ROOT, ROOT / name, product / name, {"tests", "__pycache__"})
        probe = subprocess.run(
            [sys.executable, "-B", "-I", "-S", "-X", "utf8", "-c", SSH_HOSTS_PROBE],
            cwd=product, capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)
        self.assertEqual(probe.stdout.strip(), "[]")

    def test_rpc_package_only_ships_runtime_modules(self):
        area = Path(self.enterContext(TemporaryDirectory()))
        front = area / "frontend"
        rpc = front / "rpc"
        rpc.mkdir(parents=True)
        (front / "local_server.py").touch()
        for name in ("__init__.py", "new_route.py", "test_route.py", "local.json", "old.pyc"):
            (rpc / name).touch()
        product = area / "product"
        local_edition.copy_frontend(front, product)
        self.assertEqual(set(local_edition.inventory(product)), {
            "local_server.py", "rpc/__init__.py", "rpc/new_route.py",
        })

    def test_linked_rpc_directory_is_rejected_even_when_empty(self):
        area = Path(self.enterContext(TemporaryDirectory()))
        front = area / "frontend"
        front.mkdir()
        (front / "local_server.py").touch()
        external = area / "other"
        external.mkdir()
        try:
            (front / "rpc").symlink_to(external, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Directory symlinks unavailable: {exc}")
        with self.assertRaisesRegex(ValueError, "链接"):
            local_edition.copy_frontend(front, area / "product")
