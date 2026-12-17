"""The same research tools must survive chat, Codex projection and permission checks."""
from pathlib import Path
import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import interactive_controls, models, official_tools, tool_capabilities, turns
from sciauto import public_http
from workbench.mcp_providers import schemas_and_sources as providers


def menu(prompt, mode="research"):
    body = {"messages": [{"role": "user", "content": prompt}]}
    turns.configure(body, {"effort": "default", "mode": mode})
    return official_tools.Offered(body)


class PublicNetworkContract(TestCase):
    def test_explicit_public_proxy_policy_covers_native_and_mcp(self):
        for value, active, mcp in [("0", False, False), ("1", True, True), (None, True, False)]:
            with self.subTest(value=value), patch.dict(os.environ), \
                    patch.object(public_http, "getproxies", return_value={"https":"http://example.test:80"}), \
                    patch.object(public_http, "proxy_bypass", return_value=False) as bypass, \
                    patch.object(providers, "build_opener") as opener:
                if value is None:
                    os.environ.pop("SCIAUTO_USE_SYSTEM_PROXY", None)
                else:
                    os.environ["SCIAUTO_USE_SYSTEM_PROXY"] = value
                self.assertEqual(bool(public_http.configured_proxy("example.org")), active)
                bypass.return_value = True
                self.assertIsNone(public_http.configured_proxy("example.org"))
                response = opener.return_value.open.return_value.__enter__.return_value
                response.read.return_value = b'{"results":[]}'
                self.assertEqual(providers._default_fetch("https://example.org/search"), {"results":[]})
                if mcp:
                    opener.assert_called_once_with()
                else:
                    self.assertEqual(opener.call_args.args[0].proxies, {})

    def test_public_search_requires_explicit_permission_and_visible_project(self):
        tool = "sciauto_web_search"
        with TemporaryDirectory() as root, patch("workbench.agent_tools._blind_locks_require_docker") as locked:
            locked.return_value = False
            tool_capabilities.check(tool, Path(root))
            locked.return_value = True
            with self.assertRaises(PermissionError):
                tool_capabilities.check(tool, Path(root))
        for preset, expected in [("ask", "ask"), ("auto_edit", "ask"), ("sandbox_auto", "deny")]:
            self.assertEqual(interactive_controls.preset_tool_modes(preset, [tool])[tool], expected)
        self.assertFalse(models.is_plan_mode_safe_tool(tool))

    def test_model_can_distinguish_academic_metadata_from_public_web(self):
        offered = menu("用网页查找公开学术文献")
        specs = {item["name"]:item for item in offered.specs}
        search = specs["sci_sciauto_literature_search"]
        self.assertIn("coverage", search["description"])
        self.assertIn("1..15", search["inputSchema"]["properties"]["max_results"]["description"])
        self.assertIn("paper_search", offered.guidance())
        self.assertIn("sci_sciauto_web_search", offered.guidance())
        self.assertNotIn("paper_search", menu("检索论文", "plan").guidance())
        self.assertNotIn("sci_sciauto_web_search", menu("查网页", "quick").guidance())

    def test_web_queries_dispatch_only_in_research(self):
        prompt = "查阅网页上的公开资料"
        key = "sci_sciauto_web_search"
        args = {"query": "public data"}
        request = {"tool": key, "arguments": args, "callId": "w1"}
        self.assertEqual(menu(prompt).resolve(request), ("sciauto_web_search", args, "w1"))
        for mode in ("plan", "quick", "solo"):
            self.assertNotIn(key, menu(prompt, mode).original)

    def test_explicit_scientific_sources_survive_projection(self):
        name = "sciauto_literature_search"
        offered = menu("仅检索 Crossref 和 arXiv")
        args = {"query": "machine learning", "sources": ["crossref", "arxiv"], "max_results": 1}
        request = {"tool": "sci_" + name, "arguments": args, "callId": "lookup"}
        self.assertEqual(offered.resolve(request), (name, args, "lookup"))
        for invalid in ([], ["unknown"], "arxiv"):
            with self.assertRaises(ValueError):
                offered.resolve(dict(request, arguments=dict(args, sources=invalid)))
