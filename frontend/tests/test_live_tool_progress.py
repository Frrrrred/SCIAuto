"""Live status before the final model response, using a synthetic desktop project."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_session_turns as fixture
from workbench import research_turn, turns


TOOL = "sciauto_read_file"


def read(index):
    return dict(type="tool_use", id=f"private-id-{index}", name=TOOL, input={"path":f"private-{index}.txt"})


class LiveTools(TestCase):
    def test_connector_error_and_exception_are_not_successes(self):
        job = SimpleNamespace(id="test", turn={}, lease=SimpleNamespace(sid="owner"), chat="chat")
        live = turns.LiveReplies()
        live.watch("project", job)
        reply = research_turn.Reply()
        def dispatch(index):
            return research_turn._execute_one_call(reply,job,read(index),lambda:None,None,None,None)
        with patch.object(reply, "dispatch", return_value='{"isError":true,"detail":"private"}'):
            dispatch(1)
        with patch.object(reply, "dispatch", side_effect=PermissionError("private")), self.assertRaises(PermissionError):
            dispatch(2)
        with patch.object(reply, "dispatch", return_value='{"isError":true,"detail":"private"}'), \
             patch("workbench.services.spill_store.maybe_spill_tool_output",return_value='{"ok":true,"spilled":true}'):
            dispatch(3)
        view = live.read_rich(job.id)
        self.assertEqual([s["status"] for s in view["steps"]], ["failed","failed","failed"])
        self.assertNotIn("private",str(view))

    def test_research_permission_execution_and_completion_precede_final_answer(self):
        f = fixture.ConversationTurns()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.enterContext(patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(f.root/"vault")))
        options = {**f.options,"mode":"research"}
        f.lib.set_options(*f.scope, f.ver, f.model.id, options)
        f.lib.tool_policy(*f.scope, TOOL, "ask", 0)
        waiting, running, more = [], [], []
        def preview():
            return f.lib.turn_preview(*f.scope)["preview"]
        def permission(_seconds):
            if len(waiting) >= 2:
                raise AssertionError("permission not delivered")
            waiting.append(preview())
            call, = [c for c in f.lib.conversation(*f.scope)["toolPermissions"]["calls"] if c["status"]=="pending"]
            f.lib.answer_tool(*f.scope, call["id"], "allow", call["revision"])
        def tool(_ctx, name, args):
            running.append(preview())
            return json.dumps(dict(ok=len(running)==1, value="private result"))
        def stream(_owner, body, _model, send, receipt, publish, check, **kwargs):
            if not running:
                publish(0, "starting")
                return "tool_use", [dict(type="thinking", thinking="private thought"), read(1), read(2)]
            more.append(preview())
            return "end_turn", [dict(type="text",text="complete")]
        with patch.object(f.lib.manager,"connect"), patch("workbench.jobs.process_key", return_value=(45,3)), \
                patch("workbench.wire.published",return_value=(f.model,)), patch("workbench.wire.streaming",side_effect=stream), \
                patch("workbench.agent_tools.execute_tool",side_effect=tool), patch("workbench.turn_permission.sleep",side_effect=permission):
            result = f.send(options=options)
        self.assertEqual(result["status"], "done")
        self.assertEqual(len(waiting), 2)
        item = lambda status: dict(step=1, tool=TOOL, status=status)
        self.assertEqual(waiting[0]["steps"], [item("waiting")])
        self.assertEqual(running[0]["steps"], [item("running")])
        self.assertEqual(waiting[1]["steps"], [item("done"), item("waiting")])
        self.assertEqual(running[1]["steps"], [item("done"), item("running")])
        self.assertEqual(more[0]["steps"], [item("done"), item("failed")])
        self.assertEqual((more[0]["text"],more[0]["step"]), ("starting",2))
        self.assertNotIn("private", str([waiting, running, more]))
        self.assertIsNone(f.lib.turn_preview(*f.scope)["preview"])
        cards = f.lib.conversation(*f.scope)["messages"][-1]["tools"]
        self.assertEqual([card.get("isError") for card in cards], [False, True])
        self.assertTrue(all("callId" not in card for card in cards))

    def test_scoped_bounded_snapshot_and_non_disclosure(self):
        notifications = []
        def notify(topic, **scope):
            notifications.append((topic,scope))
        live, unrelated = turns.LiveReplies(notify), turns.LiveReplies(notify)
        task = SimpleNamespace(id="j", lease=SimpleNamespace(sid="owner"), chat="chat", project_path=Path("synthetic"))
        live.watch("p", task)
        tool = turns.LiveReplies.tool_status
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["secret.csv"]):
            turns.LiveReplies.update_meta(task.id, activeTool=TOOL)
            self.assertNotIn(TOOL, str(live.read_rich(task.id)))
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=[]):
            for i in range(13):
                turns.LiveReplies.advance_step(task.id, step=i+1, max_steps=20)
                tool(task.id, read(i), "running")
                tool(task.id, read(i), "done")
            before = live.read_rich(task.id)["steps"]
            self.assertEqual([row["step"] for row in before], list(range(2,14)))
            self.assertEqual(unrelated.read_rich(task.id)["steps"], [])
            with turns.LiveReplies.suppress(task.id):
                with turns.LiveReplies.suppress(task.id):
                    tool(task.id, read(19), "running")
                tool(task.id, read(20), "running")
                self.assertEqual(live.read_rich(task.id)["steps"], [])
            self.assertEqual(live.read_rich(task.id)["steps"], before)
            tool(task.id, dict(read(21),name="private-model-text"), "running")
            self.assertNotIn("private", str(live.read_rich(task.id)))
            self.assertNotIn("private", str(notifications))
            self.assertNotIn(TOOL, str(notifications))
            self.assertTrue(any(topic=="turn-preview" for topic,_ in notifications))
        with patch("workbench.hooks._list_blind_locks_readonly", return_value=["secret.csv"]):
            self.assertNotIn(TOOL, str(live.read_rich(task.id)))
        with patch("workbench.hooks._list_blind_locks_readonly", side_effect=PermissionError("private")):
            self.assertNotIn(TOOL, str(live.read_rich(task.id)))
        live.discard(task.id)
        self.assertEqual(live.read_rich(task.id)["steps"], [])
