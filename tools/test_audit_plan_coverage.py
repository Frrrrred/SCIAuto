"""Exercise wiring evidence against broken calls as well as the actual manifest."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools import audit_plan_coverage as audit


class CallerProof(unittest.TestCase):
    def setUp(self):
        spec = audit.REPO_ROOT / "tools/r22_plan_manifest.json"
        self.items = {i["id"]: i for i in json.loads(spec.read_text("utf8"))["items"]}

    def test_reference_must_be_in_the_correct_scope_and_module(self):
        with TemporaryDirectory() as tmp, patch.object(audit, "REPO_ROOT", Path(tmp)):
            src = Path(tmp) / "example.py"
            src.write_text("from actual import record as emit\n"
                           "from other import record\n"
                           "def ok(): emit()\n"
                           "def missing():\n"
                           "    'record() unrelated()'\n"
                           "    # record(); _paths\n"
                           "    def unused(): emit()\n"
                           "    record(); emit_backup()\n"
                           "def shadow(emit): emit()\n"
                           "def rebind():\n"
                           "    emit = record\n"
                           "    emit()\n", encoding="utf8")
            for scope in ("missing", "unrelated", "shadow", "rebind", ""):
                with self.subTest(scope=scope):
                    self.assertFalse(audit._verify_caller("example.py:"+scope,"actual:record")[0])
            self.assertTrue(audit._verify_caller("example.py:ok","actual:record")[0])

    def test_all_real_callers_are_exact_and_have_a_counterexample(self):
        for item in self.items.values():
            if not item.get("caller"):
                continue
            with self.subTest(item=item["id"]):
                caller, symbol = item["caller"], item["symbol"]
                ok, detail = audit._verify_caller(caller, symbol)
                self.assertTrue(ok,detail)
                self.assertFalse(audit._verify_caller(caller, symbol+"_absent")[0])

    def test_missing_mcp_registration_invalidates_the_real_dispatch_edge(self):
        from workbench import research_mcp_server
        item = self.items["S4.04"]
        with patch.dict(research_mcp_server._TOOL_HANDLERS, {}, clear=True):
            self.assertFalse(audit._verify_caller(item["caller"],item["symbol"])[0])

    def test_indirect_route_requires_all_edges_and_the_exact_result_argument(self):
        for code, patch_fields in (
            ("S4.16", {"via":["workbench.research_turn:_tool_failed"]}),
            ("S4.11", {"via":["workbench.experience_evolver:RepoMicroSkillStore.render_prompt_block"]}),
            ("S4.05", {"resultFlow":self.items["S4.05"]["resultFlow"] | {"argument":"consecutive_failures"}}),
        ):
            item = self.items[code] | patch_fields
            with self.subTest(code=code):
                self.assertFalse(audit._verify_caller(item["caller"], item["symbol"],item)[0])

    def test_report_identifies_the_call_chain_and_rejects_an_empty_manifest(self):
        report = audit.run_audit()
        self.assertTrue(report["ok"], [r for r in report["rows"] if r["status"] != "wired"])
        by_id={r["id"]:r["wiring"] for r in report["rows"]}
        for code, name in (("S4.16","_record_observation"),("S4.04","translate_arxiv_tex_source"),
                           ("S4.05","dual_confidence_scores"),("S4.11","observe_turn_trajectory")):
            self.assertIn(name,by_id[code])
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"empty.json"
            path.write_text('{"items":[]}',encoding="utf8")
            self.assertFalse(audit.run_audit(path)["ok"])
