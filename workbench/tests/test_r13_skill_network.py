"""Offline public web routing through the same menu and discovery used in research chats."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from workbench import agent_tools, interactive_controls, official_tools, skill_router, toolpack_router, turns


READ = "sciauto_browser_research"
WEB = "sciauto_web_search"
SEARCH = "paper_search"


def menu(text, *, mode="research", **options):
    body = {"messages": [{"role": "user", "content": text}]}
    opts = {"mode": mode, "effort": "default", "projectId": "fixture", **options}
    return turns.configure(body, opts)


def names(body):
    return [s["name"] for s in body.get("tools", [])]


class NetworkDiscovery(TestCase):
    def setUp(self):
        self.chat = uuid4().hex
        self.ctx = agent_tools.ToolContext(None, self.chat, "job", project_id="fixture")

    def find(self, query, limit=10):
        return [s["name"] for s in skill_router.find_tools(self.ctx, {"query":query,"limit":limit})["matches"]]

    def test_prompt_adds_web_tools_to_official_cache_stable_and_plain_menus(self):
        for query in ("联网", "请抓取多个学术网站资源", "上网查一下", "检索论文", "搜索文献",
                      "检索 PubMed", "看一下OpenReview", "查找 Semantic Scholar 上的文章",
                      "https://arxiv.org/abs/1706.03762", "Search the web for data", "web_search"):
            with self.subTest(query=query):
                chat = uuid4().hex
                first = menu([{"type":"text", "text":query}], chatId=chat)
                self.assertEqual(names(first).count(READ), 1)
                self.assertEqual(names(first).count(WEB), 1)
                self.assertIn("sci_" + READ, official_tools.Offered(first).original)
                self.assertIn(READ, names(menu(query, cacheStable=False)))
                self.assertEqual(menu("继续", chatId=chat)["tools"], first["tools"])
                self.assertNotIn(READ, names(menu("继续", chatId=chat, projectId="other")))

    def test_no_web_pack_for_unrelated_requests_or_unsupported_modes(self):
        for prompt in ("帮我改写本地论文", "score, database, challenge", "分析局域网连接"):
            self.assertNotIn(READ, names(menu(prompt)))
        for mode in ("plan", "quick", "solo"):
            self.assertTrue({READ, WEB}.isdisjoint(names(menu("联网读取网页", mode=mode, chatId=self.chat))))
        self.assertNotIn("browser", toolpack_router.get_session_pack_state(self.chat, project_id="fixture")["mountedPacks"])
        controls = [READ, WEB, skill_router.FIND_TOOLS_NAME, skill_router.CALL_TOOL_NAME]
        self.assertEqual(set(interactive_controls.preset_tool_modes("sandbox_auto", controls).values()), {"deny"})
        self.ctx.plan_mode = True
        self.assertNotIn(READ, self.find("网页"))
        self.assertNotIn(SEARCH, self.find("文献检索"))

    def test_discovery_resolves_live_names_and_aliases_without_sticky_mount_or_execution(self):
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("not requested")):
            for q in ("网页", "联网", "抓取", "https://arxiv.org/abs/1706.03762", "多个学术网站资源抓取"):
                with self.subTest(query=q):
                    self.assertIn(READ, self.find(q))
            for q in ("查文献", "论文检索", "多个学术网站资源抓取", "PubMed", "Semantic Scholar",
                      "从arXiv查论文", "academic_search", "search_papers", SEARCH):
                with self.subTest(query=q):
                    self.assertEqual(self.find(q, 1), [SEARCH])
            self.assertEqual(self.find("https://arxiv.org/abs/1706.03762", 1), [READ])
            self.assertEqual(self.find("www.arxiv.org", 1), [READ])
            for q in ("联网搜索", "上网", "网络搜索", "Search the web", "web search", WEB):
                with self.subTest(query=q):
                    self.assertEqual(self.find(q, 1), [WEB])
            self.assertEqual(self.find("verify_doi_bibtex", 1), ["citation_verify"])
            self.assertEqual(self.find("nothingconnectsmystery"), [])
            self.assertNotIn(READ, names(menu("继续", chatId=self.chat)))

    def test_named_tools_outrank_academic_keywords_inside_identifiers(self):
        from workbench.research_mcp_server import MCP_TOOLS, SUPPORTED_ACADEMIC_SOURCES
        for schema in MCP_TOOLS:
            with self.subTest(tool=schema["name"]):
                self.assertEqual(self.find(schema["name"], 1), [schema["name"]])
        for source in (*SUPPORTED_ACADEMIC_SOURCES, "论文", "文献", "学术", "文献搜索"):
            with self.subTest(source=source):
                self.assertEqual(self.find(source, 1), [SEARCH])

    def test_web_search_and_read_queries_select_distinct_tools_in_minimal_contexts(self):
        ctx = SimpleNamespace()
        for term, expected in (("browser", READ), ("web search", WEB)):
            self.assertEqual(skill_router.find_tools(ctx, {"query":term,"limit":1})["matches"][0]["name"], expected)
        toolpack_router.activate_session_packs(self.chat, ["browser"], ttl_turns=1)
        active = toolpack_router.advance_session_pack_window(self.chat, used_tools=[WEB])
        self.assertEqual(active["activePacks"], ["browser"])
        self.assertEqual(toolpack_router.advance_session_pack_window(self.chat)["evictedPacks"], ["browser"])

    def test_literature_skill_returns_actual_tool_names_without_calling_them(self):
        args = {"slug":"sciauto-literature-audit"}
        with patch("workbench.research_mcp_server.dispatch_research_mcp_tool", side_effect=AssertionError):
            activated = skill_router.activate_skill(self.ctx, args)
            hints = activated["toolHints"]
            for name in (SEARCH, "paper_citation_graph", "citation_verify"):
                self.assertIn(name, hints["tools"])
                self.assertEqual(self.find(name, 1), [name])
            self.assertEqual(hints["find"], skill_router.FIND_TOOLS_NAME)
            self.assertEqual(hints["call"], skill_router.CALL_TOOL_NAME)
            self.assertFalse(hints["grantsPermission"])
            self.assertIn("sciauto_find_tools", activated["content"])
            self.assertIn("sciauto_call_tool", activated["content"])
            self.assertNotIn("toolHints", skill_router.activate_skill(self.ctx, dict(args, outline=True)))
            self.assertNotIn("toolHints", skill_router.activate_skill(self.ctx, dict(args, sourceSha256="changed")))
            with patch("workbench.process_monitor.project_safe_mode", return_value=True):
                self.assertNotIn("toolHints", skill_router.activate_skill(self.ctx, args))
                self.assertFalse(self.find("抓取学术网站"))
            self.ctx.plan_mode = True
            with patch.object(skill_router, "_searchable_tools", side_effect=AssertionError):
                self.assertNotIn("toolHints", skill_router.activate_skill(self.ctx, args))

    def test_only_selected_section_and_available_tools_contribute_hints(self):
        with TemporaryDirectory() as root:
            self.ctx.project_path = Path(root)
            md = Path(root)/".agents/skills/sample/SKILL.md"
            md.parent.mkdir(parents=True)
            md.write_text("## A\nUse `academic_search` and `mcp__foreign__get` and `bogus_tool`."
                          "\n## B\nCall `citation_verify`.", encoding="utf8")
            result = skill_router.activate_skill(self.ctx, {"slug":"sample","section":"A"})
            self.assertEqual(result["toolHints"]["tools"], [SEARCH])
            no_plan_flag = SimpleNamespace(project_path=root)
            self.assertEqual(skill_router.activate_skill(no_plan_flag, {"slug":"sample", "section":"B"})
                             ["toolHints"]["tools"], ["citation_verify"])
            md.write_text("No specialists requested.", encoding="utf8")
            with patch.object(skill_router, "_searchable_tools", side_effect=AssertionError):
                no_refs = skill_router.activate_skill(self.ctx, {"slug":"sample"})
                self.assertNotIn("toolHints", no_refs)
