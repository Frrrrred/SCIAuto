"""Trial endpoints use real local projects and normal desktop authentication."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_local_http
from workbench import automations


class TrialWindow(TestCase):
    request = test_local_http.DesktopHTTPTests.request

    def setUp(self):
        import local_trial
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.library = local_trial.create_library(root, {"applicationCommit":"a"*40,"wheelSHA256":"b"*64})
        self.addCleanup(self.library.wait_for_exit)
        site = root/"site"
        site.mkdir()
        (site/"index.html").write_text("trial site")
        with patch.object(automations, "start_scheduler", side_effect=AssertionError("Trial scheduled work")):
            server, url = test_local_http.server_for(site, self.library, trial=True)
        self.server = self.enterContext(server)
        self.origin, key = url.split("/#")
        self.headers = {"Origin":self.origin, "Authorization":"Bearer "+key, "Content-Type":"application/json"}
        self.thread = Thread(target=server.serve_forever, kwargs={"poll_interval":0.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(server.shutdown)

    def test_real_projects_and_session_and_example_graph(self):
        status, projects = self.request("POST", "/local/projects", {})
        self.assertEqual(status, 200)
        item, = projects
        self.assertEqual(item["title"], "SCIAuto 隔离试用")
        project = item["id"]
        status, result = self.request("POST", "/local/open", dict(project=project))
        self.assertEqual(status, 200)
        chat, = result["chats"]
        status, graph = self.request("POST", "/local/lab-resources",
                                     dict(project=project,op="r18-front",args=dict(action="workflows-list",chat=chat["id"])))
        self.assertEqual(status, 200, graph)
        self.assertEqual([wf["id"] for wf in graph["workflows"]], ["example"])
        payload = {"action":"workflow-experiment-list", "chat":chat["id"], "offset":0}
        status, history = self.request("POST", "/local/lab-resources",
                                       dict(project=project,op="r18-front",args=payload))
        self.assertEqual(status, 200, history)
        self.assertEqual(history["items"], [])
        self.assertEqual(history["offset"], 0)
        self.assertEqual(self.request("POST", "/local/projects", {}, Authorization="Bearer wrong")[0], 403)
        status, made = self.request("POST", "/local/create", {"name":"独立项目"})
        self.assertEqual(status, 200, made)
        self.assertEqual(Path(made["workdir"]).parent, self.library.root)

    def test_restrict_special_routes_mux_and_ordinary_actions(self):
        for name in ("ssh-terminal", "model-providers", "automations", "terminal-create", "send-turn",
                     "save-download", "login-startup", "quit", "new-unknown-action"):
            status, result = self.request("POST", "/local/"+name, {})
            self.assertEqual((status,result.get("code")), (403,"trial_restricted"), name)
        self.assertEqual(self.request("POST","/safe-mode",dict(op="disable"))[0],403)
        for op, args in [("r18-front", {"action":"workflow-node"}),("r15-mcp-tools",{}),
                         ("r15-mcp-tools", {"action":"workflows-list"}),
                         ("r18-front", {"action":"workflow-experiment-list", "cursor":0}),
                         ("r18-front", {"action":"workflows-list", "executeNow":True})]:
            status, result = self.request("POST","/local/lab-resources", dict(project="",op=op,args=args))
            self.assertEqual((status, result.get("code")), (403,"trial_restricted"))
        self.assertFalse(self.library.live.closing.is_set())

    def test_offline_catalog_never_discovers_or_retries_a_real_endpoint(self):
        with patch.object(self.library.manager, "catalogue", side_effect=AssertionError("real model discovery")):
            for name, body in [("models",dict(project="example",chat="example")),("draft-models",{})]:
                status, result = self.request("POST","/local/"+name,body)
                self.assertEqual(status, 200, result)
                self.assertEqual(result, dict(version="trial", items=[], trialRestricted=True))

    def test_release_is_from_verified_trial_only(self):
        with patch("local_backend._release_setup_profile", side_effect=AssertionError("installer state read")):
            status, version = self.request("POST","/local/release-info", dict(project="", op="snapshot", args={}))
        self.assertEqual(status, 200, version)
        self.assertEqual(version["runtime"]["applicationCommit"], "a"*40)
        self.assertEqual(version["runtime"]["wheelSha256"], "b"*64)
        self.assertTrue(version["runtime"]["isolatedTrial"])
        self.assertEqual(self.request("POST","/local/release-info", dict(project="", op="update", args={}))[0], 403)
