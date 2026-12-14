import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
import test_session_turns
import local_mcp
from workbench import tool_events, turns, turn_permission
from workbench.jobs import Jobs


class ToolEventReplay(unittest.TestCase):
    def setUp(self):
        self.fixture = test_session_turns.ConversationTurns()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.lib, self.scope = self.fixture.lib, self.fixture.scope

    def page(self, cursor=0, chat=None):
        return self.lib.tool_events(self.scope[0], chat or self.scope[1], cursor)

    def call(self, args=None):
        return {"id":"call-42","type":"tool_use","name":turns.TOOL["name"],"input":args or {}}

    def send(self, call):
        def respond(jobs, task, stack):
            turn_permission.wait(jobs, task, call, {"tools":[turns.TOOL]})
            return ("tool_use", [call])
        with patch.object(Jobs, "_request", autospec=True, side_effect=respond) as upstream:
            result = self.fixture.send()
            self.assertEqual(result, self.fixture.send())
            self.assertEqual(upstream.call_count, 1)
        return result["status"]

    def test_new_chat_reads_an_empty_stream(self):
        with patch.object(Jobs,"_recover",side_effect=AssertionError("read started a job manager")):
            self.assertEqual([], self.page())
        for invalid in (True, -1, 2**63, "0"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.page(invalid)
        self.assertEqual([],self.page(2**63-1))

    def test_completed_call_has_one_request_and_one_result_across_resubscriptions(self):
        self.assertEqual("done", self.send(self.call()))
        records = self.page()
        self.assertEqual(["request","result"], [r["kind"] for r in records])
        self.assertEqual(["call-42","call-42"], [r["callId"] for r in records])
        self.assertEqual(records[0]["job"], records[1]["job"])
        self.assertLess(records[0]["seq"],records[1]["seq"])
        self.assertEqual("合成观测", records[-1]["value"])
        self.assertEqual(records[1:], self.page(records[0]["seq"]))
        self.assertEqual([], self.page(records[-1]["seq"]))
        self.assertEqual(records,self.page())
        self.assertEqual([], self.page(chat=self.lib.new_chat(self.scope[0])["id"]))

    def test_tool_error_is_replayable_without_committing_a_message(self):
        self.assertEqual("failed", self.send(self.call({"invalid":1})))
        rows = self.page()
        self.assertEqual(["request","error"],[r["kind"] for r in rows])
        self.assertEqual("call-42",rows[-1]["callId"])
        self.assertTrue(rows[-1]["value"])
        self.assertEqual([],self.lib.conversation(*self.scope)["messages"])

    def test_paging_generation_and_terminal_outcomes(self):
        self.send(self.call())
        job=self.page()[0]["job"]
        with self.lib.selected(self.scope[0]) as (project,lease,jobs), project.transaction(write=True) as db:
            for n in range(16):
                call=self.call() | {"id":str(n)}
                tool_events.requested(db,job,call)
                tool_events.finish(db,job,"result","sample",call["id"])
            call=self.call() | {"id":"pending"}
            tool_events.requested(db,job,call)
            with self.assertRaises(PermissionError):
                tool_events.requested(db,job,call)
            tool_events.failed(db,job,"unknown",OSError("private connection detail"))
            for who in (SimpleNamespace(sid=lease.sid,generation=lease.generation+1),
                        SimpleNamespace(sid="other",generation=lease.generation)):
                self.assertEqual(0,tool_events.head(db,who,self.scope[1]))
                self.assertEqual([],tool_events.page(db,who,self.scope[1],0))
        first=self.page()
        self.assertEqual(32,len(first))
        last=self.page(first[-1]["seq"])
        self.assertEqual(4,len(last))
        self.assertEqual(("unknown","工具执行结果未确认。"),(last[-1]["kind"],last[-1]["value"]))
        self.assertEqual(last[-1]["seq"],self.lib.conversation(*self.scope)["toolEventStream"]["head"])

    def test_dead_producer_preserves_known_result_and_marks_the_open_call_once(self):
        self.send(self.call())
        known=self.page()
        job=known[0]["job"]
        with self.lib.selected(self.scope[0]) as (project,lease,jobs), project.transaction(write=True) as db:
            tool_events.requested(db,job,self.call() | {"id":"unfinished"})
            db.execute("UPDATE jobs SET status='sent' WHERE id=?",(job,))
        with patch("workbench.jobs.definitely_exited",return_value=True), patch.object(Jobs,"_request") as dispatch:
            for _ in range(2):
                self.assertEqual("unknown",self.lib.conversation(*self.scope)["active"])
                events=self.page()
                self.assertEqual(known,events[:2])
                self.assertEqual(["request","unknown"],[e["kind"] for e in events[2:]])
            dispatch.assert_not_called()

    def test_connector_received_call_but_lost_reply_is_recorded_as_unknown(self):
        received=[]
        class DropReply(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(self.rfile.read(int(self.headers["Content-Length"])))
        with HTTPServer(("127.0.0.1",0),DropReply) as server:
            thread=Thread(target=server.handle_request,daemon=True)
            thread.start()
            client=local_mcp.Session({"type":"http","url":f"http://127.0.0.1:{server.server_port}/mcp"},lambda:None)
            def drop(jobs,task,stack):
                turn_permission.wait(jobs,task,self.call(),{"tools":[turns.TOOL]})
                task.receipt.write_attempted=task.receipt.http_complete=task.receipt.message_complete=True
                client.exchange("tools/call",{"name":"sciauto_column_summary","arguments":{"values":["29"]}})
            with patch.object(Jobs,"_request",autospec=True,side_effect=drop):
                self.fixture.send()
            thread.join(timeout=5)
        self.assertEqual(1,len(received))
        self.assertEqual(["request","unknown"],[e["kind"] for e in self.page()])
