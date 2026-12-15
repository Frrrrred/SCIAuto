"""Compare only synthetic catalogs and the offline suite's local definitions."""
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from tools import check_research_offline as suite


class CatalogIdentity(unittest.TestCase):
    def report(self, text):
        definitions = [dict(name="fixture", description=text, input_schema={"type":"object"})]
        with patch("workbench.toolpack_router.offered_tools", return_value=definitions), \
                patch("workbench.research_mcp_server.handle_jsonrpc_message", return_value={"result":{"tools":definitions}}):
            catalogs = suite._catalogs()
        return dict(restart={}, toolCatalogs=catalogs), definitions

    def test_same_size_tool_change_prompts_review_without_adding_numeric_deltas(self):
        left, definitions = self.report("原")
        right, _ = self.report("改")
        raw = json.dumps(definitions, ensure_ascii=False, separators=(",",":")).encode()
        self.assertEqual(left["toolCatalogs"]["core"]["schemaSha256"], hashlib.sha256(raw).hexdigest())
        self.assertNotIn("fixture", json.dumps(left))
        before = deepcopy(left)
        result = suite.compare_reports(left, right)
        self.assertEqual(left, before)
        self.assertTrue(all(n == 0 for n in result["delta"].values()))
        self.assertEqual(result["recheck"], sorted("toolCatalogs."+name+".schemaSha256"
                         for name in ("core","table","plot","all","mcp")))
        self.assertEqual(suite.compare_reports(left, left)["recheck"], [])

    def test_legacy_reports_remain_comparable_but_digest_loss_is_explicit(self):
        report, _ = self.report("old")
        old = deepcopy(report)
        for item in old["toolCatalogs"].values():
            item.pop("schemaSha256")
        result = suite.compare_reports(old, report)
        self.assertEqual(result, suite.compare_reports(old, old))
        with self.assertRaises(ValueError):
            suite.compare_reports(report, old)
        for bad in (None, "", "private", "a"*63, "A"*64, 123):
            broken = deepcopy(report)
            broken["toolCatalogs"]["core"]["schemaSha256"] = bad
            with self.subTest(value=bad), self.assertRaises(ValueError):
                suite.compare_reports(broken, broken)
        broken = deepcopy(report)
        del broken["toolCatalogs"]["core"]["schemaSha256"]
        with self.assertRaises(ValueError):
            suite.compare_reports(broken, report)
