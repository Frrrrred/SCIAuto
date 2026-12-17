"""Mission cards and decisions at the desktop boundary, against disposable projects."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from workbench import dag_executor as dag, memory_fabric, mission_control as mc, session_plan, tool_permissions
from frontend.tests import FRONTEND_DIR  # Registers the desktop modules.
from local_backend import Library
import local_file_changes


def example_snapshot(**args):
    library = Mock()
    tasks = [dict(id="shared", project=pid) for pid in ("A", "B")]
    tasks.extend(dict(id=str(i), project="A") for i in range(21))
    tasks[-1]["active"] = tasks[-2]["unread"] = True
    library.navigation.return_value = dict(projects=[dict(id="A", title="Alpha"), dict(id="B")], tasks=tasks)

    def conversation(pid, cid):
        if cid == "20":
            return dict(id=cid, active=True, preview=dict(stepIndex=4, stepTotal=3, tool="sciauto_list_files"))
        if cid == "19":
            return dict(id=cid, messages=[dict(content="First line\nSecond line")])
        if (pid, cid) == ("A", "shared"):
            decision = dict(kind="answer", callId="call", revision=7, sourceJob="job", digest="hash",
                            questions=[dict(id="q", question="Which?", options=["A", "B"])])
            return dict(id=cid, turnDecision=decision, contextSample=dict(utilizationPct=97),
                        toolPermissions=dict(pending=[dict(id="req", tool="sciauto_write_file", revision=2)]))
        return dict(id=cid)

    library.conversation.side_effect = conversation
    with patch.object(mc.automations, "list_unresolved_alerts", return_value=[]), \
            patch.object(mc.automations, "handle_automations", return_value=dict(enabledCount=2)):
        snap = mc.handle_mission_control(library, "B", "snapshot", args)
    del snap["generatedAt"]
    return snap


class MissionScope(TestCase):
    def test_badge_does_not_assemble_session_diffs_progress_or_subagent_cards(self):
        full = example_snapshot()
        with patch.object(mc, "_diff_stats", side_effect=AssertionError("unneeded file history")), \
                patch.object(mc, "_session_card", side_effect=AssertionError("unneeded progress")), \
                patch.object(mc, "_parallel_missions", side_effect=AssertionError("unneeded subagent metadata")):
            count = example_snapshot(inboxCountOnly=True)
            self.assertEqual(count, dict(ok=True,summary=dict(inboxCount=len(full["inbox"])),
                                         coverage=dict(complete=True,unavailableProjects=0,unavailableSources=[])))
            self.assertEqual(example_snapshot(inboxCountOnly=True,projectFilter="B")["summary"]["inboxCount"],0)
        self.assertEqual(example_snapshot(inboxCountOnly="true"),full)

    def test_recent_limit_priorities_and_same_chat_in_different_projects(self):
        snap = example_snapshot()
        self.assertEqual(snap["summary"], dict(activeCount=1, gatedCount=1, missionCount=20, allMissionCount=23,
                                              inboxCount=3, automationsEnabledCount=2))
        self.assertEqual([i["kind"] for i in snap["inbox"]], ["ask_question", "tool_permission", "context_handoff"])
        active, unread, first, second = snap["missions"][:4]
        self.assertEqual(active["stepProgress"], dict(done=3, total=3, label="3 / 3"))
        self.assertEqual(active["focus"], "浏览工程目录")
        self.assertEqual(unread["focus"], "First line")
        self.assertEqual(first["pendingInboxId"], snap["inbox"][0]["id"])
        self.assertEqual(second["pendingInboxId"], "")

    def test_permission_item_resolves_to_one_chat_without_overriding_zero(self):
        library = Mock()
        args = dict(itemId="inbox:perm:A:chat:req", requestId="req", revision=0, decision="approve")
        mc.resolve_inbox_item(library, "", args)
        library.answer_tool.assert_called_once_with("A", "chat", "req", "allow", 0)
        library.reset_mock()
        for override in (dict(revision=-1), dict(revision="0"), dict(decision=""), dict(decision="maybe")):
            with self.subTest(override=override), self.assertRaises(ValueError):
                mc.resolve_inbox_item(library, "A", {**args, **override})
        library.answer_tool.assert_not_called()

    def test_direct_approvals_cannot_implicitly_pick_the_first_project(self):
        library = Mock()
        for field in ("memoryId", "requestId", "skillId", "workflowId", "proposalId"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                mc.resolve_inbox_item(library, "", {field: "key", "decision": "approve"})
        self.assertEqual(library.mock_calls, [])

    def test_disagreeing_identifiers_are_rejected_before_writes(self):
        for request in [
            dict(itemId="inbox:perm:A:chat:req", chatId="other", requestId="req", revision=0),
            dict(itemId="inbox:perm:A:chat:req", chatId="chat", requestId="other", revision=0),
            dict(itemId="inbox:handoff:A:chat", chatId="chat", projectId="B"),
            dict(itemId="inbox:mem_entry:A:one", memoryId="two"),
            dict(itemId="inbox:plan:A:chat", chatId="chat", requestId="req", revision=0),
            dict(itemId="inbox:dag:A:w", workflowId="w", skillId="other"),
            dict(requestId="req", revision=True, chatId="chat"),
        ]:
            library = Mock()
            with self.subTest(request=request), self.assertRaises(ValueError):
                mc.resolve_inbox_item(library, "A", dict(decision="approve", **request))
            self.assertEqual(library.mock_calls, [])


class MissionDesktop(TestCase):
    def setUp(self):
        self.library = Library(Path(self.enterContext(TemporaryDirectory())) / "lib", [])
        project = self.library.create("Inbox")
        self.pid, self.ws = project["id"], Path(project["workdir"])
        self.chat = self.library.new_chat(self.pid)["id"]

    def snapshot(self):
        return mc.snapshot_mission_control(self.library, self.pid)

    def badge(self):
        return self.library.mission_control_rpc(self.pid, "snapshot",
                                               dict(projectFilter=self.pid, inboxCountOnly=True))["summary"]["inboxCount"]

    def test_badge_omits_message_and_attachment_reads_but_retains_scoped_pending_permissions(self):
        with self.library.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            who = tool_permissions.scope(self.chat, lease)
            tool_permissions.schema(db)
            tool_permissions.set_policy(db, who, "sciauto_write_file", "ask", 0)
            for i in range(6):
                tool_permissions.request(db, who, "job", str(i), "sciauto_write_file", dict(path=str(i)))
        full = self.snapshot()
        self.assertEqual(len(full["inbox"]),6)
        self.assertEqual(len({item["requestId"] for item in full["inbox"]}),6)
        with patch("workbench.turns.history",side_effect=AssertionError("unneeded history")), \
                patch("local_data_figures.chat_figures",side_effect=AssertionError("unneeded plots")), \
                patch("local_file_changes.history",side_effect=AssertionError("unneeded changes")), \
                patch("local_turns.workspace_details",side_effect=AssertionError("unneeded workspace")):
            self.assertEqual(self.badge(),6)

    def test_badge_and_full_snapshot_agree_on_questions_plans_and_handoff_completion(self):
        from workbench import turns, turn_decisions
        self.library.conversation(self.pid,self.chat)
        with self.library.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE chats SET model='local' WHERE id=?", (self.chat,))
            turns.save(db, self.chat, "local", dict(effort="default",mode="plan"))
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,'local','Local','done')",
                       ("finished",self.chat,lease.sid,lease.generation))
            db.execute("CREATE TABLE context_samples(chat,actor,generation,job,stats)")
            db.execute("INSERT INTO context_samples VALUES(?,?,?,?,?)",
                       (self.chat,lease.sid,lease.generation,"finished",'{"model":"local","utilizationPct":100}'))
            db.execute(turn_decisions.TABLE)
            db.execute("INSERT INTO turn_decisions VALUES('finished','call','answer',0,'hash',?,NULL)",
                       ('{"question":{"questions":[{"question":"Which?"}]}}',))
        def check(*kinds):
            full = self.snapshot()
            self.assertCountEqual([item["kind"] for item in full["inbox"]], kinds)
            self.assertEqual(self.badge(),len(full["inbox"]))
        check("ask_question","context_handoff")
        with self.library.selected(self.pid) as (project, _, _), project.transaction(write=True) as db:
            db.execute("CREATE TABLE clean_handoffs(chat,source,job,note,result)")
            db.execute("INSERT INTO clean_handoffs VALUES('next',?,'finished','','{}')",(self.chat,))
            db.execute("UPDATE turn_decisions SET kind='proceed'")
        check("plan_approval")
        with self.library.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES(?,?,?,?,'local','Local','unknown')",
                       ("active",self.chat,lease.sid,lease.generation))
        check("unknown_job")

    def resolve(self, item, decision, **extra):
        args = dict(item, itemId=item["id"], decision=decision)
        return mc.resolve_inbox_item(self.library, self.pid, {**args, **extra})

    def test_progress_uses_live_tasks_and_the_next_unfinished_plan_step(self):
        current = self.library.conversation(self.pid, self.chat)
        def snapshot(**fields):
            with patch.object(self.library, "_mission_details", return_value=current | fields):
                return self.snapshot()["missions"][0]

        goal = dict(tasks={"a": dict(title="Read"), "b": dict(title="Check")},
                    done=["retired", "a", "a"], nodeStates={"removed": "running", "b": "running"},
                    objective="Reproduce")
        card = snapshot(goals=[goal])
        self.assertEqual(card["focus"], "Check")
        self.assertEqual(card["stepProgress"]["label"], "1 / 2")
        self.assertEqual(snapshot(goals=[goal | dict(nodeStates={})])["focus"], "Reproduce")
        steps = [dict(status="completed", title="Read"), dict(status="pending_review", title="Audit")]
        self.assertEqual(snapshot(sessionPlan=dict(steps=steps))["focus"], "Audit")
        self.assertEqual(snapshot(messages=[dict(tools=[dict(name="sciauto_list_files")])])["focus"], "浏览工程目录")

    def test_broken_memory_record_does_not_hide_other_reviews(self):
        with patch.object(memory_fabric.MemoryFabric, "list_entries", return_value=[{"id": "bad"}]), \
                patch.object(memory_fabric.MemoryFabric, "list_hypothesis_proposals",
                             return_value=[dict(id=""), dict(proposalId="p", memoryTitle="Hypothesis")]), \
                patch.object(mc.experience_evolver.RepoMicroSkillStore, "snapshot",
                             return_value={"candidates": [dict(skillId=None), dict(skillId="skill", title="Audit")]}):
            items = self.snapshot()["inbox"]
        self.assertEqual([i["id"] for i in items], [f"inbox:hyp_prop:{self.pid}:p", f"inbox:micro:{self.pid}:skill"])

    def test_approving_one_request_leaves_the_next_pending_and_deny_works(self):
        with self.library.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            who = tool_permissions.scope(self.chat, lease)
            tool_permissions.schema(db)
            tool_permissions.set_policy(db, who, "sciauto_write_file", "ask", 0)
            for action in ("one", "two"):
                tool_permissions.request(db, who, "job", action, "sciauto_write_file", dict(path=action))
        first, second = self.snapshot()["inbox"]
        self.assertEqual(first["revision"], 0)
        for invalid in ("", None, "unknown", True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.resolve(first, invalid)
        self.assertTrue(self.resolve(first, "approve")["ok"])
        self.assertEqual(self.snapshot()["inbox"], [second])
        self.assertTrue(self.resolve(second, "reject")["ok"])
        permissions = self.library.conversation(self.pid, self.chat)["toolPermissions"]
        self.assertEqual(permissions["policies"]["sciauto_write_file"]["mode"], "ask")
        self.assertEqual([row["status"] for row in permissions["calls"]], ["allowed", "denied"])

    def test_memory_review_preserves_classification_and_requires_a_choice_for_unknowns(self):
        (self.ws / "notes.txt").write_text("Plan", encoding="utf8")
        fabric = memory_fabric.MemoryFabric(self.ws)
        for original in ("working_hypothesis", None):
            entry = fabric.propose_memory(title=f"Plan {original}", body="To be tested", claim_type=original,
                                          provenance=dict(file_line="notes.txt:L1"))
            item, = self.snapshot()["inbox"]
            if original is None:
                with self.assertRaises(ValueError):
                    self.resolve(item, "approve")
                self.assertEqual(fabric.get_entry(entry["id"])["review_state"], "proposed")
                self.assertEqual(set(item["claimTypes"]), memory_fabric.ALLOWED_CLAIM_TYPES)
                self.assertTrue(self.resolve(item, "approve", claimType="working_hypothesis")["ok"])
            else:
                self.assertTrue(self.resolve(item, "approve")["ok"])
            current = fabric.get_entry(entry["id"])
            self.assertEqual(current["claim_type"], "working_hypothesis")
            with self.assertRaises(ValueError):
                self.resolve(item, "approve", claimType="verified_observation")
            self.assertEqual(fabric.get_entry(entry["id"]), current)

    def test_hypotheses_use_actual_proposal_id_and_support_the_legacy_rail(self):
        (self.ws / "notes.txt").write_text("Evidence", encoding="utf8")
        fabric = memory_fabric.MemoryFabric(self.ws)
        source = dict(file_line="notes.txt:L1")
        mem = fabric.propose_memory(title="Hypothesis", body="Testable", claim_type="working_hypothesis",
                                    provenance=source)
        fabric.decide_proposal(mem["id"], action="approve", reviewer="user")
        prop = fabric.propose_hypothesis_evolution(mem["id"], proposed_outcome="tested", evidence_note="Trial",
                                                   provenance=source)
        item, = self.snapshot()["inbox"]
        self.assertEqual(item["proposalId"], prop["proposalId"])
        self.assertIn("Hypothesis", item["title"])
        self.assertIn("人工意见", item["title"])
        self.assertIn("notes.txt:L1", item["subtitle"])
        legacy = dict(item, id=f"inbox:mem_entry:{self.pid}:{prop['proposalId']}")
        self.assertTrue(self.resolve(legacy, "reject")["ok"])
        self.assertEqual(fabric.list_hypothesis_proposals(), [])
        self.assertEqual(fabric.get_entry(mem["id"])["review_state"], "approved")

    def test_formal_result_card_freezes_sources_and_requires_explicit_decisions(self):
        (self.ws / "question.md").write_text("question", encoding="utf8")
        result = self.ws / "run.txt"
        result.write_text("effect beyond margin", encoding="utf8")
        fabric = memory_fabric.MemoryFabric(self.ws)
        hyp = fabric.propose_memory(title="Effect", body="Testable", claim_type="working_hypothesis",
                                    provenance=dict(file_line="question.md:L1"), created_by="user", auto_approve=True)
        prop = fabric.propose_hypothesis_evolution(hyp["id"], proposed_outcome="supported",
                                                  evidence_note="gain", provenance=dict(file_line="run.txt:L1"))
        item, = self.snapshot()["inbox"]
        self.assertIn("支持", item["title"])
        self.assertIn("run.txt:L1", item["subtitle"])
        args = dict(action="review-hypothesis-proposal", proposalId=prop["proposalId"])
        for request in (args, dict(args, decision="not-an-action")):
            with self.assertRaises(ValueError):
                self.library.lab_resources(self.pid, "r18-front", request)
        result.write_text("changed", encoding="utf8")
        with self.assertRaises(ValueError):
            self.resolve(item, "approve")
        self.assertEqual(fabric.get_entry(hyp["id"]), hyp)
        self.assertTrue(self.resolve(item, "reject")["ok"])
        with self.assertRaises(ValueError):
            self.library.lab_resources(self.pid, "r18-front", dict(args, decision="approve"))

    def test_revocation_while_waiting_for_hypothesis_review_prevents_both_writes(self):
        from workbench.project import AccessDenied, Project
        (self.ws / "initial.md").write_bytes(b"question")
        (self.ws / "trial.txt").write_bytes(b"new result")
        fabric = memory_fabric.MemoryFabric(self.ws)
        source = dict(file_line="trial.txt:L1")
        check = Project.check
        def revoke_after_lock(project, lease, operation="read"):
            if waiting and operation == "write":
                project.leave(lease)
            return check(project, lease, operation)
        def locked(*args, **kwargs):
            nonlocal waiting
            waiting = True
            return original(*args, **kwargs)
        for operation in ("direct", "approve", "reject", "mission-approve", "mission-reject"):
            waiting = False
            hyp = fabric.propose_memory(title=operation, body="hypothesis", claim_type="working_hypothesis",
                                        provenance=dict(file_line="initial.md:L1"), created_by="user", auto_approve=True)
            prop = fabric.propose_hypothesis_evolution(hyp["id"], proposed_outcome="supported",
                                                      evidence_note="gain", provenance=source)
            item = next(i for i in self.snapshot()["inbox"] if i["proposalId"] == prop["proposalId"])
            if operation.endswith("reject"):
                owner, method = memory_fabric.MemoryFabric, "_pending_hypothesis_proposal"
            else:
                owner, method = memory_fabric, "_checked_sources"
            original = getattr(owner, method)
            with self.subTest(operation=operation), patch.object(Project, "check", revoke_after_lock), \
                    patch.object(owner, method, locked), self.assertRaises(AccessDenied):
                if operation.startswith("mission-"):
                    self.resolve(item, operation.removeprefix("mission-"))
                elif operation == "direct":
                    self.library.lab_resources(self.pid, "r18-front", dict(action="evolve-hypothesis",
                        memoryId=hyp["id"], expectedRevision=hyp["revision"], outcome="supported",
                        evidenceNote="new result", provenance=source))
                else:
                    self.library.lab_resources(self.pid, "r18-front", dict(action="review-hypothesis-proposal",
                        proposalId=prop["proposalId"], decision=operation))
            self.assertEqual(fabric.get_entry(hyp["id"]), hyp)
            self.assertIn(prop, fabric.list_hypothesis_proposals())

    def test_step_and_diff_only_count_the_visible_generation(self):
        with self.library.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.execute(session_plan.PLAN_SCHEMA)
            db.execute(local_file_changes.DDL)
            for pos, label in enumerate(("Visible", "Previous")):
                generation = lease.generation - pos
                steps = '[{"id":"s","title":"%s","status":"in_progress"}]' % label
                db.execute("INSERT INTO session_plans VALUES (?,?,?,?,?,?,?,?)",
                           (self.chat, lease.sid, generation, 1, "Plan", steps, "", pos))
                db.execute("INSERT INTO session_file_changes VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (label, self.chat, lease.sid, generation, label, label, b"", b"one\n", "a", "b", "applied"))
        card, = self.snapshot()["missions"]
        self.assertEqual(card["focus"], "Visible")
        self.assertEqual(card["diffStats"], dict(filesChanged=1, additions=1, deletions=0))

    def test_mixed_inline_diff_and_malformed_preview_do_not_drop_other_sessions(self):
        second = self.library.new_chat(self.pid)["id"]
        rows = {self.chat: dict(id=self.chat, active=True, preview=dict(stepTotal="bad"),
                                fileChanges=[dict(addedLines=1), dict(diff="--- before\n+++ after\n-x\n+y")]),
                second: dict(id=second, messages=[dict(content="Healthy")])}
        with patch.object(self.library, "_mission_details", side_effect=lambda _db, _lease, cid, _model: rows[cid]):
            cards = {card["chatId"]: card for card in self.snapshot()["missions"]}
        self.assertEqual(cards[second]["focus"], "Healthy")
        self.assertEqual(cards[self.chat]["diffStats"], dict(filesChanged=2, additions=2, deletions=1))

    def workflow(self, **fields):
        state = dict(id="wf_review", chatId=self.chat, status="awaiting_human_gate",
                     tasks={k: dict(tool="sciauto_list_files") for k in ("one", "two")},
                     nodeStates={"one": "awaiting_human_gate", "two": "awaiting_human_gate"})
        return dag.save_workflow_state(self.ws, {**state, **fields})

    def test_badge_keeps_project_actions_and_alerts_without_diff_or_live_progress(self):
        self.workflow()
        alert = dict(id="a", severity="warn",title="Check",summary="One",projectId=self.pid,
                     artifactPath="summary",createdAt=0)
        with patch.object(mc.mission_pending,"automation_summary",return_value=([alert], 0)), \
                patch.object(mc.experience_evolver.RepoMicroSkillStore,"snapshot",
                             return_value={"candidates":[dict(skillId="skill",title="Audit")]}):
            full = self.snapshot()
            self.assertCountEqual([it["kind"] for it in full["inbox"]],
                                  ["automation_alert","dag_breakpoint","micro_skill_candidate"])
            with patch.object(mc, "_session_details",side_effect=AssertionError("unneeded session plans")), \
                    patch.object(dag, "program_counters",side_effect=AssertionError("unneeded program progress")):
                badge = self.library.mission_control_rpc(self.pid,"snapshot",
                                                        {"projectFilter":self.pid,"inboxCountOnly":True})
                self.assertEqual(badge["summary"],{"inboxCount":len(full["inbox"])})
                self.assertNotIn("inbox",badge)
                self.assertNotIn("missions",badge)

    def test_workflow_progress_is_read_only_and_never_promises_an_unverified_retry(self):
        for status, node, expected in (
            ("ready", "ready", "可恢复"),
            ("running", "running", "进度待核对"),
            ("blocked", "effect_unknown", "待核对"),
            ("blocked", "conflict", "待核对"),
            ("blocked", "accepted", "等待结果"),
            ("blocked", "failed", "需处理"),
            ("paused", "paused", "已暂停"),
            ("complete", "done", "已完成"),
        ):
            with self.subTest(status=status, node=node):
                done = ["one", "two"] if node == "done" else ["one"]
                path = self.workflow(status=status, done=done, nodeStates={"one": "done", "two": node},
                                     pending=[] if node == "done" else [{"id": "two"}])
                before = path.read_bytes()
                snapshot = self.snapshot()
                card, = [m for m in snapshot["missions"] if m["kind"] == "dag"]
                self.assertEqual(card["workflowLabel"], expected)
                self.assertEqual(card["stepProgress"]["label"], f"已完成 {len(done)}/2")
                self.assertNotIn("并行波次执行中", card["focus"])
                self.assertEqual((card["projectId"], card["chatId"], card["workflowId"]),
                                 (self.pid, self.chat, "wf_review"))
                self.assertEqual(snapshot["inbox"], [])
                self.assertEqual(path.read_bytes(), before)

    def test_dag_snapshot_and_writes_honor_owner_and_conversation(self):
        path = self.workflow(actor="somebody-else")
        self.assertFalse(self.snapshot()["inbox"])
        self.assertEqual(mc.snapshot_mission_control(self.library, self.pid, inbox_count_only=True)["summary"]["inboxCount"], 0)
        with self.assertRaises(PermissionError):
            mc.resolve_inbox_item(self.library, self.pid, dict(workflowId="wf_review", decision="pause"))
        self.workflow()
        snapshot = self.snapshot()
        item, = snapshot["inbox"]
        self.assertEqual(item["chatId"], self.chat)
        self.assertEqual(snapshot["missions"][-1]["pendingInboxId"], item["id"])
        before = path.read_bytes()
        other = self.library.new_chat(self.pid)["id"]
        with self.assertRaises(PermissionError):
            self.resolve(item, "reject", chatId=other)
        with self.assertRaises(ValueError):
            self.resolve(item, "approve", gatedNodes=["one"])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.resolve(item, "reject", executeNow=True)["workflowStatus"], "paused")

    def test_same_gate_name_but_changed_arguments_require_a_fresh_review(self):
        path = self.workflow()
        item, = self.snapshot()["inbox"]
        state = dag.load_workflow_state(self.ws, "wf_review")
        state["tasks"]["one"]["args"] = {"path": "changed"}
        dag.save_workflow_state(self.ws, state)
        changed = path.read_bytes()
        with self.assertRaises(ValueError):
            self.resolve(item, "approve")
        refreshed, = self.snapshot()["inbox"]
        self.assertNotEqual(item["id"], refreshed["id"])
        for fields in (dict(workflowRevision=item["workflowRevision"]),
                       dict(itemId=f"inbox:dag:{self.pid}:wf_review"), dict(itemId="", workflowRevision=None)):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.resolve(refreshed, "approve", **fields)
        self.assertEqual(path.read_bytes(), changed)
        self.assertEqual(self.resolve(refreshed, "approve")["workflowStatus"], "ready")

    def test_second_gate_failure_never_partially_approves_the_first(self):
        path = self.workflow(pilotGates={"two": {}})
        item, = self.snapshot()["inbox"]
        original = path.read_bytes()
        with patch("workbench.dag_pilot.assess", return_value={"decision": "stop", "status": "failed"}):
            with self.assertRaisesRegex(ValueError, "failed"):
                self.resolve(item, "approve")
        self.assertEqual(path.read_bytes(), original)
        with patch("workbench.dag_pilot.assess", return_value={"decision": "continue", "version": "v1"}):
            self.assertEqual(self.resolve(item, "approve")["workflowStatus"], "ready")
        self.assertEqual(set(dag.load_workflow_state(self.ws, "wf_review")["approvedGates"]), {"one", "two"})
