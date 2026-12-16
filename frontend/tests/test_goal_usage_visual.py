"""Accounting at the goal wire boundary, without provider connections."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import local_goal_model as planner
from workbench import parallel_subagents, request_scope, telemetry


class GoalUsage(TestCase):
    def test_session_diagnostics_verify_project_and_omit_foreign_rounds(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from workbench.project import AccessDenied
        from local_backend import Library
        from rpc.evolution_rpc import _handle_context_timeline as read
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        key = lib.create("one")["id"]
        other = lib.create("two")["id"]
        with lib.selected(key) as (_, lease, jobs):
            chat = jobs.new_chat(lease)
        telemetry.record_turn_telemetry(chat, "job", thinking="private", usage={"input_tokens":10})
        telemetry.record_gateway_round(host="mock", model="other-workspace", input_tokens=400)
        with self.assertRaises(AccessDenied):
            read(lib,other,{"chat":chat})
        view = read(lib,key,{"chat":chat})
        self.assertNotIn("private", str(view))
        self.assertNotIn("other-workspace", str(view))
        self.assertEqual(view["chatTimeline"][0]["inputTokens"],10)

    def test_only_lead_successes_are_added_to_parent(self):
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        model = SimpleNamespace(id="test")
        lib, run = Mock(), Mock(chat="scope", identity="job")
        run.edit.return_value = nullcontext({"model":"test", "label":"test"})
        catalog = lib.manager.catalogue.return_value
        catalog.process = "verified"
        catalog.match.return_value = model
        lib.manager.connect.return_value = nullcontext(object())
        usage = {"input_tokens":120,"cache_read_input_tokens":60,"output_tokens":9}
        receipt = SimpleNamespace(usage=usage)
        with patch.object(planner,"process_key",return_value="verified"), \
                patch.object(request_scope,"scope",return_value=nullcontext()), \
                patch.object(planner.wire,"streaming",return_value=("end_turn", [])) as send:
            def invoke(**opts):
                return planner.infer(lib,run,{"model":"test"},receipt,**opts)
            self.assertEqual(invoke(), ("end_turn", []))
            invoke(child="ticket")
            token = parallel_subagents.current_lane.set(("job","child","review"))
            try:
                invoke()
            finally:
                parallel_subagents.current_lane.reset(token)
            send.side_effect = OSError("unavailable")
            with self.assertRaises(OSError):
                invoke()
        result = telemetry.context_efficiency_snapshot("scope")
        self.assertEqual(result["family"]["familyTotalTokens"],129)
        row, = result["chatTimeline"]
        self.assertEqual((row["model"],row["cacheReadTokens"]),("test",60))
