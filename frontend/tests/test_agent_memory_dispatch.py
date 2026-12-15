"""An ordinary Jobs turn dispatches simultaneous synthetic read-only specialists."""
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import patch

import local_hindsight
from frontend.tests import test_official_inputs as fixture
from workbench import parallel_subagents as lanes, tool_permissions, turn_permission


PROMPT = "Use parallel subagents to check regression"
MARKER = "synthetic-calibration-7391"
TOOL = "sciauto_delegate_parallel"
BRANCHES = [
    ("estimator", "check regression assumptions", "full"),
    ("typography", "inspect margins", "full"),
    ("indexer", "list regression files", "metadata"),
    ("theory", "describe regression", "none"),
]


class AgentMemoryDispatch(TestCase):
    def setUp(self):
        fx = self.fx = fixture.OfficialAttachments()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        self.lib, self.pid = fx.lib, fx.pid
        self.lib.manager.admit.side_effect = lambda endpoint: nullcontext()
        self.enterContext(patch("local_memory_search.semantic_scores", side_effect=OSError()))
        self.transport = self.enterContext(patch.object(
            local_hindsight, "_exchange", return_value={"port": local_hindsight.transport.port()}))
        self.setting("enable")
        row = self.lib.save_memory(self.pid, None, None,
            dict(title="Regression protocol", description=PROMPT, body=MARKER, type="reference"))
        self.lib.set_memory_policy(self.pid, row["filename"], row["version"], 0, True)
        self.children = {}
        self.main = []
        self.fx.answer.side_effect = self.model

    def setting(self, action):
        return self.lib.lab_resources(self.pid, "r12-memory-hindsight", dict(action=action))

    def model(self, owner, body, model, dispatch, *args, **kwargs):
        dispatch(lambda: None)
        lane = lanes.current_lane.get()
        if lane:
            job, child, role = lane
            self.children[role] = (job, child, str(body["messages"]))
        else:
            self.main.append(str(body["messages"]))
            if len(self.main) == 1:
                self.assertIn(TOOL, [item["name"] for item in body["tools"]])
                tasks = [dict(role=r, objective=o, data_access_level=d,
                              justification_category="parallel_speedup") for r, o, d in BRANCHES]
                return "tool_use", [dict(type="tool_use", id="synthetic-call", name=TOOL, input={"tasks":tasks})]
        return "end_turn", [dict(type="text", text="synthetic result")]

    def run_turn(self):
        original = turn_permission.once
        def approve(jobs, task, call):
            self.assertEqual(call["name"], TOOL)
            status = original(jobs, task, call)
            if status == "pending":
                who = tool_permissions.scope(task.chat, task.lease)
                key = tool_permissions.request_key(who, task.id, call["id"])
                with jobs.project.transaction(write=True) as db:
                    item = tool_permissions.get(db, who, key)
                    tool_permissions.answer(db, who, key, "allow", item["revision"])
                status = original(jobs, task, call)
                self.assertEqual(status, "allowed")
            return status
        with patch.object(turn_permission, "once", approve):
            result = self.lib.start_home_turn(
                self.pid, self.lib.draft_models()["version"], fixture.OFFICIAL, "b"*32, PROMPT,
                None, [], {"mode":"research", "effort":"default"})
        self.assertEqual(result["status"], "done")
        self.assertIn(MARKER, self.main[0])
        self.assertEqual(set(self.children), {r for r, _, _ in BRANCHES}, self.main[-1][-700:])
        self.assertEqual(lanes.current_memory_focus.get(), "")
        self.transport.assert_called_once()
        self.assertNotIn(MARKER, str(self.lib.conversation(self.pid, result["id"])))

    def test_only_relevant_full_read_child_gets_ephemeral_memory(self):
        self.setting("share_on")
        self.run_turn()
        job, = {row[0] for row in self.children.values()}
        with self.lib.selected(self.pid) as (project, _, _), project.transaction() as db:
            for role, (_, child, prompt) in self.children.items():
                self.assertEqual(MARKER in prompt, role == "estimator", role)
                transcript = project.path / ".sciauto" / "subagents" / (child + ".jsonl")
                history = transcript.read_text(encoding="utf-8")
                self.assertTrue(history.strip())
                self.assertNotIn(MARKER, history)
                saved = [row[0] for row in db.execute(
                    "SELECT m.text FROM messages m JOIN jobs j ON m.job=j.id WHERE j.chat=?", (child,))]
                self.assertIn("synthetic result", saved)
                self.assertNotIn(MARKER, str(saved))
            events = lanes.recorded_lanes(project.path, job)
            self.assertEqual(len(events), len(BRANCHES))
            self.assertNotIn(MARKER, str(events))

    def test_sharing_off_keeps_automatic_memory_with_parent(self):
        self.run_turn()
        self.assertNotIn(MARKER, str(self.children))
