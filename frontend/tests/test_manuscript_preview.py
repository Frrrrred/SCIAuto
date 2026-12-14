"""A one-off preview must never replace a tracked manuscript or its evidence."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from workbench.plot_data import DataError


class PreviewSource(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = self.lib.create("独立预览")
        self.folder = Path(project["workdir"])
        self.pid = project["id"]
        self.chat = self.lib.new_chat(self.pid)["id"]

    def test_preview_keeps_original_workspace_binding_package_and_version(self):
        path = self.folder / "main.tex"
        path.write_text("original", encoding="utf8")
        state = self.lib.research_desk(self.pid, self.chat, "tex")
        package = dict(folder="", entry="main.tex", files={"references.bib": "@book{a}"})
        self.lib.save_draft(self.pid, self.chat, "tex", state["rev"], dict(
            source="original", workspace=state["workspace"], package=package))
        before = self.lib.research_desk(self.pid, self.chat, "tex")
        with patch("local_research.engine", return_value=dict(ok=True, pdf="encoded", sync="internal")) as compile_:
            result = self.lib.preview_manuscript(self.pid, self.chat, "tex", "another file")
        self.assertEqual(compile_.call_args.args, ("compile", dict(kind="tex", source="another file", package=None)))
        self.assertEqual(result["sourceSha256"], sha256(b"another file").hexdigest())
        self.assertNotIn("sync", result)
        self.assertEqual(result["kind"], "tex")
        self.assertNotIn("rev", result)
        self.assertEqual(path.read_bytes(), b"original")
        after = self.lib.research_desk(self.pid, self.chat, "tex")
        for field in ("rev", "workspace", "source", "package", "versions", "lastPdf", "pendingBuild"):
            self.assertEqual(before[field], after[field], field)

    def test_preview_without_a_chat_uses_the_real_route_and_preserves_diagnostics(self):
        from http.client import HTTPConnection
        from threading import Thread
        import json
        from local_server import server_for

        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "index.html").write_text("fixture")
        server, launch = server_for(root, self.lib)
        self.enterContext(server)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        origin, secret = launch.split("/#")
        payload = dict(project=self.pid, chat="", kind="typ", content="= 新文稿")
        problem = dict(line=2, message="compiler diagnostic")
        conn = HTTPConnection(*server.server_address, timeout=10)
        self.addCleanup(conn.close)
        with patch("local_research.engine", return_value=dict(ok=False, error=problem)) as compile_:
            conn.request("POST", "/local/preview-manuscript", json.dumps(payload),
                         {"Content-Type": "application/json", "Origin": origin, "Authorization": "Bearer " + secret})
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, 200, data[:200])
            self.assertEqual(json.loads(data)["error"], problem)
            self.assertEqual(compile_.call_args.args[1]["source"], payload["content"])

    def test_revoked_editor_cannot_receive_a_completed_preview(self):
        from local_research import Desk
        from workbench.project import Project
        from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture

        with Project.open(self.folder) as project:
            owner = project.enter()
            sid = "S-1-5-21-514-515-516-1014"
            grant_fixture(project, owner, sid, "editor")
            desk = Desk((project, lease_fixture(project, sid), None), None, "")

            def compile_(*args):
                expire_fixture(project, owner, sid)
                return dict(ok=True, pdf="private")

            with patch("local_research.engine", side_effect=compile_) as engine:
                with self.assertRaises(PermissionError):
                    desk.preview_manuscript("tex", "draft")
                engine.assert_called_once()

    def test_rejected_inputs_and_damaged_anchors_never_reach_the_engine(self):
        with patch("local_research.engine") as compile_:
            for kind, text in (([], "x"), ("bib","x"), ("tex",""), ("typ",{})):
                with self.subTest(kind=kind), self.assertRaises((ValueError,DataError)):
                    self.lib.preview_manuscript(self.pid, self.chat, kind, text)
            for chat in (self.chat, ""):
                failed = self.lib.preview_manuscript(self.pid, chat, "tex", "% sciauto-proposal=broken")
                self.assertFalse(failed["ok"])
                self.assertEqual(failed["error"]["line"], 1)
            with self.assertRaises((LookupError,PermissionError,ValueError)):
                self.lib.preview_manuscript(self.pid, "missing", "tex", "no chat")
            with self.assertRaises((ValueError, DataError)):
                self.lib.preview_manuscript(self.pid, [], "tex", "invalid chat")
            compile_.assert_not_called()
