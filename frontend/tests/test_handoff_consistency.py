"""Exercise handoff settings through real, disposable desktop projects."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from sciauto.contracts import DomainError
from workbench import research_turn
from workbench.project import Busy


class HandoffConsistency(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())) / "lib", [])
        project = self.lib.create("Relay")
        self.key, self.root = project["id"], Path(project["workdir"])

    def rpc(self, action, *, personal=False, **args):
        return self.lib.lab_resources("" if personal else self.key, "r18-front", dict(action=action, **args))

    def test_project_documents_follow_current_policy_and_no_fake_measurement(self):
        self.rpc("set-watermarks", softWatermarkPct=63, hardWatermarkPct=79, autoHandoff=False)
        self.lib.lab_resources(self.key, "r16-handoff", {"action": "vibe-scaffold"})
        doc = (self.root / "Process.md").read_text("utf8")
        for value in ("63%", "79%", "已关闭", "未知"):
            self.assertIn(value, doc)
        self.assertNotIn("80%", (self.root / "AGENTS.md").read_text("utf8"))
        self.rpc("set-watermarks", softWatermarkPct=66, hardWatermarkPct=85, autoHandoff=True)
        refreshed = self.rpc("save-process-md")["content"]
        for value in ("66%", "85%", "已启用"):
            self.assertIn(value, refreshed)
        self.assertEqual(refreshed, (self.root / "docs/HANDOFF.md").read_text("utf8"))
        result = self.lib.lab_resources(self.key, "r16-handoff", {"action": "maintain"})
        self.assertTrue(result["autoHandoffEnabled"])

    def test_mission_inbox_tracks_project_hard_limit_and_completed_relay(self):
        chat = self.lib.new_chat(self.key)["id"]
        # Seed the production read model. This source chat is older than the
        # twenty visible cards and must never require a conversation() read.
        with self.lib.selected(self.key) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE chats SET model='local' WHERE id=?", (chat,))
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('sample',?,?,?,'local','Local','done')",
                       (chat, lease.sid, lease.generation))
            db.executemany("INSERT INTO chats(id,actor) VALUES(?,?)",
                           [(name, lease.sid) for name in ["next", *(f"newer-{i}" for i in range(19))]])
            db.execute("""CREATE TABLE IF NOT EXISTS context_samples(chat TEXT,actor TEXT,generation INTEGER,
                          job TEXT,stats TEXT, PRIMARY KEY(chat,actor,generation))""")
            db.execute("CREATE TABLE IF NOT EXISTS clean_handoffs(chat TEXT PRIMARY KEY, source TEXT, job TEXT, note TEXT, result TEXT)")

        def warnings(usage, **extra):
            with self.lib.selected(self.key) as (project, lease, _), project.transaction(write=True) as db:
                stats = json.dumps({"model":"local", "utilizationPct":usage})
                db.execute("INSERT OR REPLACE INTO context_samples VALUES(?,?,?,'sample',?)",
                           (chat, lease.sid, lease.generation, stats))
                db.execute("DELETE FROM clean_handoffs WHERE source=?", (chat,))
                if target := extra.get("handoffTargetChat"):
                    db.execute("INSERT INTO clean_handoffs VALUES(?,?,'sample','','{}')", (target, chat))
            with patch.object(self.lib, "conversation", side_effect=AssertionError("unneeded history")):
                snapshot = self.lib.mission_control_rpc(self.key, "snapshot", {})
                badge = self.lib.mission_control_rpc(self.key, "snapshot", {"inboxCountOnly":True})
            self.assertTrue(snapshot["coverage"]["complete"])
            self.assertEqual(len(snapshot["missions"]), 20)
            self.assertNotIn(chat, [m["chatId"] for m in snapshot["missions"]])
            self.assertEqual(badge["summary"]["inboxCount"], len(snapshot["inbox"]))
            alerts = [item for item in snapshot["inbox"] if item["kind"] == "context_handoff"]
            self.assertTrue(all(item["chatId"] == chat for item in alerts))
            return alerts
        self.rpc("set-watermarks", softWatermarkPct=55, hardWatermarkPct=65)
        self.assertFalse(warnings(64.9))
        self.assertEqual(len(warnings(65)), 1)
        self.rpc("set-watermarks", softWatermarkPct=78, hardWatermarkPct=93)
        self.assertFalse(warnings(90))
        self.assertEqual(len(warnings(94)), 1)
        self.assertFalse(warnings(94, handoffTargetChat="next"))
        self.assertFalse(warnings(float("inf")))

    def test_parallel_missions_respect_visible_project_and_chat_and_actual_rounds(self):
        from workbench import parallel_subagents as lanes
        chat = self.lib.new_chat(self.key)["id"]
        other = self.lib.create("Other")
        foreign = self.lib.new_chat(other["id"])["id"]
        def missions(key):
            snap = self.lib.mission_control_rpc(key, "snapshot", {"projectFilter": key})
            return [item for item in snap["missions"] if item["kind"] == "subagent"]
        with patch.dict(lanes._SWIMLANES, clear=True), patch.dict(lanes._LANE_VERSIONS, clear=True):
            for job, scope in (("mine", (str(self.root), chat)), ("theirs", (str(other["workdir"]), foreign)),
                               ("wrong-chat", (str(self.root), foreign)), ("unscoped", None)):
                lanes._update_swimlane(job, "review", role=job, scope=scope, status="running",
                                       roundsUsed=3, maxRounds=7)
            current, = missions(self.key)
            self.assertEqual((current["title"], current["chatId"], current["projectId"]), ("mine", chat, self.key))
            self.assertEqual((current["stepProgress"]["done"], current["stepProgress"]["total"]), (3, 7))
            self.assertEqual([item["title"] for item in missions(other["id"])], ["theirs"])
            self.assertCountEqual([item["title"] for item in missions("")], ["mine", "theirs"])
            with patch.object(lanes.time, "time", return_value=lanes.time.time() + 61):
                self.assertEqual(missions(self.key)[0]["status"], "stalled")
            lanes._update_swimlane("mine", "review", status="completed")
            self.assertFalse(missions(self.key))

    def test_no_partial_personal_writes_and_version_conflicts(self):
        original = self.rpc("watermarks", personal=True)
        with self.assertRaises(ValueError):
            self.rpc("set-watermarks", personal=True, softWatermarkPct=48, hardWatermarkPct=88)
        self.assertEqual(original, self.rpc("watermarks", personal=True))
        saved = self.rpc("set-watermarks", personal=True, softWatermarkPct=52, hardWatermarkPct=67,
                         autoHandoff=False, version=original["version"])
        self.assertFalse(self.rpc("watermarks")["autoHandoff"])
        with self.assertRaises(Busy):
            self.rpc("set-watermarks", personal=True, softWatermarkPct=61, version=original["version"])
        self.assertEqual(saved, self.rpc("watermarks", personal=True))

    def test_manual_relay_never_copies_a_different_sessions_automatic_block(self):
        first, second = (self.lib.new_chat(self.key)["id"] for _ in range(2))
        self.lib.lab_resources(self.key, "r16-handoff", dict(action="maintain", chat=second,
                                                            summary="B-only-sequence"))
        before = (self.root / "Process.md").read_bytes()
        relay = self.rpc("clean-window-handoff", chat=first)
        self.assertNotIn("B-only-sequence", relay["bootstrapPrompt"])
        self.assertIn(first, relay["bootstrapPrompt"])
        self.assertEqual((self.root / "Process.md").read_bytes(), before)
        other = self.rpc("clean-window-handoff", chat=second)
        self.assertIn("B-only-sequence", other["bootstrapPrompt"])

    def test_tool_failures_are_not_reported_as_verified_progress(self):
        task = SimpleNamespace(turn={"options": {"softWatermarkPct": 55, "hardWatermarkPct": 60,
                                                "autoHandoff": False}}, chat="", project_path=self.root)
        calls = [{"type":"tool_use", "id":t, "name":t} for t in ("failed_search", "checked", "unmatched")]
        results = [{"type":"tool_result", "tool_use_id":"failed_search", "is_error":True},
                   {"type":"tool_result", "tool_use_id":"checked", "content":"verified"}]
        reply = SimpleNamespace(exchanges=[({"content":calls}, {"content":results})])
        with patch("workbench.request_scope.current_sample", return_value={"utilizationPct": 61}):
            research_turn._evaluate_step_watermarks(task, {}, [], reply)
        doc = (self.root / "Process.md").read_text("utf8")
        self.assertNotIn("已完成工具步骤 `failed_search`", doc)
        self.assertNotIn("已完成工具步骤 `unmatched`", doc)
        self.assertIn("checked", doc)
        self.assertIn("60%", doc)
        self.assertIn("已关闭", doc)

    def test_a_stale_editor_cannot_replace_new_or_independently_changed_files(self):
        view = self.rpc("process-md")
        self.assertFalse(view["exists"])
        self.rpc("save-process-md", content="First writer")
        with self.assertRaises(DomainError):
            self.rpc("save-process-md", content="Outdated", expectedSha256=view["sha256"])
        view = self.rpc("process-md")
        mirror = self.root / "docs/HANDOFF.md"
        mirror.write_text("Separate notes", "utf8")
        with self.assertRaises(DomainError):
            self.rpc("save-process-md", content="Outdated", expectedSha256=view["sha256"],
                     expectedMirrorSha256=view["mirrorSha256"])
        self.assertEqual(mirror.read_text("utf8"), "Separate notes")
        self.assertEqual((self.root / "Process.md").read_text("utf8"), "First writer\n")

    def test_editor_preserves_bom_once_and_does_not_follow_a_replaced_link(self):
        path = self.root / "Process.md"
        path.write_bytes("Notes".encode("utf-8-sig"))
        view = self.rpc("process-md")
        self.assertEqual(view["content"], "Notes")
        self.rpc("save-process-md", content=view["content"] + " edited", expectedSha256=view["sha256"])
        self.assertEqual(path.read_bytes(), "Notes edited\n".encode("utf-8-sig"))
        (self.root / "second-name").hardlink_to(path)
        with self.assertRaises(PermissionError):
            self.rpc("process-md")

    def test_saved_percentages_are_the_actual_cutoffs_at_both_boundaries(self):
        bounds = self.rpc("watermarks")["watermarkBounds"]
        self.assertEqual(bounds, self.rpc("watermarks", personal=True)["watermarkBounds"])
        self.assertEqual(bounds, {"minSoft":50, "maxSoft":92, "maxHard":97})
        for soft, hard in ((78, 79), (92, 97), (55, 56)):
            policy = self.rpc("set-watermarks", softWatermarkPct=soft, hardWatermarkPct=hard, autoHandoff=True)
            self.assertEqual(policy["watermarkBounds"], bounds)
            for at, expected in ((soft, False), (hard - 0.1, False), (hard, True)):
                for end in (True, False):
                    with self.subTest(soft=soft, hard=hard, at=at, end=end):
                        reply = SimpleNamespace(exchanges=[], handoff_ready=False, auto_spawn_clean_window=False)
                        task = SimpleNamespace(turn={"handoffPolicy": policy}, chat="test", project_path=None)
                        with patch("workbench.request_scope.current_sample", return_value={"utilizationPct": at}):
                            if end:
                                research_turn._maybe_trigger_process_handoff(task, {}, [], [], reply)
                            else:
                                research_turn._evaluate_step_watermarks(task, {}, [], reply)
                        self.assertEqual(reply.handoff_ready, expected)
                        self.assertEqual(reply.auto_spawn_clean_window, expected)
                        self.assertAlmostEqual(reply.handoff_utilization, at / 100)
