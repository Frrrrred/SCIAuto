from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest

from sciauto.windows_manager import WindowsManager
from workbench.identity import checked, function, kernel
from workbench.jobs import Jobs, Busy
from workbench.models import Endpoint, Manager, upstream
from workbench.project import Project
from test_models import SOL, OTHER


def wire_reply(name):
    blocks = [
        {"type":"message_start","message":{"role":"assistant","model":name}},
        {"type":"content_block_start","index":0,"content_block":{"type":"text","text":"confirmed"}},
        {"type":"content_block_stop","index":0}, {"type":"message_delta","delta":{"stop_reason":"end_turn"}},
        {"type":"message_stop"}]
    return b"".join(b"data: "+json.dumps(row).encode()+b"\n\n" for row in blocks)


@contextmanager
def fixture():
    observed = {"paths":[], "bodies":[], "rows":[SOL,OTHER], "fault":None}
    arrived, finish = Event(), Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def deliver(self,payload,media,status=200):
            self.send_response(status)
            self.send_header("content-type",media)
            self.send_header("content-length",str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            observed["paths"].append(self.path)
            rows = [{"id":m.id,"display_name":m.display_name,"type":"model"} for m in observed["rows"]]
            self.deliver(json.dumps({"data":rows,"has_more":False}).encode(),"application/json")

        def do_POST(self):
            observed["paths"].append(self.path)
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            observed["bodies"].append(body)
            arrived.set()
            if observed["fault"] == "hold":
                finish.wait(5)
            if observed["fault"] == "reject":
                self.deliver(b'{"type":"error","error":{"type":"permission_error"}}',"application/json",403)
                return
            result = wire_reply(upstream(next(m for m in observed["rows"] if m.id==body["model"])))
            if observed["fault"] == "truncate":
                result=result[:result.index(b'{"type": "message_stop"}')]
            self.deliver(result,"text/event-stream")
    server = HTTPServer(("127.0.0.1",0),Handler)
    worker=Thread(target=server.serve_forever,kwargs={"poll_interval":0.02})
    worker.start()
    from sciauto import route_policy
    route_policy.register_gateway(server)
    try:
        path = ct.create_unicode_buffer(32768)
        checked(function(kernel,"GetModuleFileNameW",[wt.HMODULE,wt.LPWSTR,wt.DWORD],wt.DWORD)(None,path,len(path)))
        with open(path.value,"rb") as f:
            digest=hashlib.file_digest(f,"sha256").hexdigest()
        yield Endpoint(path.value,digest,server.server_port),observed,arrived,finish
    finally:
        route_policy.unregister_gateway(server)
        finish.set()
        server.shutdown()
        server.server_close()
        worker.join()


class WireContract(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.project = self.enterContext(Project.create(Path(self.tmp)/"lab"))
        self.owner=self.project.enter()
        self.manager=Manager()
        self.jobs=Jobs(self.project,self.manager)
        self.endpoint,self.observed,self.arrived,self.finish=self.enterContext(fixture())
        self.catalogue=self.manager.catalogue(self.endpoint)
        self.chat=self.jobs.new_chat(self.owner,OTHER)

    def task(self):
        return self.jobs.enqueue(self.owner,self.chat,self.catalogue,"fixture")

    def test_encoded_request_rejected_before_connect_or_write(self):
        from workbench.wire import exchange
        from unittest.mock import Mock
        owner=Mock(port=1234)
        wrote=Mock()
        with self.assertRaisesRegex(ValueError,"1 MiB"):
            exchange(owner,{"input":"文"*350000},wrote)
        owner.check_listener.assert_not_called()
        wrote.assert_not_called()

    def test_exactly_one_mib_encoded_body_is_admitted(self):
        from workbench.wire import packet_for
        room = (1 << 20) - len(json.dumps({"input": ""}).encode("ascii"))
        body = "文" * (room // 3) + "x" * (room % 3)
        packet, media = packet_for(1234, {"input": body})
        headers, payload = packet.split(b"\r\n\r\n", 1)
        self.assertEqual(1 << 20, len(payload))
        self.assertIn(b"Content-Length: 1048576", headers)
        self.assertEqual("text/event-stream", media)
        with self.assertRaises(ValueError):
            packet_for(1234, {"input": body + "x"})

    def test_host_instructions_follow_each_send_without_entering_history(self):
        settings=["使用中文。\n保留单位。",""]
        self.jobs=Jobs(self.project,self.manager,read_instructions=lambda:settings.pop(0))
        self.assertEqual("done",self.jobs.run(self.task()))
        self.assertEqual("done",self.jobs.run(self.task()))
        first,second=self.observed["bodies"]
        from workbench import harness_rules
        self.assertEqual(harness_rules.prompt("fixture","intake"),second["system"])
        self.assertEqual("使用中文。\n保留单位。"+second["system"],first["system"])
        self.assertEqual(["user","assistant","user"],[row["role"] for row in second["messages"]])
        self.assertEqual(["fixture","confirmed","fixture","confirmed"],
                         [row["content"] for row in self.jobs.history(self.owner,self.chat)])

    def test_unreadable_instructions_fail_before_sending(self):
        def unreadable():
            raise ValueError("invalid UTF-8")
        self.jobs=Jobs(self.project,self.manager,read_instructions=unreadable)
        self.assertEqual("failed",self.jobs.run(self.task()))
        self.assertEqual([],self.observed["bodies"])

    def test_model_switch_and_history_round_trip(self):
        self.assertEqual("done",self.jobs.run(self.task()))
        self.jobs.choose(self.owner,self.chat,SOL,self.catalogue)
        self.assertEqual("done",self.jobs.run(self.task()))
        first,second=self.observed["bodies"]
        self.assertEqual(OTHER.id,first["model"])
        self.assertNotIn("output_config",first)
        self.assertEqual((SOL.id,{"effort":"max"}),(second["model"],second["output_config"]))
        self.assertEqual("confirmed",second["messages"][1]["content"])
        with Project.open(self.project.path) as restored:
            history=Jobs(restored,self.manager).history(restored.enter(),self.chat)
        self.assertEqual(4,len(history))

    def test_missing_selection_or_complete_rejection(self):
        self.observed["rows"]=[SOL]
        self.assertEqual("failed",self.jobs.run(self.task()))
        self.assertEqual([],self.observed["bodies"])
        self.observed.update(rows=[SOL,OTHER],fault="reject")
        self.assertEqual("failed",self.jobs.run(self.task()))
        self.assertFalse(self.jobs.outstanding())

    def test_stop_during_http_drains_without_publishing(self):
        self.observed["fault"]="hold"
        task=self.task()
        worker=Thread(target=self.jobs.run,args=(task,))
        worker.start()
        try:
            self.assertTrue(self.arrived.wait(3))
            self.jobs.begin_close()
            self.assertEqual([task.id],self.jobs.outstanding())
        finally:
            self.finish.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual("stopped",self.jobs.status(task.id,self.owner))
        self.assertEqual([],self.jobs.history(self.owner,self.chat))
        self.assertTrue(task.receipt.http_complete and task.receipt.message_complete)

    def test_unknown_retains_original_owner_and_rejects_replay(self):
        self.observed["fault"]="truncate"
        task=self.task()
        self.assertEqual("unknown",self.jobs.run(task))
        # Only this fixture owns the synthetic provider and knows that its request handler ended.
        self.addCleanup(self.project.release,task.id)
        self.addCleanup(self.jobs._owners[task.id].close)
        with self.assertRaises(Busy):
            self.jobs.run(task)
        with self.assertRaises(Busy):
            self.task()
        self.assertEqual("unknown",self.jobs.status(task.id,self.owner))
        self.assertEqual(1,len(self.observed["bodies"]))
