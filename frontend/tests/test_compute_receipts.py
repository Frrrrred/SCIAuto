"""Desktop connector dispatch with isolated project data and a mock transport."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library


class ComputeReceipts(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(root/"library", [])
        self.project = self.lib.create("Offline tools")["id"]

    def test_malformed_tool_arguments_must_never_turn_into_an_empty_call(self):
        with patch("local_mcp.invoke_tool",side_effect=AssertionError("invoked")):
            with self.assertRaises(ValueError):
                self.lib.lab_resources(self.project,"r15-mcp-call",dict(name="demo", version="1"*32, tool="read", arguments=[]))

    def test_dispatch_uses_current_project_tool_and_exact_argument_object(self):
        with patch("local_mcp.invoke_tool", return_value={"output":"ok"}) as invoke:
            result=self.lib.lab_resources(self.project,"r15-mcp-call",dict(
                name="demo",version="a"*32,tool="summary",arguments={"rows":0}))
            self.assertEqual(invoke.call_args.args[2:5],({"name":"demo","version":"a"*32},"summary",{"rows":0}))
            self.assertEqual(result["result"],{"output":"ok"})
        with patch("local_mcp.probe",return_value={"tools":["count"]}) as probe:
            self.assertEqual(self.lib.lab_resources(self.project,"r15-mcp-tools",{"name":"demo"}),{"tools":["count"]})
            self.assertTrue(probe.call_args.kwargs["include_schemas"])
        with self.assertRaises(ValueError):
            self.lib.lab_resources(self.project,"r15-unavailable",{})
