"""User-selected teams must reach the selected HTTP channels, including duplicate model IDs."""
from contextlib import closing
from http.client import HTTPConnection
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import time
from threading import Barrier, Thread
import unittest
from unittest.mock import patch

from sciauto import route_policy
from workbench import models, provider_hub
import local_goals
import local_goal_store
from local_backend import Library


class GoalTeam(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve(strict=True)
        lib = self.lib = Library(root/"projects", [])
        self.received = []
        self.request_caps = []
        self.offline = set()
        self.both = Barrier(2, timeout=8)
        self.home = root/"empty"
        self.home.mkdir()
        self.enterContext(patch.dict(os.environ, SCIAUTO_CC_SWITCH_HOME=str(self.home),
                                     SCIAUTO_CC_SWITCH_URL="", SCIAUTO_CC_SWITCH_KEY="", SCIAUTO_CONTAINER_MODE="0"))
        self.enterContext(patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", set()))
        self.hub = provider_hub.ProviderHub(credentials_dir=root/"providers", cc_home=self.home)
        for name in ("lead", "analyst", "review"):
            self.add_channel(name)
        gateway, lib.endpoint = models.start_gateway(provider_hub=self.hub)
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

    def add_channel(self, name=None, *, stack=None):
        fixture = self
        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, doc):
                content = json.dumps(doc).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def do_GET(self):
                if not stack or self.path != "/v1/models" or self.headers.get("anthropic-version"):
                    return self.send_error(404)
                self.reply({"models": [{"slug": slug, "display_name": "Demo"} for slug in stack]})

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if stack and (self.path != "/v1/responses" or data["model"] not in stack):
                    return self.send_error(404)
                role = stack[data["model"]] if stack else name
                prompt = data["input" if stack else "messages"]
                fixture.received.append((role, data["model"], self.headers["Authorization"], str(prompt)))
                fixture.request_caps.append(data.get("max_tokens",data.get("max_completion_tokens")))
                synthesis = role == "lead" and "【只读子智能体角色：" not in str(prompt)
                if synthesis:
                    default = {"complete":True,"summary":"综合意见","evidence":["team"]}
                    text = json.dumps(next(getattr(fixture,"decisions",iter(())),default))
                else:
                    fixture.both.wait()
                    if role in fixture.offline:
                        self.send_error(getattr(fixture,"http_status",403), "synthetic rejection")
                        return
                    text = role + "-observation"
                if stack:
                    return self.reply({"status": "completed", "model": data["model"], "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": text}]}]})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                finish = getattr(fixture,"finish_reasons",{}).get("synthesis" if synthesis else role,"stop")
                frame = {"model":data["model"],"choices":[{"delta":{"content":text},"finish_reason":finish}]}
                if usage := getattr(fixture,"usage",{}).get(role):
                    frame["usage"] = usage
                self.wfile.write(("data: "+json.dumps(frame)+"\n\ndata: [DONE]\n\n").encode())

        provider = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Provider))
        Thread(target=provider.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(provider.shutdown)
        if stack:
            return provider.server_port
        self.hub.save_provider({"protocol":"openai_compatible","name":name,"id":name,"apiKey":"fixture-"+name,
                                "baseUrl":f"http://127.0.0.1:{provider.server_port}/v1","models":[{"slug":"demo"}]})

    def create(self, permission="allow"):
        self.lib.tool_policy(self.pid, self.chat, "sciauto_delegate_parallel", permission, 0)
        local_goals.create(self.lib, self.scope, self.chat, self.run.identity,
                           "比较两项假设", [], self.model, self.version, self.team)
        self.assertTrue(self.run.claim())

    def select_cc_stack(self):
        roles = {f"ccs-{role}/demo": role for role in ("lead", "analyst", "review")}
        port = self.add_channel(stack=roles)
        stack = {"enabled": True, "members": list(roles.values())}
        apps = {"codex": {"mode": "proxy", "stack": stack}}
        (self.home/"live-state.json").write_text(json.dumps({"apps": apps}), encoding="utf-8")
        path = self.home/"cc-switch.db"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE proxy_config(app_type, enabled, listen_address, listen_port)")
            db.execute("INSERT INTO proxy_config VALUES ('codex',1,'127.0.0.1',?)", (port,))
        before = path.read_bytes()
        selected = {name: "ccs-via-responses--"+slug for slug, name in roles.items()}
        self.model = selected["lead"]
        self.team.update(model=selected["review"], analyst=selected["analyst"])
        self.version = self.lib.models(self.pid, self.chat)["version"]
        self.lib.choose(self.pid, self.chat, self.version, self.model)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.received, [])

    def test_cc_stack_dispatches_concurrently_and_shows_both_opinions(self):
        self.select_cc_stack()
        self.assert_delivery(stack=True)
        public = self.lib.conversation(self.pid, self.chat)["goals"][0]
        self.assertEqual(public["team"]["summary"], "综合意见")
        self.assertEqual([o["model"] for o in public["team"]["opinions"]], [self.team["analyst"],self.team["model"]])
        self.assertNotIn("fixture-", str(public["team"]))

    def test_parallel_channels_keep_their_keys_and_both_results_reach_lead(self):
        self.assert_delivery()

    def test_http_first_goal_with_cc_stack_and_retry_only_dispatches_once(self):
        from local_server import server_for
        self.select_cc_stack()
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

    def assert_delivery(self, *, stack=False):
        self.create()
        local_goals.execute(self.lib, self.run)
        self.assertEqual([s[0] for s in self.received[2:]], ["lead"])
        self.assertEqual({s[0] for s in self.received[:2]}, {"analyst", "review"})
        for name, model, key, prompt in self.received:
            expected = (f"ccs-{name}/demo", None) if stack else ("demo", "Bearer fixture-"+name)
            self.assertEqual((model, key), expected)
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
        self.select_cc_stack()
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
