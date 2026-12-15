"""HTTP /goal through a real gateway, with isolated synthetic Codex stdio subprocesses."""
from contextlib import closing, nullcontext
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_backend import Library
import local_goal_model
import local_goal_store
import local_goals
from local_server import server_for
from sciauto import route_policy
from workbench import cc_official, models, provider_hub

PREFIX = "ccs-via-official--"
PIXEL = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY"
         "42YAAAAASUVORK5CYII=")


class EmptyCatalog(BaseHTTPRequestHandler):
    def log_message(self,*_):
        pass

    def do_GET(self):
        data = b'{"models":[]}'
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Planner(unittest.TestCase):
    def state(self, model, workflow):
        state = local_goal_store.make("plan","analyse",{"workflow":workflow},[],model,model)
        run = SimpleNamespace(edit=lambda **kw:nullcontext(state),project=SimpleNamespace(path=Path.cwd()))
        return run,state

    def test_only_official_planning_excludes_progress_from_json(self):
        for model in (PREFIX+"lead","hub-local--offline"):
            with self.subTest(model=model):
                run,_ = self.state(model,"standard")
                body = local_goal_model.reserve(run)
                self.assertEqual(body.get("sciautoFinalOnly",False),model.startswith(PREFIX))

    def test_invalid_receipt_does_not_consume_budget_or_send(self):
        for model in (PREFIX+"lead","hub-local--offline"):
            with self.subTest(model=model):
                run,state = self.state(model,"agent")
                state["stagedInputs"] = {"missing":{"name":"sample.csv"}}
                def reject(_):
                    raise PermissionError("bad receipt")
                with patch.object(local_goals,"_staged_reader",return_value=reject), \
                        patch.object(local_goal_model,"infer") as infer:
                    with self.assertRaisesRegex(PermissionError,"bad receipt"):
                        local_goals.decide_agent(None,run)
                    infer.assert_not_called()
                    self.assertEqual(state["requests"],0)

    def test_goal_changes_while_extracting_do_not_reach_provider(self):
        run,state = self.state(PREFIX+"lead","agent")
        state["stagedInputs"] = {"sample.csv":{"name":"sample.csv"}}
        updated = dict(state,objective="revised")
        with patch.object(run,"edit",side_effect=[nullcontext(state),nullcontext(updated)]), \
                patch.object(local_goals,"_staged_reader",return_value=lambda path: b"text"), \
                patch.object(local_goal_model,"infer") as infer:
            with self.assertRaises(local_goals.Busy):
                local_goals.decide_agent(None,run)
            infer.assert_not_called()
            self.assertEqual(updated["requests"],0)


class OfficialTeam(unittest.TestCase):
    def serve(self, server):
        self.enterContext(server)
        Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(server.shutdown)

    def setUp(self):
        home = self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, SCIAUTO_CC_SWITCH_HOME=str(home),
            SCIAUTO_BLIND_VAULT_DIR=str(home/"vault"), SCIAUTO_CC_SWITCH_URL="", SCIAUTO_CC_SWITCH_KEY="",
            SCIAUTO_BIND_HOST="127.0.0.1", SCIAUTO_HOST_PAIR="", SCIAUTO_CONTAINER_MODE="0"))
        self.enterContext(patch.object(route_policy,"_ADMITTED_CCSWITCH_MODELS",set()))
        self.enterContext(patch.object(cc_official,"_CACHE",{}))
        self.enterContext(patch.object(cc_official,"runtime",self.runtime))
        proxy = ThreadingHTTPServer(("127.0.0.1",0),EmptyCatalog)
        self.serve(proxy)
        app = {"mode":"proxy","proxy_route":"main","stack":{"enabled":True,"members":[]}}
        (home/"live-state.json").write_text(json.dumps({"apps":{"codex":app}}))
        with closing(sqlite3.connect(home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE proxy_config(app_type,enabled,listen_address,listen_port)")
            db.execute("INSERT INTO proxy_config VALUES ('codex',1,'127.0.0.1',?)",(proxy.server_port,))
            db.execute("CREATE TABLE providers (id,app_type,category)")
            db.execute("INSERT INTO providers VALUES ('main','codex','official')")
        (home/"peer.py").write_text(PEER,encoding="utf8")
        lib = self.lib = Library(home/"projects", [])
        hub = provider_hub.ProviderHub(credentials_dir=home/"creds",cc_home=home)
        srv,lib.endpoint = models.start_gateway(provider_hub=hub)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.pid = lib.create("parallel-fixture")["id"]
        site = home/"site"
        site.mkdir()
        (site/"index.html").write_text("fixture")
        self.server, launch = server_for(site,lib)
        self.serve(self.server)
        origin,token = launch.split("/#")
        self.headers = {"Origin":origin,"Authorization":"Bearer "+token, "Content-Type":"application/json"}

    def runtime(self,conn):
        return [sys.executable,"-I","-B","-X","utf8",str(self.home/"peer.py"),conn.base_url+"/v1"],os.environ.copy(),conn.binding

    def run_goal(self, files):
        team = {"mode":"team","analyst":PREFIX+"analyst","model":PREFIX+"review"}
        body = dict(project=self.pid,model=PREFIX+"lead",version=self.lib.draft_models()["version"],
                    intent="d"*32,files=files,folder=None,prompt="/goal Compare the two hypotheses.",
                    options={"mode":"research","effort":"default"},reviewer=team,stage="locked",trackReceipt=True)
        with closing(HTTPConnection(*self.server.server_address,timeout=10)) as conn:
            conn.request("POST","/local/start-home-turn",json.dumps(body),self.headers)
            response = conn.getresponse()
            reply = json.loads(response.read())
            self.assertEqual(response.status,200,reply)
        deadline = time.monotonic()+25
        allowed = False
        while time.monotonic()<deadline:
            view = self.lib.conversation(self.pid,reply["id"])
            goal = view["goals"][0]
            if goal["status"] not in ("running","ready"):
                return goal
            for call in view["toolPermissions"]["calls"]:
                if call["status"] == "pending" and not allowed:
                    self.assertEqual(call["tool"],"sciauto_delegate_parallel")
                    self.assertFalse(list(self.home.glob("dispatch-*")))
                    self.lib.answer_tool(self.pid,reply["id"],call["id"],"allow",call["revision"])
                    allowed = True
            time.sleep(.04)
        self.fail("parallel goal did not finish")

    def test_separate_models_overlap_but_only_lead_receives_figure(self):
        item = self.lib.stage_attachment(self.pid, "control.png", PIXEL)["attachment"]
        paper = self.lib.stage_attachment(self.pid, "draft.tex", base64.b64encode(
            b"Results: synthetic-private-treatment-difference 1.7").decode())["attachment"]
        goal = self.run_goal([item,paper])
        self.assertEqual(goal["status"],"complete",goal["events"][-1])
        self.assertEqual(goal["team"]["summary"],"independent synthesis")
        sent = {p.name:json.loads(p.read_text()) for p in self.home.glob("dispatch-*")}
        self.assertEqual(len(sent),3)
        lead = str(sent["dispatch-lead"])
        self.assertIn(PIXEL,lead)
        self.assertIn("synthetic-private-treatment-difference",lead)
        self.assertNotIn(item["stagedReceipt"],lead)
        self.assertNotIn(paper["stagedReceipt"],lead)
        self.assertNotIn(PIXEL,str(goal))
        for role in ("analyst","review"):
            self.assertNotIn(PIXEL,str(sent["dispatch-"+role]))
            self.assertNotIn("synthetic-private-treatment-difference",str(sent["dispatch-"+role]))
            self.assertIn(role+" findings",lead)
        self.assertEqual([o["model"] for o in goal["team"]["opinions"]],[PREFIX+"analyst",PREFIX+"review"])
        self.assertNotIn("foreign turn",str(goal))

    def test_reviewer_reroute_blocks_synthesis(self):
        (self.home/"reroute").touch()
        goal = self.run_goal([])
        self.assertIn(goal["status"], ("blocked","unknown","failed"))
        self.assertEqual({p.name for p in self.home.glob("dispatch-*")},{"dispatch-analyst","dispatch-review"})
        self.assertFalse((self.home/"dispatch-lead").exists())
        self.assertFalse(goal["team"]["opinions"])
        self.assertNotIn("report",goal["outputs"])


PEER = r'''
import json,sys,time
from pathlib import Path
root = Path(__file__).parent
def emit(**row):
    print(json.dumps(row),flush=True)
for line in sys.stdin:
    req=json.loads(line)
    if "id" not in req:continue
    method,p=req["method"],req["params"]
    res={}
    if method=="modelProvider/list":res={"defaultProviderId":"openai","data":[{"id":"openai","baseUrl":sys.argv[1]}]}
    if method=="getAuthStatus":res={"authMethod":"chatgpt"}
    if method=="model/list":res={"data":[{"model":m,"inputModalities":["text","image"]} for m in ("lead","analyst","review")]}
    if method=="thread/start":
        model=p["model"]
        res={"thread":{"id":model,"ephemeral":True},"model":model,"modelProvider":"openai",
             "approvalPolicy":"never","sandbox":{"type":"readOnly"},"instructionSources":[]}
    if method=="turn/start":
        assert p["threadId"]==p["model"]==model
        with (root/("dispatch-"+model)).open("x") as receipt:
            json.dump(p["input"],receipt)
        res={"turn":{"id":"v"}}
    emit(id=req["id"],result=res)
    if method!="turn/start":continue
    if model!="lead":
        # Neither subprocess can finish until the other one has actually received its turn.
        deadline=time.monotonic()+8
        while not all((root/("dispatch-"+m)).is_file() for m in ("review","analyst")):
            if time.monotonic()>=deadline:raise RuntimeError("sequential dispatch")
            time.sleep(.02)
        if model=="review" and (root/"reroute").exists():
            emit(method="model/rerouted",params={"threadId":model,"turnId":"v"})
        text=model+" findings"
    else:
        text=json.dumps({"complete":True,"summary":"independent synthesis","evidence":["team"]})
    emit(method="item/agentMessage/delta",params={"threadId":"wrong","turnId":"v","itemId":"z","delta":"foreign turn"})
    if model=="lead":
        emit(method="item/completed",params={"threadId":model,"turnId":"v","item":{
            "type":"agentMessage","id":"j","phase":"commentary","text":"checking prior results"}})
    emit(method="item/completed",params={"threadId":model,"turnId":"v","item":{
        "type":"agentMessage","id":"k","phase":"final_answer","text":text}})
    emit(method="turn/completed",params={"threadId":model,"turn":{"id":"v","status":"completed"}})
'''
