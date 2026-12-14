import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_backend import Library
import local_editor_drafts as drafts
import local_sidebar


@unittest.skipUnless(os.name == "nt", "Windows DPAPI")
class RetainedDraftTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.project = self.lib.create("work")["id"]
        self.chat = self.lib.new_chat(self.project)["id"]
        self.path = self.root / "work" / "notes.txt"
        self.path.write_text("original", encoding="utf-8")
        item = next(x for x in self.lib.members(self.project, "")["items"] if x["name"] == self.path.name)
        source = self.lib.host_edit_source(self.project, item)
        self.body = dict(item=item, sha=source["sha"], filekey=source["origin"]["filekey"],
                         version="", draft="中文离线草稿 101")
        self.stamp = source["origin"]["stamp"]

    def call(self, op, **args):
        return drafts.handle(self.lib, self.project, self.chat, op, args)

    def test_reopen_new_library_encrypted_and_explicit_clear(self):
        self.assertEqual([], self.call("list")["drafts"])
        with local_sidebar.preferences(self.lib) as db:
            if db is not None:
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='editor_drafts'").fetchone())
        keep = self.call("keep", **self.body)
        with local_sidebar.preferences(self.lib) as db:
            blob = db.execute("SELECT payload FROM editor_drafts").fetchone()[0]
        self.assertNotIn(self.body["draft"].encode(), blob)
        plain = drafts.dpapi_unprotect(blob)
        for private in [self.stamp, self.body["item"]["ticket"], "origin", "ticket"]:
            self.assertNotIn(private.encode(), plain)
        self.lib = Library(self.root, [])
        args = dict(path="notes.txt", version=keep["version"])
        self.assertEqual([args], self.call("list")["drafts"])
        result = self.call("read", **args)
        self.assertEqual(self.body["draft"], result["draft"])
        self.assertEqual(self.body["sha"], result["sha"])
        self.assertEqual(self.body["filekey"], result["filekey"])
        self.assertEqual("original", self.path.read_text(encoding="utf-8"))
        self.path.unlink()
        self.assertEqual(args["version"], self.call("clear", **args)["version"])
        self.assertEqual([], self.call("list")["drafts"])

    def test_fresh_process_reopens_the_encrypted_snapshot_via_desktop_dispatch(self):
        self.call("keep", **self.body)
        code = """
import sys
from pathlib import Path
sys.path.insert(0, 'frontend')
from local_backend import Library
from local_server import _lazy_lib_route
lib = Library(Path(sys.argv[1]), [])
route = _lazy_lib_route("local_editor_drafts", "handle", lib)
project, chat = sys.argv[2:]
record, = route(project, chat, "list", {})["drafts"]
sys.stdout.buffer.write(route(project, chat, "read", record)["draft"].encode())
"""
        output = subprocess.check_output([sys.executable, "-B", "-c", code, str(self.root), self.project, self.chat],
                                         cwd=Path(__file__).resolve().parents[2], timeout=20)
        self.assertEqual(self.body["draft"].encode(), output)

    def test_a_stale_window_cannot_overwrite_or_retire_a_newer_snapshot(self):
        first = self.call("keep", **self.body)["version"]
        second = self.call("keep", **(self.body | dict(version=first,draft="newer")))["version"]
        self.assertNotEqual(first, second)
        with self.assertRaises(drafts.Busy):
            self.call("keep", **self.body)
        for op in ["read", "clear"]:
            with self.assertRaises(drafts.Busy):
                self.call(op, path="notes.txt", version=first)
        self.assertEqual("newer", self.call("read", path="notes.txt", version=second)["draft"])

    def test_chat_and_access_generation_boundaries(self):
        old = self.call("keep", **self.body)
        other = self.lib.new_chat(self.project)["id"]
        self.assertEqual([], drafts.handle(self.lib, self.project, other, "list", {})["drafts"])
        with self.assertRaises(PermissionError):
            drafts.handle(self.lib, self.project, "unowned", "list", {})
        with self.lib.selected(self.project) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?", (lease.sid,))
        self.assertEqual([], self.call("list")["drafts"])
        with self.assertRaises(drafts.Busy):
            self.call("read", path=old["path"], version=old["version"])

    def test_no_access_after_user_change_or_revocation(self):
        self.call("keep", **self.body)
        with patch("workbench.project.current_sid", return_value="other"), self.assertRaises((KeyError, PermissionError)):
            self.call("list")
        with self.lib.selected(self.project) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE grants SET role='reader' WHERE sid=?", (lease.sid,))
        with self.assertRaises((KeyError, PermissionError)):
            self.call("list")

    def test_sensitive_payloads_invalid_identifiers_and_changed_files_never_write(self):
        for text in ["api_key='fake-value'", "Authorization: Bearer testtoken", "password = 'example'",
                     "-----BEGIN OPENSSH PRIVATE KEY-----", "ticket: xyz", "https://u:p@example.invalid",
                     "quoted " + self.body["item"]["ticket"]]:
            with self.assertRaises(ValueError):
                self.call("keep", **(self.body | dict(draft=text)))
        with self.assertRaises(ValueError):
            self.call("keep", **self.body, token="untrusted")
        for key in ("sha","filekey"):
            with self.assertRaises((ValueError,drafts.Busy)):
                self.call("keep", **(self.body | {key:"x"}))
        self.path.write_text("changed",encoding="utf-8")
        with self.assertRaises((PermissionError,drafts.Busy)):
            self.call("keep", **self.body)
        self.assertEqual([],self.call("list")["drafts"])

    def test_disabled_without_local_windows_user_boundary(self):
        with patch.object(self.lib, "endpoint", "test"), patch("sciauto.route_policy.registered_server",
                                                              return_value=SimpleNamespace(host_pair=object())):
            self.assertFalse(self.call("list")["available"])
        for overrides in [{"SCIAUTO_CONTAINER_MODE":"1"},{"SCIAUTO_HOST_PAIR":"fixture"},{"SCIAUTO_BIND_HOST":"0.0.0.0"}]:
            with patch.dict(os.environ,overrides):
                self.assertFalse(self.call("list")["available"])
                with self.assertRaises(PermissionError):
                    self.call("keep",**self.body)
