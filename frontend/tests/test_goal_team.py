"""User-selected teams must reach the selected HTTP channels, including duplicate model IDs."""
from contextlib import closing
from http.client import HTTPConnection
import json
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import time
from threading import Barrier, Thread
import unittest

from workbench import models, provider_hub
import local_goals
import local_goal_store
from local_backend import Library


class GoalTeam(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        lib = self.lib = Library(root/"projects", [])
        self.received = []
        self.offline = set()
        self.both = Barrier(2, timeout=8)
        self.home = root/"empty"
        self.home.mkdir()
        self.channels = {}
        self.hub = provider_hub.ProviderHub(credentials_dir=root/"providers", cc_home=self.home)
        for name in ("lead", "analyst", "review"):
            self.add_channel(name)
        gateway, lib.endpoint = models.start_gateway(cc_resolver=lambda: None, provider_hub=self.hub)
        self.addCleanup(gateway.server_close)
        self.addCleanup(gateway.shutdown)
        self.pid = lib.create("多模型并行验证")["id"]
        self.chat = lib.new_chat(self.pid)["id"]
        self.version = lib.models(self.pid, self.chat)["version"]
        self.model = "hub-lead--demo"
        self.team = {"mode":"team","model":"hub-review--demo","analyst":"hub-analyst--demo"}
        lib.choose(self.pid, self.chat, self.version, self.model)
        self.scope = self.enterContext(lib.selected(self.pid))
        project, lease, _ = self.scope
        self.run = local_goal_store.Run(project, lease, self.chat, "d"*32)

    def add_channel(self, name):
        fixture = self
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fixture.received.append((name, data["model"], self.headers["Authorization"], str(data["messages"])))
                if name == "lead":
                    text = json.dumps({"complete":True,"summary":"综合意见","evidence":["team"]})
                else:
                    fixture.both.wait()
                    if name in fixture.offline:
                        self.send_error(403, "denied")
                        return
                    text = name + "-observation"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                frame = {"model":data["model"],"choices":[{"delta":{"content":text},"finish_reason":"stop"}]}
                self.wfile.write(("data: "+json.dumps(frame)+"\n\ndata: [DONE]\n\n").encode())

        provider = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Provider))
        Thread(target=provider.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(provider.shutdown)
        self.channels[name] = f"http://127.0.0.1:{provider.server_port}/v1"
        self.hub.save_provider({"protocol":"openai_compatible","name":name,"id":name,"apiKey":"fixture-"+name,
                                "baseUrl":self.channels[name],"models":[{"slug":"demo"}]})

    def create(self, permission="allow"):
        self.lib.tool_policy(self.pid, self.chat, "sciauto_delegate_parallel", permission, 0)
        local_goals.create(self.lib, self.scope, self.chat, self.run.identity,
                           "比较两项假设", [], self.model, self.version, self.team)
        self.assertTrue(self.run.claim())

    def link_cc_accounts(self):
        path = self.home/"cc-switch.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE providers(id, app_type, name, category, settings_config, meta)")
            for name, url in self.channels.items():
                data = {"options":{"baseURL":url,"apiKey":"fixture-"+name},"models":{"demo":{}}}
                db.execute("INSERT INTO providers VALUES (?,?,?,?,?,?)",
                           ("account-"+name,"opencode",name,"custom",json.dumps(data),"{}"))
        before = path.read_bytes()
        selected = {}
        for row in self.hub.cc_accounts("list", {})["accounts"]:
            linked = self.hub.cc_accounts("attach",dict(ref=row["ref"],confirmed=True,models=["demo"]))["linked"]
            selected[row["name"]] = "hub-"+next(a["id"] for a in linked if a["ref"]==row["ref"])+"--demo"
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.received, [])
        self.model = selected["lead"]
        self.team.update(model=selected["review"], analyst=selected["analyst"])
        self.version = self.lib.models(self.pid, self.chat)["version"]
        self.lib.choose(self.pid, self.chat, self.version, self.model)

    def test_linked_cc_accounts_dispatch_concurrently_and_show_both_opinions(self):
        self.link_cc_accounts()
        self.assert_delivery()
        public = self.lib.conversation(self.pid, self.chat)["goals"][0]
        self.assertEqual(public["team"]["summary"], "综合意见")
        self.assertEqual([o["model"] for o in public["team"]["opinions"]], [self.team["analyst"],self.team["model"]])
        self.assertNotIn("fixture-", str(public["team"]))

    def test_parallel_channels_keep_their_keys_and_both_results_reach_lead(self):
        self.assert_delivery()

    def test_http_first_goal_with_cc_grants_and_retry_only_dispatches_once(self):
        from local_server import server_for
        self.link_cc_accounts()
        site = self.home/"site"
        site.mkdir()
        (site/"index.html").write_text("fixture")
        server, launch = server_for(site, self.lib)
        self.enterContext(server)
        Thread(target=server.serve_forever,args=(.02,),daemon=True).start()
        self.addCleanup(server.shutdown)
        origin, token = launch.split("/#")
        headers = {"Origin":origin, "Authorization":"Bearer "+token, "Content-Type":"application/json"}
        body = dict(project=self.pid, model=self.model, version=self.version, intent="f"*32, files=[], folder=None,
                    prompt="/goal 比较两项假设", options={"mode":"research","effort":"default"},
                    reviewer=self.team, stage="locked", trackReceipt=True)

        def send():
            with closing(HTTPConnection(*server.server_address, timeout=5)) as connection:
                connection.request("POST","/local/start-home-turn",json.dumps(body),headers)
                response = connection.getresponse()
                receipt = json.loads(response.read())
                self.assertEqual(response.status, 200, receipt)
                return receipt["id"]

        chat = send()
        self.assertEqual(send(), chat)
        deadline = time.monotonic()+18
        while time.monotonic() < deadline:
            view = self.lib.conversation(self.pid, chat)
            goal = view["goals"][0]
            if goal["status"] != "running":
                break
            for call in view["toolPermissions"]["calls"]:
                if call["status"] == "pending":
                    self.assertEqual(call["tool"], "sciauto_delegate_parallel")
                    self.lib.answer_tool(self.pid, chat, call["id"], "allow", call["revision"])
            time.sleep(.04)
        self.assertEqual(goal["status"], "complete", goal["events"][-1])
        self.assertEqual(goal["team"]["summary"], "综合意见")
        self.assertEqual(sorted(r[0] for r in self.received), ["analyst","lead","review"])

    def assert_delivery(self):
        self.create()
        local_goals.execute(self.lib, self.run)
        self.assertEqual([s[0] for s in self.received[2:]], ["lead"])
        self.assertEqual({s[0] for s in self.received[:2]}, {"analyst", "review"})
        for name, model, key, prompt in self.received:
            self.assertEqual((model, key), ("demo", "Bearer fixture-"+name))
            self.assertIn("比较两项假设", prompt)
        report = self.lib.goal_report(self.pid, self.chat, self.run.identity)["text"]
        for name, key in (("analyst","analyst"), ("review","model")):
            self.assertIn(name+"-observation", self.received[-1][3])
            self.assertIn(self.team[key], report)
            self.assertIn(name+"-observation", report)
        self.assertIn("综合意见", report)
        self.assertNotIn("fixture-", report)

    def test_denied_parallel_delegation_sends_no_request(self):
        self.create("deny")
        local_goals.execute(self.lib, self.run)
        self.assertEqual(self.received, [])
        with self.run.edit() as state:
            self.assertNotEqual(state["status"], "complete")

    def test_budget_must_cover_both_calls_before_either_can_be_sent(self):
        self.create()
        with self.run.edit() as state:
            state["reviewRequests"] = 79
        local_goals.execute(self.lib, self.run)
        self.assertEqual(self.received, [])
        with self.run.edit() as state:
            self.assertIn("额度", str(state["events"]))
            self.assertNotIn("report", state["outputs"])

    def test_one_provider_failure_blocks_synthesis_even_after_a_skipped_team_node(self):
        self.link_cc_accounts()
        self.offline.add("review")
        self.create()
        local_goals.execute(self.lib, self.run)
        self.assertEqual(sorted(r[0] for r in self.received), ["analyst","review"])
        with self.run.edit() as state:
            self.assertIn(state["status"], ("blocked","unknown"))
            self.assertNotIn("report", state["outputs"])
            self.assertNotIn("teamOpinions", state)
            self.assertNotIn("fixture-", str(state["events"]))
            state.update(skippedNodes=["team"], nodeStates={"team":"skipped"}, done=["other"])
            state["tasks"]["other"] = {"title":"另一步", "after":[]}
            local_goal_store.event(state,"工具",{"id":"other", "tool":"inspect", "result":{"ok":True}})
            with self.assertRaisesRegex(ValueError, "审校"):
                local_goals._finish_agent_goal(self.run, state, {"evidence":["other"],"summary":"伪造完成"})

    def test_provider_change_after_selection_blocks_every_branch(self):
        self.create()
        self.add_channel("review")
        local_goals.worker(self.lib, self.pid, self.chat, self.run.identity)
        self.assertEqual(self.received, [])
        with self.run.edit() as state:
            self.assertIn(state["status"], ("blocked","failed"))
            self.assertIn("渠道", str(state["events"]))

    def test_unpublished_and_duplicate_selections_fail_before_admission(self):
        for model in ("hub-inactive--demo", self.team["analyst"], self.model):
            with self.subTest(model=model), self.assertRaises(models.ChoiceError):
                local_goals.create(self.lib, self.scope, self.chat, self.run.identity,
                                   "测试", [], self.model, self.version, {**self.team, "model":model})
        self.assertEqual(self.received, [])
