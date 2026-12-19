"""Public DOI queries use exact filters and retain each provider's evidence."""
import io
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from workbench import agent_tools as tools
from workbench.mcp_providers import search_diagnostics


DOI = "10.1038/nature14539"
TITLE = "Deep learning"


class ExactDoiSearch(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(search_diagnostics, "_COOLDOWNS", {}))
        self.ctx = tools.ToolContext(None, "chat", "job")
        self.calls = {}
        self.records = {
            "api.crossref.org": {"message": {"total-results": 1, "items": [{"DOI": DOI.upper(), "title": [TITLE]}]}},
            "api.openalex.org": {"meta": {"count": 1}, "results": [{"doi": "https://doi.org/"+DOI, "display_name": TITLE}]},
            "www.ebi.ac.uk": {"hitCount": 1, "resultList": {"result": [{"doi": DOI, "title": TITLE+"."}]}},
        }
        self.enterContext(patch.object(tools, "_http_get_json", side_effect=self.fetch))
        self.atom = self.enterContext(patch.object(tools, "_http_get_text"))
        self.owner = threading.get_ident()
        self.ctx.guard = lambda: self.assertEqual(self.owner, threading.get_ident())

    def fetch(self, url):
        target = urlsplit(url)
        self.calls[target.hostname] = parse_qs(target.query)
        data = self.records[target.hostname]
        if isinstance(data, Exception):
            raise data
        return data

    def search(self, query=DOI, sources=("crossref", "europepmc")):
        return tools._tool_literature_search(self.ctx, {"query": query, "sources": list(sources), "max_results": 1})

    def test_public_doi_retains_each_source_and_counts_one_work(self):
        result = self.search()
        self.assertEqual(self.calls["api.crossref.org"], {"filter": ["doi:"+DOI], "rows": ["1"]})
        self.assertEqual(self.calls["www.ebi.ac.uk"]["query"], ['DOI:"'+DOI+'"'])
        self.assertEqual(len(self.calls), 2)
        self.atom.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 2)
        self.assertEqual([p["source"] for p in result["papers"]], ["Crossref", "EuropePMC"])
        self.assertEqual([p["doi"] for p in result["papers"]], [DOI, DOI])
        self.assertFalse(result["privacyGeneralized"])
        self.assertEqual(result["coverage"]["status"], "complete")
        self.assertEqual(result["coverage"]["uniqueCount"], 1)
        self.assertEqual(result["coverage"]["sourcesMatched"], ["Crossref", "EuropePMC"])

    def test_doi_url_or_label_and_openalex(self):
        for query in ("https://doi.org/"+DOI.upper(), "doi: "+DOI):
            result = self.search(query, ("openalex",))
            self.assertEqual(self.calls["api.openalex.org"]["filter"], ["doi:"+DOI])
            self.assertNotIn("search", self.calls["api.openalex.org"])
            self.assertEqual(result["papers"][0]["doi"], DOI)
            self.assertEqual(result["coverage"]["sourcesMatched"], ["OpenAlex"])

    def test_wrong_doi_never_supplies_evidence(self):
        for invalid in (None, "10.1038/unrelated"):
            self.records["api.crossref.org"]["message"]["items"][0]["DOI"] = invalid
            result = self.search()
            self.assertEqual(result["coverage"]["status"], "partial")
            self.assertEqual(result["coverage"]["sourcesMatched"], ["EuropePMC"])
            self.assertEqual(result["coverage"]["attempts"][0]["state"], "malformed_response")
            self.assertEqual([p["source"] for p in result["papers"]], ["EuropePMC"])

    def test_empty_source_and_rate_limit_do_not_become_hits(self):
        self.records["api.crossref.org"] = HTTPError("private", 429, "private", {"Retry-After":"90"}, io.BytesIO())
        self.records["www.ebi.ac.uk"] = {"hitCount":0, "resultList":{"result":[]}}
        first = self.search()
        self.assertEqual(first["coverage"]["uniqueCount"], 0)
        self.assertEqual(first["coverage"]["sourcesMatched"], [])
        self.assertEqual([a["state"] for a in first["coverage"]["attempts"]], ["rate_limited", "empty"])
        self.calls.clear()
        again = self.search()
        self.assertEqual(set(self.calls), {"www.ebi.ac.uk"})
        self.assertTrue(again["coverage"]["attempts"][0]["skippedDuringBackoff"])

    def test_arxiv_free_text_candidates_require_a_matching_doi(self):
        self.atom.return_value = f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:a="http://arxiv.org/schemas/atom">
        <totalResults>1</totalResults><entry><id>https://arxiv.org/abs/2301.12345</id>
        <title>{TITLE}</title><a:doi>10.1000/unrelated</a:doi></entry></feed>"""
        result = self.search("doi: " + DOI, ("arxiv",))
        request = self.atom.call_args.args[0]
        self.assertEqual(parse_qs(urlsplit(request).query)["search_query"], ["all:"+DOI])
        self.assertEqual(result["papers"], [])
        self.assertEqual(result["coverage"]["status"], "partial")
        self.atom.return_value = self.atom.return_value.replace("10.1000/unrelated", DOI.upper())
        result = self.search(sources=("arxiv",))
        self.assertEqual(result["papers"][0]["doi"], DOI)
        self.assertEqual(result["coverage"]["sourcesMatched"], ["arXiv"])

    def test_arxiv_error_page_cannot_substitute_for_a_matching_record(self):
        self.atom.return_value = f"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:a="http://arxiv.org/schemas/atom">
        <totalResults>1</totalResults><entry><title>Error</title><a:doi>{DOI}</a:doi></entry></feed>"""
        result = self.search(sources=("arxiv",))
        self.assertFalse(result["ok"])
        self.assertEqual(result["coverage"]["attempts"][0]["state"], "malformed_response")
        self.assertEqual(result["count"], 0)

    def test_secret_and_local_only_query_stay_offline(self):
        for query in (DOI+"?token=not-for-export", r"E:\private\experiment.csv"):
            with self.assertRaises(ValueError):
                self.search(query)
        self.assertFalse(self.calls)
        self.atom.assert_not_called()

    def test_keyword_query_keeps_original_semantics(self):
        result = self.search(TITLE)
        self.assertEqual(self.calls["api.crossref.org"]["query.bibliographic"], [TITLE])
        self.assertEqual(self.calls["www.ebi.ac.uk"]["query"], [TITLE])
        self.assertNotIn("sourcesMatched", result["coverage"])
