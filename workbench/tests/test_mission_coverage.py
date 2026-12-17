"""Cross-project inbox completeness and resource boundaries on disposable desktops."""
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import FRONTEND_DIR  # Registers the desktop modules.
from local_backend import Library
from workbench import mission_control as mc, session_plan, tool_permissions, turn_decisions


class MissionCoverage(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])
        info = self.lib.create("合成总控工程")
        self.pid, self.ws = info["id"], Path(info["workdir"])

    @contextmanager
    def seed(self, count=1, pid=None):
        with self.lib.selected(pid or self.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.executemany("INSERT INTO chats VALUES(?,?,'local','Local')",
                           ((f"chat{i}", lease.sid) for i in range(count, 0, -1)))
            tool_permissions.schema(db)
            yield db, lease

    def request(self, db, lease, chat, key, *, expired=False, stale=False):
        db.execute("INSERT INTO tool_requests VALUES(?,?,?,?,'job','sciauto_write_file','{}','pending',0,?)",
                   (key, chat, lease.sid, lease.generation + int(stale), time() + (-60 if expired else 3600)))

    def snapshot(self, **args):
        return self.lib.mission_control_rpc(self.pid, "snapshot", args)

    def test_a_card_cannot_stop_a_newer_job_in_the_same_chat(self):
        with self.seed() as (db, lease):
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('previous','chat1',?,?,'local','L','sent')",
                       (lease.sid,lease.generation))
        def replace_turn(*_):
            with self.seed(0) as (db, lease):
                db.execute("UPDATE jobs SET status='stopped' WHERE id='previous'")
                db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('next','chat1',?,?,'local','L','sent')",
                           (lease.sid,lease.generation))
                db.execute("INSERT INTO messages(job,role,text) VALUES('next','user','private next request')")
            return [], {}
        with patch.object(mc.mission_pending, "automation_summary", side_effect=replace_turn):
            snap = self.snapshot()
        card, = snap["missions"]
        self.assertFalse(card["stopId"])
        self.assertNotIn("private next request",str(snap))
        self.assertFalse(snap["coverage"]["complete"])
        self.assertIn("会话",snap["coverage"]["unavailableSources"])
        current, = self.snapshot()["missions"]
        self.assertEqual((current["taskState"]["job"],current["stopId"]), ("next","next"))

    def test_running_selection_uses_current_grant_snapshot_not_earlier_navigation(self):
        with self.seed(21):
            pass
        before = self.lib.supervision_navigation()
        with self.seed(0) as (db, lease):
            db.executemany("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,'local','L','sent')",
                           [(f"job{i}",f"chat{i}",lease.sid,lease.generation) for i in range(1,22)])
        with patch.object(self.lib, "supervision_navigation", return_value=before):
            started = self.snapshot(missionFilter="running")
            self.assertEqual(started["missionPage"]["total"],21)
            self.assertEqual(len(started["missions"]),20)
        before = self.lib.supervision_navigation()
        with self.seed(0) as (db, _):
            db.execute("UPDATE jobs SET status='stopped' WHERE id='job1'")
        with patch.object(self.lib, "supervision_navigation", return_value=before):
            shifted = self.snapshot(missionFilter="running")
        self.assertEqual(shifted["missionPage"]["total"],20)
        self.assertEqual([card["stopId"] for card in shifted["missions"]],[f"job{i}" for i in range(2,22)])
        self.assertTrue(shifted["coverage"]["complete"])

    def test_independent_dag_gate_in_running_chat_does_not_change_job_state(self):
        with self.seed() as (db, lease):
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('j','chat1',?,?,'local','L','sent')",
                       (lease.sid,lease.generation))
        mc.dag_executor.save_workflow_state(self.ws,dict(id="wf_gate", chatId="chat1", status="awaiting_human_gate",
            tasks={"gate":dict(tool="sciauto_list_files")}, nodeStates={"gate":"awaiting_human_gate"}))
        snap = self.snapshot(missionFilter="running")
        self.assertEqual(snap["summary"]["activeCount"],1)
        self.assertEqual(snap["summary"]["gatedCount"],1)
        self.assertEqual(snap["missions"][0]["status"],"running")

    def test_running_page_includes_live_workflow_not_stale_running_flag(self):
        workflow = dict(id="wf", doneCount=0, totalCount=2, gatedNodes=[], staleNodes=[], status="running")
        active = dict(workflow, id="live", programProgress={"active":True})
        with patch.object(mc.dag_executor, "list_active_workflows", return_value=[workflow,active]):
            page = self.snapshot(missionFilter="running")
        self.assertEqual(page["missionPage"]["total"],1)
        self.assertEqual(page["summary"]["activeCount"],1)
        self.assertEqual([m["workflowId"] for m in page["missions"]],["live"])

    def test_active_total_and_running_pages_are_independent_of_recent_twenty(self):
        with self.seed(41) as (db, lease):
            db.executemany("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,'local','L',?)",
                           [(f"job{i}",f"chat{i}",lease.sid,lease.generation,"queued" if i <= 20 else "sent")
                            for i in range(1,42)])
        recent = self.snapshot()
        self.assertEqual(recent["summary"]["activeCount"], 21)
        self.assertEqual(recent["summary"]["allMissionCount"], 41)
        self.assertEqual(len(recent["missions"]), 20)
        with patch.object(self.lib, "_mission_details", wraps=self.lib._mission_details) as details:
            page = self.snapshot(missionFilter="running")
            self.assertEqual(page["missionPage"], dict(filter="running",offset=0,limit=20,total=21,nextOffset=20))
            self.assertEqual(details.call_count,20)
            tail = self.snapshot(missionFilter="running", missionOffset=20)
            self.assertEqual(details.call_count,21)
        self.assertEqual([item["chatId"] for item in page["missions"] + tail["missions"]],
                         [f"chat{i}" for i in range(21,42)])
        self.assertEqual(tail["missions"][0]["stopId"],"job41")
        self.assertIsNone(tail["missionPage"]["nextOffset"])
        with self.assertRaises(ValueError):
            self.snapshot(missionFilter="running", missionOffset=True)
        with self.assertRaises(ValueError):
            self.snapshot(missionFilter="other")

    def test_archived_project_and_hidden_chat_remain_actionable_but_do_not_reopen(self):
        import local_sidebar
        with self.seed(2) as (db, lease):
            self.request(db, lease, "chat1", "archived")
        local_sidebar.archive(self.lib, self.pid, "chat1", True)
        snap = self.snapshot()
        item, = snap["inbox"]
        self.assertTrue(item["archived"])
        self.assertTrue(item["chatArchived"])
        self.assertFalse(item["projectArchived"])
        self.assertEqual([row["chatId"] for row in snap["missions"]], ["chat2"])
        local_sidebar.archive(self.lib, self.pid, None, True)
        snap = self.snapshot()
        self.assertTrue(snap["inbox"][0]["projectArchived"])
        self.assertEqual(snap["missions"], [])
        self.assertEqual(self.snapshot(inboxCountOnly=True)["summary"]["inboxCount"], 1)
        self.assertEqual(self.lib.navigation("")["projects"], [])

    def test_pagination_values_are_real_integers(self):
        for args in (dict(inboxLimit=True), dict(inboxLimit=0), dict(inboxLimit=101),
                     dict(inboxOffset=-1), dict(inboxOffset=1.0), dict(inboxOffset="4")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.snapshot(**args)
        with self.seed() as (db, lease):
            self.request(db, lease, "chat1", "only")
        one = self.snapshot(inboxOffset=1, inboxLimit=1)
        self.assertEqual(one["inboxPage"], dict(offset=0,limit=1,total=1,nextOffset=None))
        self.assertEqual(self.snapshot(inboxLimit=100)["inboxPage"]["total"], 1)

    def test_approval_is_discarded_if_grant_changes_during_alert_read(self):
        with self.seed() as (db, lease):
            self.request(db, lease, "chat1", "private")
        def expire(*_args):
            with self.lib.selected(self.pid) as (project, _, _), project.transaction(write=True) as db:
                db.execute("UPDATE grants SET generation=generation+1")
            return [], {}
        with patch.object(mc.mission_pending, "automation_summary", side_effect=expire):
            result = self.snapshot()
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["inbox"], [])
        self.assertEqual(result["missions"], [])

    def test_unreadable_hypothesis_and_samples_mark_coverage_partial(self):
        with self.seed() as (db, lease):
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('j','chat1',?,?,'local','L','sent')",
                       (lease.sid, lease.generation))
            db.execute("CREATE TABLE context_samples(chat,actor,generation,job,stats)")
            db.execute("INSERT INTO context_samples VALUES('chat1',?,?,'j','{')", (lease.sid, lease.generation))
        proposals = self.ws / ".sciauto/memory/hypothesis_proposals.json"
        proposals.parent.mkdir(exist_ok=True)
        proposals.write_bytes(b"{")
        result = self.snapshot()
        self.assertEqual(result["summary"]["activeCount"], 1)
        self.assertFalse(result["coverage"]["complete"])
        self.assertCountEqual(result["coverage"]["unavailableSources"], ["上下文水位", "科研假设"])

    def test_unknown_and_queued_are_not_running_and_snapshot_never_recovers_jobs(self):
        with self.seed(2) as (db, lease):
            for i, state in enumerate(("queued", "unknown"), 1):
                db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,'local','L',?)",
                           (f"job{i}", f"chat{i}", lease.sid, lease.generation, state))
        before = (self.ws / ".sciauto/project.sqlite3").read_bytes()
        with patch.object(self.lib, "selected", side_effect=AssertionError("recovery-capable Jobs opened")), \
                patch.object(self.lib, "conversation", side_effect=AssertionError("full conversation opened")):
            snap = self.snapshot()
        self.assertTrue(snap["coverage"]["complete"], snap["coverage"])
        self.assertFalse((self.root / ".sciauto-control/automations.sqlite3").exists())
        self.assertEqual(before, (self.ws / ".sciauto/project.sqlite3").read_bytes())
        self.assertEqual(snap["summary"]["activeCount"], 0)
        self.assertCountEqual([card["status"] for card in snap["missions"]], ["queued", "unknown"])
        item, = snap["inbox"]
        self.assertEqual((item["kind"], item["jobId"]), ("unknown_job", "job2"))
        with self.assertRaises(ValueError):
            mc.resolve_inbox_item(self.lib, self.pid, dict(itemId=item["id"], decision="approve"))

    def test_revocation_drops_every_item_for_that_project_and_reports_partial(self):
        other = self.lib.create("不可公开")["id"]
        for pid in (self.pid, other):
            with self.seed(pid=pid) as (db, lease):
                self.request(db, lease, "chat1", pid)
        original = mc.Project.check
        def revoke(project, lease, operation="read"):
            if project.id == other:
                raise PermissionError("should not reach response")
            return original(project, lease, operation)
        with patch.object(mc.Project, "check", revoke):
            result = self.snapshot()
            self.assertFalse(result["coverage"]["complete"])
            self.assertEqual(result["coverage"]["unavailableProjects"], 1)
            self.assertNotIn(other, str(result))
            self.assertNotIn("不可公开", str(result))
            self.assertEqual([item["requestId"] for item in result["inbox"]], [self.pid])
            self.assertEqual(self.snapshot(inboxCountOnly=True)["summary"]["inboxCount"], 1)
        filtered = self.snapshot(projectFilter=self.pid)
        self.assertTrue(filtered["coverage"]["complete"])
        self.assertNotIn(other, str(filtered))
        self.assertFalse(self.snapshot(projectFilter="missing")["coverage"]["complete"])

    def test_faults_do_not_mask_other_sources_or_return_full_coverage(self):
        with self.seed(2) as (db, lease):
            self.request(db, lease, "chat2", "valid")
            db.execute(turn_decisions.TABLE)
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('j','chat1',?,?,'local','L','done')",
                       (lease.sid, lease.generation))
            db.execute("INSERT INTO turn_decisions VALUES('j','call','answer',0,'hash','{',NULL)")
        with patch.object(mc.dag_executor, "list_active_workflows", side_effect=OSError("private!")), \
                patch.object(mc.mission_pending, "automation_summary", side_effect=PermissionError("private!")):
            snap = self.snapshot()
            self.assertEqual(snap["summary"]["inboxCount"], 1)
            self.assertFalse(snap["coverage"]["complete"])
            self.assertCountEqual(snap["coverage"]["unavailableSources"], ["实验工作流","定时巡检","审批"])
            self.assertNotIn("private!", str(snap))
        with patch.object(self.lib, "supervision_navigation", side_effect=PermissionError("private!")):
            self.assertFalse(self.snapshot(inboxCountOnly=True)["coverage"]["complete"])

    def test_automation_alerts_beyond_forty_and_deep_pending_item_offset(self):
        with self.seed() as (db, lease):
            self.request(db, lease, "chat1", "late")
        db_path = mc.automations._db_path_for(self.lib)
        with closing(mc.automations._connect_db(db_path)) as db:
            db.executemany("""INSERT INTO automation_alerts VALUES(?, 'a', 'r', ?, 'warn', 'Title', 'Body', '', ?, NULL)""",
                           [(str(i), self.pid, i) for i in range(52)] + [("foreign", "hidden", 999)])
            db.commit()
        snap = self.snapshot()
        self.assertEqual(snap["summary"]["inboxCount"], 53)
        self.assertEqual(snap["missions"][0]["pendingInboxOffset"], 50)
        deep = self.snapshot(inboxOffset=50)
        self.assertEqual(len(deep["inbox"]), 3)
        self.assertEqual(deep["inbox"][-1]["id"], snap["missions"][0]["pendingInboxId"])
        self.assertNotIn("foreign", str(snap))

    def test_counts_deep_sessions_without_loading_each_chat_or_truncating_permissions(self):
        with self.seed(1000) as (db, lease):
            for i in range(6):
                self.request(db, lease, "chat21", f"p{i}")
            self.request(db, lease, "chat1000", "p6")
            for i in range(72):
                self.request(db, lease, "chat1000", f"expired{i}", expired=True)
            self.request(db, lease, "chat1000", "stale", stale=True)
        with patch.object(self.lib, "_inbox_summary", side_effect=AssertionError("no per-session queries")), \
                patch.object(self.lib, "conversation", side_effect=AssertionError("no full histories")):
            badge = self.snapshot(inboxCountOnly=True)
        self.assertEqual(badge["summary"]["inboxCount"], 7)
        first = self.snapshot(inboxLimit=4)
        self.assertEqual(len(first["missions"]), 20)
        self.assertEqual(first["summary"]["inboxCount"], 7)
        self.assertEqual(first["inboxPage"], dict(total=7, offset=0, limit=4, nextOffset=4))
        second = self.snapshot(inboxOffset=first["inboxPage"]["nextOffset"], inboxLimit=4)
        self.assertIsNone(second["inboxPage"]["nextOffset"])
        self.assertEqual([i["requestId"] for i in first["inbox"] + second["inbox"]],
                         ["p5", "p4", "p3", "p2", "p1", "p0", "p6"])
        self.assertEqual(self.snapshot(inboxLimit=4, inboxOffset=40)["inboxPage"], second["inboxPage"])

    def test_pending_turn_only_from_current_model_generation_plan_and_unconsumed_latest_reply(self):
        with self.seed(25) as (db, lease):
            db.execute(turn_decisions.TABLE)
            db.execute(session_plan.PLAN_SCHEMA)
            db.execute("CREATE TABLE chat_options(chat TEXT PRIMARY KEY,model TEXT,options TEXT)")
            for i in range(1, 26):
                db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,?,'Local','done')",
                           (f"done{i}", f"chat{i}", lease.sid, lease.generation + (i == 20), "other" if i == 19 else "local"))
                db.execute("INSERT INTO turn_decisions VALUES(?,'call',?,?, 'hash',?,?)",
                           (f"done{i}", "answer" if i in (18, 19, 20, 21, 22) else "proceed", int(i == 18),
                            '{"question":{"questions":[{"question":"Which?"}]}}', "done22" if i == 22 else None))
            db.execute("""INSERT INTO chat_options VALUES('chat25','local','{"mode":"plan","effort":"default"}')""")
        snap = self.snapshot()
        self.assertEqual([(item["chatId"], item["kind"]) for item in snap["inbox"]],
                         [("chat21", "ask_question"), ("chat25", "plan_approval")])
        self.assertEqual(self.snapshot(inboxCountOnly=True)["summary"]["inboxCount"], 2)
