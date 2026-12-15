"""Synthetic research menus through the actual Codex dynamic tool boundary."""
from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from frontend import local_mcp_agent_bridge as bridge
from workbench import cc_official, official_tools, research_turn, tool_permissions, toolpack_router


def size(specs):
    return len(json.dumps(specs, ensure_ascii=False, separators=(",", ":")).encode())


class OfficialToolBudget(TestCase):
    def menu(self):
        schema = dict(type="object", properties={"column": dict(type="string", description="Exact title")},
                      required=["column"], additionalProperties=False)
        raw = [dict(name="fit_curve", description="拟合标定曲线，保留单位。", inputSchema=schema),
               dict(name="open_view", _meta={"ui":{"visibility":["app"]}})]
        connector = toolpack_router.ProjectConnector("lab", lambda: {"type":"stdio"})
        self.enterContext(patch.dict(bridge._DYNAMIC_LABELS))
        self.enterContext(patch.dict(tool_permissions.TOOLS))
        self.enterContext(patch("workbench.process_monitor.project_safe_mode", return_value=False))
        self.enterContext(patch("workbench.process_monitor.require_extensions"))
        self.enterContext(patch.object(toolpack_router, "load_mcp_bridge", return_value=bridge))
        self.enterContext(patch.object(bridge, "_session_scope", return_value=nullcontext(object())))
        self.listing = self.enterContext(patch.object(bridge, "_handshake_and_list_tools", return_value=({}, raw)))
        return research_turn.offered([dict(name="calibration.csv", text="x,y\n1,2")], connector,
                                     options={"mode":"research", "cacheStable":True})

    def test_one_registration_preserves_every_description_schema_and_call(self):
        menu = self.menu()
        original = deepcopy(menu)
        offered = official_tools.Offered({"tools": menu})
        client = Mock(cwd="synthetic")
        client.call.return_value = dict(model="synthetic", modelProvider="openai", instructionSources=[],
            thread=dict(id="fixture", ephemeral=True), approvalPolicy="never", sandbox={"type":"readOnly"})
        with patch.object(cc_official, "_codex_home", return_value=Path("synthetic")):
            cc_official._start(client, "synthetic", {}, 10, offered)
        client.call.assert_called_once()
        specs = client.call.call_args.args[1]["dynamicTools"]
        self.assertEqual(len(specs), len(original))
        previous = []
        for row, spec in zip(original, specs):
            self.assertEqual(spec["name"], "sci_" + row["name"])
            self.assertEqual(spec["inputSchema"], row["input_schema"])
            self.assertEqual(spec["description"], row["description"])
            self.assertIs(spec["deferLoading"], False)
            previous.append(dict(spec, description=row["name"]+" — "+row["description"]))
        self.assertLess(size(specs), size(previous))
        self.assertEqual(menu, original)
        self.assertNotIn("sci_mcp__lab__open_view", offered.original)
        for name, args in [("sciauto_read_file", {"path":"calibration.csv"}),
                           ("sciauto_activate_skill", {"slug":"synthetic-analysis"}),
                           ("mcp__lab__fit_curve", {"column":"intensity"})]:
            self.assertEqual(offered.resolve(dict(tool="sci_"+name, arguments=args, callId="c1")),
                             (name, args, "c1"))
        with self.assertRaises(ValueError):
            offered.resolve(dict(tool="sci_mcp__lab__fit_curve", arguments={}, callId="c2"))
        self.listing.assert_called_once()

    def test_hashed_alias_keeps_original_name_and_opaque_description(self):
        name = "mcp__long_project__" + "a"*80
        desc = "  keep all whitespace,\nunits and instructions  "
        tool = dict(name=name, input_schema={"type":"object"})
        named = name + " — " + desc
        for detail, expected in [(desc, named), ("", name), (name, name), (named, named)]:
            offered = official_tools.Offered({"tools":[dict(tool, description=detail)]})
            spec, = offered.specs
            self.assertTrue(spec["name"].startswith("sci_ref_"))
            self.assertEqual(spec["description"], expected)
            self.assertEqual(offered.resolve(dict(tool=spec["name"], arguments={}, callId="t1")), (name, {}, "t1"))

    def test_required_filters_and_collision_guards_remain_in_force(self):
        menu = self.menu()
        selected = "sciauto_activate_skill"
        body = dict(tools=menu, tool_choice=dict(type="tool", name=selected))
        offered = official_tools.Offered(body)
        self.assertTrue(offered.required)
        self.assertEqual([spec["name"] for spec in offered.specs], ["sci_"+selected])
        with self.assertRaises(ValueError):
            offered.resolve(dict(tool="sci_sciauto_read_file", arguments={"path":"test"}, callId="t2"))
        self.assertFalse(official_tools.Offered(dict(body, tool_choice={"type":"none"})).specs)
        with self.assertRaises(ValueError):
            official_tools.Offered(dict(tools=[menu[0], menu[0]]))
        with self.assertRaises(ValueError):
            official_tools.Offered(dict(tools=[], tool_choice={"type":"any"}))
