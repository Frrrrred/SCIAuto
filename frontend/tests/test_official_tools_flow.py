"""Offline desktop-to-Codex tool loop. Only the external model and the MCP peer are fixtures."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
from threading import Thread
import time
from unittest.mock import patch

from local_backend import Library
from workbench.tests.test_cc_published_channels import AggregationFixture


class Instrument(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        method = request["method"]
        self.server.methods.append(method)
        if method == "notifications/initialized":
            self.send_response(202)
            self.end_headers()
            return
        if method == "initialize":
            result = {"protocolVersion":"2025-06-18", "serverInfo":{"name":"pairedlab", "version":"1"},
                      "capabilities":{"tools":{}}}
        elif method == "tools/list":
            result = {"tools":[{"name":"sum", "inputSchema":{"type":"object", "required":["values"],
                       "properties":{"values":{"type":"array","items":{"type":"integer"}}}}}]}
        elif method == "tools/call":
            self.server.calls.append(request["params"])
            value = sum(request["params"]["arguments"]["values"])
            result = {"content":[{"type":"text", "text":f"instrument-sum={value}"}]}
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"jsonrpc":"2.0", "id":request["id"], "result":result}).encode())


SKILL = "sciauto_activate_skill"
STATS = "sciauto_csv_summary"
INSTRUMENT = "mcp__pairedlab__sum"
MODEL = "ccs-via-official--gpt-demo"
OPTIONS = {"mode":"research", "effort":"default"}


class OfficialResearchTools(AggregationFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, SCIAUTO_HOST_PAIR="", SCIAUTO_BIND_HOST="127.0.0.1",
                                     SCIAUTO_BLIND_VAULT_DIR=str(self.home/"vault"),
                                     SCIAUTO_CREDENTIALS_DIR=str(self.home/"credentials")))
        self.enterContext(patch("workbench.cc_official._CACHE", {}))
        self.apps = {"codex":{"mode":"proxy", "proxy_route":"default", "stack":{"enabled":True, "members":[]}}}
        self.save()
        self.proxy.catalogues["codex"] = {"models":[]}
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE providers (id, app_type, category)")
            db.execute("INSERT INTO providers VALUES ('default','codex','official')")
        self.trace = self.home/"rounds.jsonl"
        self.script = self.home/"client.py"
        self.script.write_text(CLIENT, encoding="utf8")
        self.steps = [(SKILL,{"slug":"calibration"}), (STATS,{"attachment":"counts.csv", "column":"count"}),
                      (INSTRUMENT,{"values":[2,4,9]})]
        self.enterContext(patch("workbench.cc_official.runtime", side_effect=self.runtime))
        self.lib = Library(self.home/"workspace", [], self.endpoint)
        self.pid = self.lib.create("测量验证")["id"]
        self.scope = self.pid, self.lib.new_chat(self.pid)["id"]
        self.version = self.lib.models(*self.scope)["version"]
        self.lib.choose(*self.scope, self.version, MODEL)
        self.lib.set_options(*self.scope, self.version, MODEL, OPTIONS)
        skill = Path(self.lib.project_path(self.pid))/".agents/skills/calibration"
        skill.mkdir(parents=True)
        (skill/"SKILL.md").write_text("---\nname: calibration\ndescription: Verify measurements\n---\n"
                                      "calibration-marker-913\n", encoding="utf8")
        self.peer = self.enterContext(ThreadingHTTPServer(("127.0.0.1",0), Instrument))
        self.peer.methods, self.peer.calls = [], []
        Thread(target=self.peer.serve_forever, args=(.03,), daemon=True).start()
        self.addCleanup(self.peer.shutdown)
        cfg = {"type":"http","url":f"http://127.0.0.1:{self.peer.server_port}/mcp"}
        row = self.lib.put_connector(self.pid,None,{"name":"pairedlab", "config":cfg})
        self.ref = {"researchConnector":{"name":"pairedlab", "version":row["version"]}}

    def runtime(self, conn):
        env = {k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","PATH","TEMP","TMP"}}
        env.update(TRACE=str(self.trace), URL=conn.base_url+"/v1", STEPS=json.dumps(self.steps))
        return [sys.executable, "-I", "-B", "-X", "utf8", str(self.script)], env, None

    def submit(self, files, decision, *, revoke=False):
        pending = []
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(self.lib.send_turn,*self.scope,self.version,MODEL,"e"*32,
                               "用校准方法对照计数",OPTIONS,files)
            deadline = time.monotonic()+35
            while not task.done():
                state = self.lib.conversation(*self.scope)
                if time.monotonic() >= deadline:
                    self.lib.stop_turn(*self.scope,state["stopId"])
                    self.fail("Official tool loop timed out")
                for req in state["toolPermissions"]["calls"]:
                    if req["status"] == "pending":
                        pending.append((req["tool"],len(self.peer.calls)))
                        if revoke and req["tool"] == INSTRUMENT:
                            self.lib.drop_connector(self.pid,self.ref["researchConnector"]["version"],"pairedlab")
                        action = decision if req["tool"] == INSTRUMENT else "allow"
                        self.lib.answer_tool(*self.scope,req["id"],action,req["revision"])
                time.sleep(.06)
            return task.result(),pending

    def rounds(self):
        return [json.loads(line) for line in self.trace.read_text(encoding="utf8").splitlines()]

    def test_scientific_turn_consumes_skill_native_result_and_approved_mcp(self):
        file = {"name":"counts.csv","text":"sample,count\na,2\nb,4\nc,9\n"}
        result,pending = self.submit([file,self.ref],"allow")
        self.assertEqual(result["status"],"done",result)
        self.assertIn((INSTRUMENT,0),pending)
        self.assertEqual(self.peer.calls,[{"name":"sum","arguments":{"values":[2,4,9]}}])
        reply = self.lib.conversation(*self.scope)["messages"][-1]
        self.assertEqual([op["name"] for op in reply["tools"]],[SKILL,STATS,INSTRUMENT])
        self.assertEqual(reply["content"],"Cross-check complete")
        self.assertEqual(json.loads(reply["tools"][1]["value"])["mean"],"5")
        rounds = self.rounds()
        self.assertEqual(len(rounds),4)
        self.assertIn("用校准方法对照计数",rounds[0]["text"])
        self.assertNotIn("calibration-marker-913",rounds[0]["text"])
        self.assertIn("calibration-marker-913",rounds[1]["text"])
        self.assertIn("inputSha256",rounds[2]["text"])
        self.assertIn("instrument-sum=15",rounds[3]["text"])
        self.assertFalse(self.proxy.sent)

    def test_denied_mcp_call_never_reaches_the_instrument(self):
        self.steps = [self.steps[-1]]
        result,pending = self.submit([self.ref],"deny")
        self.assertNotEqual(result["status"],"done")
        self.assertEqual(pending,[(INSTRUMENT,0)])
        self.assertIn("tools/list",self.peer.methods)
        self.assertFalse(self.peer.calls)
        self.assertEqual(len(self.rounds()),1)

    def test_registered_but_unselected_connector_is_not_published(self):
        self.steps = []
        result,_ = self.submit([],"allow")
        self.assertEqual(result["status"],"done")
        self.assertIn("sci_"+SKILL,self.rounds()[0]["names"])
        self.assertNotIn("sci_"+INSTRUMENT,self.rounds()[0]["names"])
        self.assertFalse(self.peer.methods)

    def test_removed_connector_is_rechecked_after_human_approval(self):
        self.steps = [self.steps[-1]]
        _,pending = self.submit([self.ref],"allow",revoke=True)
        self.assertEqual(pending,[(INSTRUMENT,0)])
        self.assertEqual(self.peer.methods.count("tools/list"),1)
        self.assertFalse(self.peer.calls)
        tool, = self.lib.conversation(*self.scope)["messages"][-1]["tools"]
        self.assertEqual(tool["name"], INSTRUMENT)
        self.assertIs(json.loads(tool["value"])["ok"],False)
        self.assertIn("tool_result",self.rounds()[1]["text"])


CLIENT = r'''
import json, os, sys
from pathlib import Path
trace=Path(os.environ["TRACE"])
steps=json.loads(os.environ["STEPS"])
def emit(**row):
    print(json.dumps(row),flush=True)
for line in sys.stdin:
    request=json.loads(line)
    if "method" not in request or "id" not in request:continue
    m=request["method"]
    params=request["params"]
    result={}
    if m=="modelProvider/list":
        result={"defaultProviderId":"openai","data":[{"id":"openai","baseUrl":os.environ["URL"]}]}
    if m=="getAuthStatus":result={"authMethod":"chatgpt"}
    if m=="model/list":result={"data":[{"model":"gpt-demo","hidden":False}],"nextCursor":None}
    if m=="thread/start":
        names=[tool["name"] for tool in params["dynamicTools"]]
        result={"thread":{"id":"T","ephemeral":True},"model":"gpt-demo","modelProvider":"openai",
                "approvalPolicy":"never","sandbox":{"type":"readOnly"},"instructionSources":[]}
    if m=="turn/start":result={"turn":{"id":"V"}}
    emit(id=request["id"],result=result)
    if m!="turn/start":continue
    i=len(trace.read_text().splitlines()) if trace.exists() else 0
    text="\n".join(item.get("text","") for item in params["input"])
    with trace.open("a",encoding="utf8") as out:
        out.write(json.dumps({"names":names,"text":text})+"\n")
    if i<len(steps):
        name,arguments=steps[i]
        assert "sci_"+name in names
        emit(id=50,method="item/tool/call",params={"threadId":"T","turnId":"V","callId":"call_"+str(i),
             "tool":"sci_"+name,"arguments":arguments})
    else:
        emit(method="item/agentMessage/delta",params={"threadId":"T","turnId":"V","itemId":"K","delta":"Cross-check complete"})
        emit(method="turn/completed",params={"threadId":"T","turn":{"id":"V","status":"completed"}})
'''
