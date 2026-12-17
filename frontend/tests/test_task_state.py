"""One scoped display state across navigation, the chat and the mission inbox."""
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

import local_navigation
from workbench.project import SCHEMA


class StateProjection(TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.lease = SimpleNamespace(sid="me",generation=2)
        self.db.executescript("""
            INSERT INTO chats(id,actor,model) VALUES('a','me','m'),('b','me','m'),('private','other','m');
            INSERT INTO grants VALUES ('me','owner',2);
        """)

    def job(self, job, status, chat="a", *, actor="me", generation=2, stopped=0):
        self.db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status,stopped)
            VALUES(?,?,?,?,'m','test',?,?)""",(job,chat,actor,generation,status,stopped))

    def projected(self, **options):
        from workbench import task_state
        return task_state.by_chat(self.db,self.lease,**options)

    def test_sidebar_unknown_keeps_recovery_marker_without_claiming_execution(self):
        self.job("lost","unknown",stopped=1)
        rows = {r["id"]:r for r in local_navigation.tasks(self.db,"me","",lease=self.lease)}
        self.assertEqual(set(rows),{"a","b"})
        self.assertEqual(rows["a"]["active"],"unknown")
        state = rows["a"]["taskState"]
        self.assertEqual(state["status"],"unknown")
        self.assertFalse(state["running"])
        self.assertTrue(state["needsAttention"])
        self.assertEqual(rows["b"]["taskState"]["status"],"idle")

    def test_done_requires_committed_reply_and_rewind_hides_the_reverted_job(self):
        self.job("bad","failed")
        self.job("recent","done")
        self.db.execute("INSERT INTO messages(job,role,text) VALUES('recent','user','question')")
        self.assertEqual(self.projected()["a"]["status"],"unknown")
        self.db.execute("INSERT INTO messages(job,role,text) VALUES('recent','assistant','answer')")
        self.assertEqual(self.projected()["a"]["status"],"done")
        self.db.executescript("CREATE TABLE rewound_jobs(chat,job); INSERT INTO rewound_jobs VALUES('a','recent');")
        self.assertEqual(self.projected()["a"]["status"],"failed")

    def test_running_request_needs_approval_and_plan_review_waits_for_idle(self):
        self.job("live","sent")
        decision={"a":{"kind":"proceed"}}
        active=self.projected(requests={},decisions=decision)["a"]
        self.assertTrue(active["running"])
        pending=self.projected(requests={"a":[{"id":"gate"}]},decisions=decision)["a"]
        self.assertEqual(pending["status"],"awaiting_human")
        self.assertFalse(pending["running"])
        self.assertTrue(pending["needsAttention"])

    def test_authoritative_human_gate_labels_survive_mission_projection(self):
        from workbench.task_state import for_conversation
        self.assertEqual(self.projected(chat_ids=[]),{})
        for kind,label in (("answer","待答复"),("proceed","待审批")):
            state=self.projected(requests={},decisions={"a":{"kind":kind}})["a"]
            self.assertEqual(state["label"],label)
            self.assertEqual(state["status"],"awaiting_human")
            self.assertEqual(for_conversation({"taskState":state},pending=True),state)

    def test_cancelled_stopped_and_unknown_have_distinct_recovery_semantics(self):
        from workbench.task_state import for_conversation
        self.job("x","canceled")
        cancelled=self.projected()["a"]
        self.assertEqual(cancelled["status"],"cancelled")
        self.assertEqual(cancelled["label"],"已取消")
        self.assertFalse(cancelled["needsAttention"])
        self.assertEqual(for_conversation({"active":"sent","stopId":"active-job"})["job"],"active-job")
        lost=for_conversation({"active":"unknown","unconfirmedJob":"lost"},pending=True)
        self.assertEqual((lost["status"],lost["job"]),("unknown","lost"))
        self.assertEqual(for_conversation({"active":False})["status"],"idle")

    def test_active_stop_request_is_not_a_confirmed_terminal_result(self):
        self.job("live","sent",stopped=1)
        self.assertEqual(self.projected()["a"]["status"],"stopping")
        self.db.execute("UPDATE jobs SET status='stopped'")
        self.assertEqual(self.projected()["a"]["status"],"stopped")

    def test_live_preview_and_idle_reads_do_not_scan_unrelated_message_history(self):
        self.job("live","sent")
        self.job("previous","done",chat="b")
        self.db.executemany("INSERT INTO messages(job,role,text) VALUES('previous','assistant','old')",
                            (() for _ in range(10000)))
        ticks = []
        self.db.set_progress_handler(lambda: ticks.append(1) or 0,100)
        try:
            self.assertTrue(self.projected(chat_ids=["a"])["a"]["running"])
        finally:
            self.db.set_progress_handler(None,0)
        self.assertLess(len(ticks),30)

    def test_a_malformed_offer_only_affects_its_own_chat(self):
        from workbench import turn_decisions
        self.job("a1","done")
        self.job("b1","sent",chat="b")
        self.db.execute(turn_decisions.TABLE)
        self.db.execute("INSERT INTO turn_decisions VALUES('a1','q','answer',0,'hash','broken',NULL)")
        result=self.projected()
        self.assertEqual(result["a"]["status"],"unknown")
        self.assertIn("审批",result["a"]["label"])
        self.assertTrue(result["b"]["running"])

    def test_expired_and_past_generation_requests_are_not_approvals(self):
        from workbench import tool_permissions
        self.job("a1","sent")
        tool_permissions.schema(self.db)
        self.db.executemany("""INSERT INTO tool_requests VALUES(?,'a','me',?,'a1','read','{}','pending',0,?)""",
                            [("old",1,1e12),("expired",2,0)])
        self.assertTrue(self.projected()["a"]["running"])
        self.db.execute("UPDATE tool_requests SET expires=1e12 WHERE id='expired'")
        self.assertEqual(self.projected()["a"]["status"],"awaiting_human")

    def test_other_identity_and_past_generation_cannot_supply_terminal_state(self):
        self.job("foreign","failed",actor="other")
        self.job("old","failed",generation=1)
        self.job("private-job","sent",chat="private",actor="other")
        result=self.projected(chat_ids=["a","private"])
        self.assertEqual(set(result),{"a"})
        self.assertEqual(result["a"]["status"],"idle")
        self.assertIsNone(result["a"]["job"])

    def test_previous_generation_blocks_without_exposing_the_job_or_controls(self):
        import local_turns
        from workbench import task_state
        self.job("private-id","sent",generation=1)
        self.job("newer","failed")
        for raw in ("unknown","sent","armed","queued"):
            with self.subTest(raw=raw):
                self.db.execute("UPDATE jobs SET status=? WHERE id='private-id'",(raw,))
                active=local_turns.active_job(self.db,self.lease,"a")
                self.assertIsNotNone(active)
                row=next(r for r in local_navigation.tasks(self.db,"me","",lease=self.lease) if r["id"]=="a")
                self.assertEqual(row["taskState"]["status"],"unknown")
                self.assertEqual(row["active"],"unknown")
                self.assertIn("旧授权",row["taskState"]["label"])
                self.assertTrue(row["taskState"]["needsAttention"])
                self.assertFalse(row["taskState"]["running"])
                self.assertNotIn("private-id",str(row))
                self.assertIsNone(local_turns._stop_id(active,self.lease))
                self.assertIsNone(active["id"])
                self.assertEqual(active["status"],"unknown")
                self.assertIsNone(task_state.for_conversation(row,pending=True)["job"])
        self.db.execute("UPDATE jobs SET status='stopped' WHERE id='private-id'")
        self.assertEqual(self.projected()["a"]["status"],"failed")

    def test_legacy_unknown_queued_and_unrecognized_do_not_count_as_running(self):
        from workbench.task_state import for_conversation
        for active, status in (("unknown","unknown"),("queued","queued"),("other","unknown"),
                               ("armed","running"),("sent","running"),(1,"running"),(None,"idle")):
            state=for_conversation({"active":active})
            self.assertEqual(state["status"],status)
            self.assertEqual(state["running"],status=="running")
        self.assertEqual(for_conversation({"active":"sent"},pending=True)["status"],"awaiting_human")


class LibraryState(TestCase):
    def test_blocked_previous_grant_is_redacted_in_live_views_and_totals(self):
        from local_backend import Library
        lib = Library(Path(self.enterContext(TemporaryDirectory())),[])
        pid = lib.create("grant-fixture")["id"]
        chat = lib.new_chat(pid)["id"]
        with lib.selected(pid) as (project,lease,jobs), project.transaction(write=True) as db:
            db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth)
                          VALUES('private-job',?,?,?,'test','private-label','sent',?,?)""",
                       (chat,lease.sid,lease.generation-1,*jobs.process))
            db.execute("""CREATE TABLE IF NOT EXISTS conversation_turns(
                          job TEXT PRIMARY KEY REFERENCES jobs(id), draft TEXT, files TEXT, started INTEGER,
                          finished INTEGER, blocks TEXT, result TEXT)""")
            db.execute("INSERT INTO conversation_turns(job,draft) VALUES('private-job','private-draft')")
        rows = [lib.navigation("")["tasks"][0],lib.open(pid)["chats"][0],lib.conversation(pid,chat),
                lib.turn_preview(pid,chat),lib.conversation_progress(pid,chat,None),lib._inbox_summary(pid,chat)]
        snap=lib.mission_control_rpc(pid,"snapshot",{})
        card,=snap["missions"]
        self.assertEqual(snap["summary"]["activeCount"],0)
        self.assertEqual(snap["summary"]["allMissionCount"],1)
        self.assertFalse(snap["inbox"])
        self.assertEqual(card["status"],"unknown")
        self.assertEqual(card["taskState"]["reason"],"previous_grant")
        self.assertIn("旧授权",card["elapsedLabel"])
        for row in [*rows,card]:
            self.assertEqual(row["taskState"],card["taskState"])
            self.assertFalse(row.get("stopId") or row.get("unconfirmedJob") or row.get("preview"))
        self.assertNotIn("private-",str((rows,snap)))

    def test_real_committed_failure_matches_navigation_chat_preview_progress_and_search(self):
        from local_backend import Library
        lib = Library(Path(self.enterContext(TemporaryDirectory())),[])
        pid = lib.create("status-fixture")["id"]
        chat = lib.new_chat(pid)["id"]
        lib.edit_task(pid,chat,"状态对照",False)
        initial = lib.conversation_progress(pid,chat,None)
        self.assertEqual(initial["taskState"]["status"], "idle")
        with lib.selected(pid) as (project,lease,_), project.transaction(write=True) as db:
            db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status)
                          VALUES('failed-job',?,?,?,'test','test','failed')""",(chat,lease.sid,lease.generation))
        rows = [lib.navigation("状态对照")["tasks"][0],lib.open(pid)["chats"][0],lib.conversation(pid,chat),
                lib.turn_preview(pid,chat),lib.conversation_progress(pid,chat,None),lib._inbox_summary(pid,chat)]
        self.assertEqual(rows[0]["taskState"]["status"],"failed")
        self.assertTrue(all(r["taskState"]==rows[0]["taskState"] for r in rows))
        self.assertFalse(rows[0]["active"])
        changed = lib.conversation_progress(pid,chat,initial["revision"])
        self.assertNotEqual(initial["revision"], changed["revision"])
        self.assertEqual(changed["taskState"], rows[0]["taskState"])
        quiet = lib.conversation_progress(pid,chat,changed["revision"])
        self.assertEqual(set(quiet), {"id","project","revision","stopId"})
