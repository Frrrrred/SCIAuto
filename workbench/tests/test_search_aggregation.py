"""Offline contracts for the search tools and their bounded consumers."""
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import MagicMock, patch

from workbench.research_mcp_server import dispatch_research_mcp_tool


def provider_replies(size):
    def fetch(url, **_):
        if "arxiv.org" in url:
            entries = "".join(f"<entry><title>Preprint {i}</title><id>2401.{i:04}</id></entry>"
                              for i in range(size))
            return (f'<feed xmlns="http://www.w3.org/2005/Atom"><totalResults>{size}</totalResults>'
                    f"{entries}</feed>")
        if "openalex.org" in url:
            return {"meta": {"count": size}, "results": [{"title": f"Article {i}", "doi": f"10.1000/a{i}"}
                                                         for i in range(size)]}
        if "semanticscholar.org" in url:
            return {"total": size, "data": [{"title": f"Study {i}", "paperId": str(i)} for i in range(size)]}
        if "europepmc" in url:
            return {"hitCount": size, "resultList": {"result": [
                {"title": f"Clinical {i}", "doi": f"10.1000/c{i}"} for i in range(size)]}}
        raise AssertionError(url)
    return fetch


class SearchAggregation(unittest.TestCase):
    def test_review_ledger_includes_the_fourth_source(self):
        from workbench.deep_research_pipeline import run_deep_research_synthesis

        with tempfile.TemporaryDirectory() as ws:
            review = run_deep_research_synthesis(ws, topic="sample", max_results=6, fetch_fn=provider_replies(6))
            self.assertEqual((review["rawCount"], review["deduplicatedCount"]), (24, 24))
            self.assertEqual({o["source"] for p in review["sources"] for o in p["origins"]},
                             {"openalex", "arxiv", "semantic_scholar", "europepmc"})
            ledger = (Path(ws) / review["ledgerVersionPath"]).read_text("utf8")
            self.assertIn("Clinical 5", ledger)

    def test_default_window_and_aliases_return_all_four_sources(self):
        for name in ("paper_search", "academic_search", "search_papers"):
            with self.subTest(name=name):
                result = dispatch_research_mcp_tool(name, {"query": "sample"}, fetch_fn=provider_replies(6))
                self.assertEqual(result["count"], len(result["items"]))
                self.assertEqual(Counter(row["source"] for row in result["items"]),
                                 {"openalex": 6, "arxiv": 6, "semantic_scholar": 6, "europepmc": 6})
                self.assertEqual(result["coverage"]["status"], "complete")
                self.assertFalse(result["coverage"]["truncated"])

    def test_aggregate_budget_rotates_sources_after_dedup_and_keeps_late_origins(self):
        replies = provider_replies(25)
        def fetch(url, **kw):
            payload = replies(url, **kw)
            if "europepmc" in url:
                payload["resultList"]["result"][-1]["doi"] = "https://doi.org/10.1000/A0"
            return payload
        result = dispatch_research_mcp_tool("paper_search", {"query": "sample", "max_results": 25}, fetch_fn=fetch)
        items, coverage = result["items"], result["coverage"]
        self.assertEqual([p["source"] for p in items[:4]], result["sourcesQueried"])
        self.assertEqual(sorted(Counter(p["source"] for p in items).values()), [18, 19, 19, 19])
        self.assertEqual(result["count"], len(items))
        self.assertEqual([o["source"] for o in items[0]["origins"]], ["openalex", "europepmc"])
        self.assertEqual((coverage["uniqueCount"], coverage["omittedCount"]), (99, 24))
        self.assertEqual((coverage["status"], coverage["truncated"]), ("partial", True))

    def test_unconfirmed_totals_do_not_hide_results_or_prove_exhaustion(self):
        for amount in (None, "n/a", 0, {"value": 1, "relation": "gte"}):
            with self.subTest(amount=amount):
                def fetch(url):
                    return {"results": [{"title": "Kept"}], "meta": {"count": amount}}
                args = {"query": "sample", "sources": ["openalex"]}
                result = dispatch_research_mcp_tool("paper_search", args, fetch_fn=fetch)
                self.assertTrue(result["ok"])
                self.assertEqual(result["items"][0]["title"], "Kept")
                self.assertEqual(result["coverage"]["status"], "unknown")
                self.assertFalse(dispatch_research_mcp_tool("paper_search", args, fetch_fn=fetch)["cached"])

    def test_all_sources_share_the_budget_even_when_the_adapter_has_no_source_label(self):
        from workbench import research_mcp_server as server

        def synthetic(source, query, limit, year, fetch):
            return [{"title": f"{source} {i}", "doi": f"10.1000/{source}{i}"} for i in range(limit)]
        message = {"method": "tools/call", "params": {"name": "paper_search",
                   "arguments": {"query": "all records", "sources": "all", "max_results": 25}}}
        with patch.object(server, "_search_single_source", side_effect=synthetic):
            packet = server.handle_jsonrpc_message(message, fetch_fn=self.fail)
        result = packet["result"]["structuredContent"]
        counts = Counter(row["origins"][0]["source"] for row in result["items"])
        self.assertEqual(set(counts), set(server.SUPPORTED_ACADEMIC_SOURCES))
        self.assertLessEqual(max(counts.values()) - min(counts.values()), 1)
        self.assertEqual(result["count"], 75)
        self.assertEqual(result["coverage"]["omittedCount"], len(counts) * 25 - 75)

    def test_idea_challenger_does_not_preview_only_the_first_source(self):
        from workbench import agent_tools, research_contracts

        sources = ["Crossref", "OpenAlex", "EuropePMC", "arXiv"]
        papers = [dict(source=s, title=f"{s} {n}") for s in sources for n in range(5)]
        ctx = agent_tools.ToolContext(".", "chat", "idea")
        target = MagicMock()
        target.is_file.return_value = False
        with patch.object(agent_tools, "_tool_literature_search", return_value={"papers": papers}), \
             patch.object(agent_tools, "resolve_workspace_path", return_value=(target, "report.md")), \
             patch.object(agent_tools, "_record_file_change"):
            result = research_contracts._tool_idea_challenger(ctx, dict(title="Test", claim="A", domain_query="sample"))
        self.assertEqual([p["source"] for p in result["neighbours"]], [*sources, sources[0]])
