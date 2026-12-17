"""Execution switches and handoff intents at the live workbench RPC boundary."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_backend import Library
from sciauto.contracts import DomainError
from workbench import dag_executor, mission_control


class IntentValidation(unittest.TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(tempfile.TemporaryDirectory())), [])
        project = self.lib.create("RPC fixture")
        self.pid = project["id"]
        self.root = Path(project["workdir"])
        self.chat = self.lib.new_chat(self.pid)["id"]
        self.nodes = [dict(id=name, tool="sciauto_list_files") for name in ("first", "second")]

    def rpc(self, action, **fields):
        return self.lib.lab_resources(self.pid, "r18-front", dict(action=action, chat=self.chat, **fields))

    def test_create_requires_a_boolean_before_scheduling_or_saving(self):
        with patch.object(dag_executor, "execute_dag_workflow", side_effect=AssertionError("unexpected run")):
            for value in ("false", "true", 1, 0, [], None):
                with self.subTest(value=value):
                    with self.assertRaises(DomainError) as raised:
                        self.rpc("workflow-create", workflowId="wf_check", nodes=self.nodes, executeNow=value)
                    self.assertEqual(raised.exception.http_status, 422)
            self.assertEqual(self.rpc("workflows-list")["workflows"], [])
            self.rpc("workflow-create", workflowId="wf_check", nodes=self.nodes, executeNow=False)
        self.assertEqual([r["id"] for r in self.rpc("workflows-list")["workflows"]], ["wf_check"])

    def test_creation_retry_recovers_the_original_receipt_without_dispatch(self):
        request = dict(intent="e"*32, workflowId="wf_"+"e"*32, nodes=self.nodes, executeNow=True)
        with patch.object(dag_executor, "_run_waves", wraps=dag_executor._run_waves) as waves:
            result = self.rpc("workflow-create", **request)
            replay = self.rpc("workflow-create", **request)
            self.assertEqual(waves.call_count, 1)
        self.assertTrue(result["ok"])
        self.assertEqual(result["workflowId"], replay["workflowId"])
        self.assertEqual(result["status"], replay["status"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(len(self.rpc("workflows-list")["workflows"]), 1)

    def test_interrupted_launch_is_visible_and_requires_an_explicit_run(self):
        request = dict(intent="c"*32, nodes=self.nodes, executeNow=True)
        with patch.object(dag_executor, "_run_waves", side_effect=TimeoutError("timeout")) as waves:
            with self.assertRaises(TimeoutError):
                self.rpc("workflow-create", **request)
            replay = self.rpc("workflow-create", **request)
            self.assertEqual(waves.call_count, 1)
        self.assertTrue(replay["replayed"])
        self.assertFalse(replay["ok"])
        self.assertEqual(replay["status"], "ready")
        self.assertEqual(replay["workflowId"], "wf_"+"c"*32)

    def test_simultaneous_creates_share_one_launch_and_keep_the_human_gate(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        self.nodes[1].update(after=["first"], requiresHumanApproval=True)
        gate = Barrier(2, timeout=5)

        def launch():
            gate.wait()
            return self.rpc("workflow-create", intent="f"*32, nodes=self.nodes, executeNow=True)

        with patch.object(dag_executor, "_run_waves", wraps=dag_executor._run_waves) as waves:
            with ThreadPoolExecutor(max_workers=2) as pool:
                requests = [pool.submit(launch) for _ in range(2)]
                replies = [future.result(timeout=15) for future in requests]
            self.assertEqual(waves.call_count, 1)
        self.assertEqual({r["replayed"] for r in replies}, {True, False})
        self.assertEqual({r["status"] for r in replies}, {"awaiting_human_gate"})
        persisted, = self.rpc("workflows-list")["workflows"]
        self.assertEqual(persisted["done"], ["first"])
        self.assertEqual(persisted["gatedNodes"], ["second"])

    def test_creation_intent_binds_chat_nodes_and_explicit_execution_choice(self):
        request = dict(intent="d"*32, nodes=self.nodes, executeNow=False)
        self.rpc("workflow-create", **request)
        with patch.object(dag_executor, "_run_waves", side_effect=AssertionError("unexpected run")):
            for override in [dict(executeNow=True), dict(nodes=self.nodes[::-1]), dict(objective="other")]:
                with self.subTest(override=override):
                    with self.assertRaises(DomainError) as raised:
                        self.rpc("workflow-create", **{**request, **override})
                    self.assertEqual(raised.exception.http_status, 409)
            self.chat = self.lib.new_chat(self.pid)["id"]
            with self.assertRaises(PermissionError):
                self.rpc("workflow-create", **request)
        self.assertEqual(self.rpc("workflows-list")["workflows"], [])

    def test_malformed_or_inconsistent_creation_intents_are_not_saved(self):
        for extra in (dict(intent=None), dict(intent=True), dict(intent="bad"), dict(intent="a"*32, workflowId="other")):
            with self.subTest(extra=extra):
                with self.assertRaises(DomainError) as raised:
                    self.rpc("workflow-create", nodes=self.nodes, **extra)
                self.assertEqual(raised.exception.http_status, 422)
        self.assertEqual(self.rpc("workflows-list")["workflows"], [])

    def test_invalid_request_leaves_saved_graph_unchanged(self):
        self.rpc("workflow-create", workflowId="wf_check", nodes=self.nodes)
        def state():
            return dag_executor.load_workflow_state(self.root, "wf_check")
        before = state()
        with patch.object(dag_executor, "run_workflow_from_rpc", side_effect=AssertionError("unexpected run")):
            for fields in (dict(executeNow="false"), dict(overrideArgs='{"x":1,"x":2}'),
                           dict(overrideArgs='{"x":NaN}'), dict(overrideArgs='{"x":1e999}'),
                           dict(nodeOp="run", executeNow=False), dict(nodeOp="resume_workflow", executeNow=False)):
                with self.subTest(fields=fields):
                    with self.assertRaises(DomainError) as raised:
                        self.rpc("workflow-node", workflowId="wf_check", node="first",
                                 **{"nodeOp": "toggle_breakpoint", **fields})
                    self.assertEqual(raised.exception.http_status, 422)
                    self.assertEqual(state(), before)

    def test_invalid_handoff_cannot_reserve_a_chat(self):
        with patch("local_turns.handoff_clean_chat", side_effect=AssertionError("unexpected handoff")):
            for fields in (dict(autoContinue="false"), dict(autoContinue=0), dict(autoContinue=None),
                           dict(intent=""), dict(intent="bad"), dict(intent=None),
                           dict(intent=12345678901234567890123456789012), dict(intent="a" * 32 + " ")):
                with self.subTest(fields=fields):
                    with self.assertRaises(DomainError) as raised:
                        self.rpc("clean-window-handoff", **fields)
                    self.assertEqual(raised.exception.http_status, 422)

    def test_personal_handoff_flag_is_checked_before_any_preference_update(self):
        with patch("local_host_desktop.set_preference", side_effect=AssertionError("unexpected update")):
            with self.assertRaises(DomainError):
                self.lib.lab_resources("", "r18-front", dict(action="set-watermarks", autoHandoff="false",
                                                             softWatermarkPct=72, hardWatermarkPct=87))

    def test_legacy_handoff_and_explicit_replays(self):
        implicit = self.rpc("clean-window-handoff")
        explicit = dict(intent="b" * 32, autoContinue=False)
        result = self.rpc("clean-window-handoff", **explicit)
        replay = self.rpc("clean-window-handoff", **explicit)
        self.assertNotEqual(implicit["targetChatId"], result["targetChatId"])
        self.assertEqual(result["targetChatId"], replay["targetChatId"])
        self.assertFalse(result["requestedAuto"])

    def question_fixture(self, mode="research"):
        questions = [
            dict(id="one", question="方案", options=["A", "B"], isMultiSelect=False),
            dict(id="many", question="指标", options=["X", "Y"], isMultiSelect=True),
        ]
        offered = dict(sourceJob="job", callId="call", kind="answer", revision=1, digest="d" * 64, questions=questions)
        conv = dict(turnDecision=offered, options=dict(mode=mode), messages=[dict(role="assistant")])
        self.enterContext(patch.object(self.lib, "conversation", return_value=conv))
        # Snapshot reads use the scoped, read-only decision projection. Resolution
        # independently rechecks the current conversation before dispatch.
        def decisions(db,lease,chat_ids=None,*,faults=None):
            current = conv["turnDecision"]
            if not current or lease.project != self.pid or (chat_ids is not None and self.chat not in chat_ids):
                return {}
            return {self.chat:current}
        self.enterContext(patch.object(mission_control.mission_pending, "pending_decisions", side_effect=decisions))
        self.enterContext(patch.object(self.lib, "_mission_details", return_value={"options":conv["options"]}))
        self.models = self.enterContext(patch.object(self.lib, "models", return_value=dict(recommended="model", version="v")))
        self.send = self.enterContext(patch.object(self.lib, "send_turn", return_value=dict(status="done")))
        items = mission_control.snapshot_mission_control(self.lib, self.pid)["inbox"]
        item = next(i for i in items if i.get("chatId") == self.chat)
        self.assertEqual(item["kind"], "ask_question")
        self.models.reset_mock()
        return conv, dict(itemId=item["id"], projectId=self.pid, chatId=self.chat, decision="approve",
                          answers=dict(one=["B"], many=["Y", "X"]), turnDecision=dict(offered))

    def test_question_requires_exactly_the_selected_answers_before_dispatch(self):
        _, request = self.question_fixture()
        for answers in (None, {}, dict(one=["A"]), dict(one=[], many=["X"]), dict(one=["A", "B"], many=["X"]),
                        dict(one=["A"], many=["X", "X"]), dict(one=["B"], many=["X", "Z"]),
                        dict(one=["B"], many=[1]), dict(one=["A"], many=["X"], extra=["X"])):
            with self.subTest(answers=answers), self.assertRaises(ValueError):
                mission_control.resolve_inbox_item(self.lib, self.pid, dict(request, answers=answers, note="补充"))
        self.models.assert_not_called()
        self.send.assert_not_called()

    def test_question_rejects_stale_item_even_when_choices_are_unchanged(self):
        conv, request = self.question_fixture()
        for field, value in (("revision", True), ("revision", 0), ("sourceJob", "old"), ("digest", "x")):
            old = {**request["turnDecision"], field: value}
            with self.subTest(field=field), self.assertRaises(ValueError):
                mission_control.resolve_inbox_item(self.lib, self.pid, dict(request, turnDecision=old))
        request.pop("turnDecision")
        conv["turnDecision"]["sourceJob"] = "next"
        with self.assertRaises(ValueError):
            mission_control.resolve_inbox_item(self.lib, self.pid, request)
        conv["turnDecision"] = None
        with self.assertRaises(ValueError):
            mission_control.resolve_inbox_item(self.lib, self.pid, request)
        self.models.assert_not_called()
        self.send.assert_not_called()

    def test_plan_cannot_skip_question_and_keeps_the_selected_order(self):
        _, request = self.question_fixture("plan")
        stale_plan = dict(request, itemId=f"inbox:plan:{self.pid}:{self.chat}")
        with self.assertRaises(ValueError):
            mission_control.resolve_inbox_item(self.lib, self.pid, stale_plan)
        self.send.assert_not_called()
        mission_control.resolve_inbox_item(self.lib, self.pid, request)
        args = self.send.call_args.args
        self.assertEqual(args[5], "方案：B\n指标：Y、X")
        self.assertEqual(args[6]["mode"], "plan")
        self.assertEqual(args[-1]["answers"], request["answers"])

    def test_legacy_caller_can_use_snapshot_item_without_turn_decision(self):
        _, request = self.question_fixture()
        request.pop("turnDecision")
        request["answers"]["one"] = "B"
        mission_control.resolve_inbox_item(self.lib, self.pid, request)
        self.assertEqual(self.send.call_args.args[-1]["answers"], dict(one=["B"], many=["Y", "X"]))

    def test_plan_approval_binds_the_shown_revision_and_project(self):
        conv, _ = self.question_fixture("plan")
        td = conv["turnDecision"]
        td.update(kind="proceed", callId="", questions=[])
        snap = mission_control.snapshot_mission_control(self.lib, self.pid)
        plan = next(i for i in snap["inbox"] if i["kind"] == "plan_approval")
        request = dict(projectId=self.pid, chatId=self.chat, itemId=plan["id"], decision="approve")
        for override in (dict(turnDecision=dict(td, digest="old")), dict(decision="invalid"),
                         dict(decision=False), dict(decision=""), dict(projectId="different")):
            with self.subTest(override=override), self.assertRaises(ValueError):
                mission_control.resolve_inbox_item(self.lib, self.pid, {**request, **override})
        td["revision"] += 1
        with self.assertRaises(ValueError):
            mission_control.resolve_inbox_item(self.lib, self.pid, request)
        conv["turnDecision"] = None
        with self.assertRaises(ValueError):
            mission_control.resolve_inbox_item(self.lib, self.pid, request)
        self.send.assert_not_called()
        self.assertFalse(any(i["kind"] == "plan_approval" for i in
                         mission_control.snapshot_mission_control(self.lib, self.pid)["inbox"]))

    def test_unversioned_question_id_requires_the_exact_current_decision(self):
        _, request = self.question_fixture()
        request["itemId"] = f"inbox:ask:{self.pid}:{self.chat}"
        original = request.pop("turnDecision")
        for fields in ({}, dict(turnDecision=None), dict(turnDecision=original, decision="reject")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                mission_control.resolve_inbox_item(self.lib, self.pid, {**request, **fields})
        self.send.assert_not_called()
        mission_control.resolve_inbox_item(self.lib, self.pid, dict(request, turnDecision=original))
        self.assertEqual(self.send.call_args.args[-1]["sourceJob"], original["sourceJob"])

    def test_inbox_rejects_non_boolean_before_requeue(self):
        with self.assertRaisesRegex(ValueError, "executeNow"):
            mission_control.resolve_inbox_item(self.lib, self.pid, dict(workflowId="wf_check", executeNow="false"))
