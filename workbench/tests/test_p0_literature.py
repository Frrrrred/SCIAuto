import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from workbench.deep_research_pipeline import run_deep_research_synthesis
from workbench.research_mcp_server import dispatch_research_mcp_tool
from workbench.mcp_providers.source_harvesters import _verify_pdf_bytes


class LiteratureAcceptance(unittest.TestCase):
    def search(self, sources, fetch, **kw):
        return dispatch_research_mcp_tool("paper_search", dict(query="sample", sources=sources, bypass_cache=True, **kw), fetch_fn=fetch)

    def test_t01_coverage(self):
        def fetch(url):
            if "crossref" in url:
                raise TimeoutError("timeout")
            return {"meta": {"count": 0}, "results": []}
        for sources, state in [(["openalex"], "complete"), (["crossref", "openalex"], "partial"), (["crossref"], "failed")]:
            with self.subTest(sources=sources):
                result = self.search(sources, fetch)
                self.assertEqual(result["coverage"]["status"], state)
                self.assertEqual(len(result["coverage"]["attempts"]), len(sources))
                self.assertEqual(result["items"], [])

    def test_t02_identity_coverage_and_ledger(self):
        def rows(source, query, limit, year, fetch):
            return [{"doi":"10.1000/example","title":"Example", "source":source}]
        with patch("workbench.research_mcp_server._search_single_source", side_effect=rows):
            result = self.search(["crossref", "acm", "unsupported"], lambda _: {}, max_results=1)
            self.assertEqual(result["coverage"]["status"], "partial")
            self.assertEqual(result["count"], 1)
            self.assertEqual({r["provider"] for r in result["items"][0]["origins"]}, {"crossref"})
            self.assertIn("unsupported", result["sourceErrors"])
        with tempfile.TemporaryDirectory() as td:
            outputs = [run_deep_research_synthesis(td, topic="same", sources=["openalex"], fetch_fn=lambda _: {"results":[]}) for _ in range(2)]
            self.assertNotEqual(outputs[0]["ledgerVersionPath"], outputs[1]["ledgerVersionPath"])
            for out in outputs:
                self.assertIn(out["coverage"]["searchId"], (Path(td)/out["ledgerVersionPath"]).read_text(encoding="utf8"))

    def test_t01_t02_real_provider_shapes_and_exported_coverage(self):
        shapes={"openalex":{"meta":{"count":1},"results":[{"id":"https://openalex.org/W1","title":"Paper","doi":"10.1000/example"}]},
                "crossref":{"message":{"total-results":1,"items":[{"title":["Paper"],"DOI":"10.1000/example"}]}}}
        def fetch(url):
            return shapes["openalex" if "openalex" in url else "crossref"]
        args=dict(query="same topic",sources=["openalex","crossref"])
        first=dispatch_research_mcp_tool("paper_search",args,fetch_fn=fetch)
        self.assertEqual(first["coverage"]["status"],"complete")
        self.assertEqual(len(first["items"]),1)
        self.assertEqual({o["provider"] for o in first["items"][0]["origins"]},{"crossref","openalex"})
        again=dispatch_research_mcp_tool("paper_search",args,fetch_fn=fetch)
        self.assertTrue(again["cached"])
        self.assertEqual(first["coverage"],again["coverage"])
        with tempfile.TemporaryDirectory() as td:
            for mode,expected in [("empty","complete"),("one_failed","partial"),("failed","failed"),("pages","partial")]:
                def reply(url):
                    if mode=="failed" or (mode=="one_failed" and "crossref" in url):
                        raise TimeoutError("timeout")
                    if "openalex" in url:
                        if mode=="pages":return dict(shapes["openalex"],meta={"count":50})
                        return {"meta":{"count":0},"results":[]}
                    return {"message":{"total-results":0,"items":[]}}
                result=run_deep_research_synthesis(td,topic="same topic",sources=args["sources"],fetch_fn=reply)
                self.assertEqual(result["coverage"]["status"],expected)
                report=(Path(td)/result["ledgerVersionPath"]).read_text("utf8")
                self.assertEqual(json.loads(report.split("```json")[-1].split("```")[0]),result["coverage"])

    def test_distinct_doi_survive_review_and_conflicting_pdf_sources(self):
        from workbench.deep_research_pipeline import deduplicate_four_tier
        from workbench.mcp_providers.source_harvesters import article_identity
        papers = [dict(title="Shared title", doi="10.1000/" + key) for key in ("a", "b")]
        self.assertEqual([p["doi"] for p in deduplicate_four_tier(papers)], [p["doi"] for p in papers])
        self.assertEqual(article_identity("Some title DOI: 10.1000/b\\nAbstract\\ntext",
                                          "10.1000/a", "", "10.1000/a")[0], "conflict")
        for visible, metadata in [("a", "b"), ("b", "a")]:
            state, reason = article_identity("Shared title\nDOI: 10.1000/" + visible, "10.1000/a",
                                             "Shared title", "10.1000/" + metadata)
            self.assertEqual(state, "conflict")
            self.assertIn("10.1000/a", reason)
            self.assertIn("10.1000/b", reason)

    def test_t02_weak_record_cannot_bridge_conflicting_dois(self):
        from itertools import permutations
        from workbench.deep_research_pipeline import deduplicate_four_tier
        rows=[dict(title="Shared title",arxivId="2026.12345",doi=doi,origins=[origin])
              for doi, origin in [("","preprint"),("10.1000/a","provider A"),("10.1000/b","provider B")]]
        for order in permutations(rows):
            result=deduplicate_four_tier(list(order))
            self.assertEqual({p["canonicalDoi"] for p in result},{"","10.1000/a","10.1000/b"})
            self.assertEqual({p["canonicalDoi"]:p["origins"] for p in result},
                             {p["doi"]:p["origins"] for p in rows})

    def test_t03_article_identity(self):
        from workbench.mcp_providers.source_harvesters import article_identity
        self.assertEqual(article_identity("Actual article\nDOI: 10.1000/real\nReferences\n10.1000/other", "10.1000/real", "")[0], "verified")
        self.assertEqual(article_identity("Actual article\nDOI: 10.1000/real\nReferences\n10.1000/other", "10.1000/other", "Actual article")[0], "conflict")
        self.assertEqual(article_identity("References\nDOI: 10.1000/other", "10.1000/other", "")[0], "pending")
        self.assertEqual(article_identity("", "10.1000/real", "Actual article")[0], "pending")

    def test_t03_first_page_reopened_by_pdf_parser(self):
        from workbench.tests.test_r20_s1_mcp_and_skills import _make_pdf_bytes
        data=_make_pdf_bytes("Actual article\nDOI: 10.1000/real\nReferences\nDOI: 10.1000/other")
        ok,reason=_verify_pdf_bytes(data,expected_doi="10.1000/real",expected_title="Actual article")
        self.assertTrue(ok,reason)
        ok,reason=_verify_pdf_bytes(data,expected_doi="10.1000/other",expected_title="Actual article")
        self.assertFalse(ok)
        self.assertIn("mismatch",reason)
        self.assertFalse(_verify_pdf_bytes(_make_pdf_bytes(" "),expected_doi="10.1000/real")[0])

    def test_t02_late_response_cannot_replace_newer_failure(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from urllib.error import HTTPError
        started,release=Event(),Event()
        calls=[]
        def fetch(url):
            calls.append(url)
            if len(calls)==1:
                started.set()
                assert release.wait(15)
                return {"meta":{"count":0},"results":[]}
            if len(calls)==2:
                raise HTTPError(url,429,"limit",{"Retry-After":"11"},None)
            return {"meta":{"count":3},"results":[]}
        with ThreadPoolExecutor(1) as workers:
            old=workers.submit(self.search,["openalex"],fetch)
            self.assertTrue(started.wait(10))
            try:
                new=self.search(["openalex"],fetch)
                self.assertEqual(new["coverage"]["attempts"][0]["retryAfter"],"11")
            finally:
                release.set()
            self.assertEqual(old.result()["coverage"]["status"],"complete")
        ordinary=dispatch_research_mcp_tool("paper_search",dict(query="sample",sources=["openalex"]),fetch_fn=fetch)
        self.assertFalse(ordinary["cached"])
        self.assertEqual(ordinary["coverage"]["status"],"partial")
        self.assertEqual(self.search(["openalex"],lambda _:{"bad":"response"})["coverage"]["status"],"failed")
        with patch.dict("os.environ",{"CORE_API_KEY":""}):
            core=self.search(["core"],lambda url:(_ for _ in ()).throw(HTTPError(url,401,"unauthorized",{},None)))
            self.assertIn("credentials",core["sourceErrors"]["core"])

    def test_t02_topics_keep_both_revisions_and_latest_started(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        started,release=Event(),Event()
        def slow(url):
            started.set()
            assert release.wait(15)
            return {"results":[]}
        with tempfile.TemporaryDirectory() as td,ThreadPoolExecutor(1) as jobs:
            old=jobs.submit(run_deep_research_synthesis,td,topic="same",sources=["openalex"],fetch_fn=slow)
            self.assertTrue(started.wait(10))
            try:
                new=run_deep_research_synthesis(td,topic="same",sources=["openalex"],fetch_fn=lambda _:{"results":[]})
            finally:
                release.set()
            prior=old.result()
            self.assertNotEqual(prior["coverage"]["searchId"],new["coverage"]["searchId"])
            self.assertIn(new["coverage"]["searchId"],(Path(td)/new["topicLedgerPath"]).read_text("utf8"))
            self.assertIn(prior["coverage"]["searchId"],(Path(td)/prior["ledgerVersionPath"]).read_text("utf8"))
