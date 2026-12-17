"""Offline checks at the Agent, MCP and manuscript-patrol boundaries."""
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from workbench import academic_deliverables, agent_tools, automations, citation_audit, research_mcp_server


DOI = "10.0000/synthetic"
BIB = ("@article{demo,doi={10.0000/synthetic},title={Synthetic},author={A Jones},"
       "year={2026},journal={Example},volume={2},pages={1-2}}")
PRIMARY = {"message": {
    "DOI": DOI, "title": ["Synthetic"], "author": [{"given": "A", "family": "Jones"}],
    "issued": {"date-parts": [[2026]]}, "container-title": ["Example"], "volume": "2",
    "page": "1-2", "type": "journal-article",
}}
SECONDARY = {"doi": "https://doi.org/" + DOI, "title": "Synthetic", "publication_year": 2026}


def audit(secondary):
    def fetch(url):
        return PRIMARY if "crossref.org" in url else secondary

    with patch.object(agent_tools, "_http_get_json", side_effect=fetch):
        return academic_deliverables._tool_verify_references(SimpleNamespace(guard=lambda: None), {"bibtex": BIB})


class CitationEvidence(unittest.TestCase):
    def test_identity_conflicts_block_delivery_even_if_primary_matches(self):
        for field, change in (("doi", {"doi": "10.0000/other"}), ("title", {"title": "Other"}),
                              ("year", {"publication_year": 2020}),
                              ("doi", {"doi": "10.0000/other", "title": "Other"}),
                              ("doi", {"doi": "10.0000/other", "title": ""})):
            with self.subTest(change=change):
                report = audit({**SECONDARY, **change})
                row = report["results"][0]
                self.assertFalse(citation_audit.complete(report))
                self.assertEqual(report["flaggedKeys"], ["demo"])
                self.assertEqual(row["status"], "metadata_mismatch")
                self.assertFalse(row["multiSourceCorroborated"])
                self.assertIn(field, row["receipts"][1]["conflicts"])
                self.assertEqual(row["receipts"][1]["provider"], "openalex")

    def test_only_consistent_identities_count_and_old_results_need_rechecking(self):
        report = audit(SECONDARY)
        self.assertTrue(citation_audit.complete(report))
        self.assertTrue(report["results"][0]["multiSourceCorroborated"])
        self.assertFalse(citation_audit.complete({**report, "fieldAuditVersion": 2}))
        for secondary in ({"title": "Synthetic"}, {}, {"doi": DOI}):
            single = audit(secondary)
            self.assertTrue(citation_audit.complete(single))
            self.assertFalse(single["results"][0]["multiSourceCorroborated"])

    def test_invalid_dates_cannot_match_by_string_equality(self):
        self.assertNotEqual(citation_audit.compare("year", "unknown", ["unknown"], "article"), "match")

    def test_mcp_does_not_export_bibtex_for_disputed_identity(self):
        def fetch(url, **_):
            return PRIMARY if "crossref.org" in url else {**SECONDARY, "doi": "10.0000/other"}
        result = research_mcp_server.dispatch_research_mcp_tool("citation_verify", {"doi": DOI}, fetch_fn=fetch)
        self.assertFalse(result["metadataVerified"])
        self.assertEqual(result["bibtex"], "")

    def test_agent_reads_atom_and_keeps_json_providers_separate(self):
        xml = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
               '<id>https://arxiv.org/abs/2601.00001v2</id><title>Synthetic</title>'
               '<published>2026-01-01</published><author><name>A Jones</name></author></entry></feed>')
        bib = ("@misc{preprint,doi={10.48550/arXiv.2601.00001},title={Synthetic},"
               "author={A Jones},year={2026},journal={arXiv},eid={2601.00001}}")
        with patch.object(agent_tools, "_http_get_json", return_value={}) as get_json, \
                patch.object(agent_tools, "_http_get_text", return_value=xml) as get_text:
            report = academic_deliverables._tool_verify_references(SimpleNamespace(guard=lambda: None), {"bibtex": bib})
        self.assertTrue(citation_audit.complete(report), report)
        get_text.assert_called_once_with("https://export.arxiv.org/api/query?id_list=2601.00001")
        self.assertEqual(get_json.call_count, 2)
        self.assertEqual(report["results"][0]["authoritySource"], "arxiv")

    def test_mcp_checks_requested_eprint_even_without_explicit_doi(self):
        xml = ('<atom:feed xmlns:atom="http://www.w3.org/2005/Atom"><atom:entry>'
               '<atom:id>https://arxiv.org/abs/math/0000001v2</atom:id>'
               '<atom:title>Synthetic</atom:title></atom:entry></atom:feed>')
        for identifier, expected in (("math/0000001", True), ("math/0000002", False), ("math/0000001v2", True)):
            with self.subTest(identifier=identifier):
                result = research_mcp_server.dispatch_research_mcp_tool(
                    "citation_verify", {"entry": {"eprint": identifier, "title": "Synthetic"}},
                    fetch_fn=lambda url: {"xml": xml} if "export.arxiv.org" in url else {},
                )
                self.assertIs(result["metadataVerified"], expected)
                self.assertIs(bool(result["bibtex"]), expected)

    def test_arxiv_identifier_cannot_fall_back_to_an_unrelated_same_title_match(self):
        def same_title(url):
            if "crossref.org" in url:
                return {"message": {"items": [PRIMARY["message"]]}}
            if "openalex.org" in url:
                return {"results": [SECONDARY]} if "search=" in url else SECONDARY
            return {}

        for fields in ({"arxiv_id": "math/0000001v2"}, {"arxivId": "malformed"},
                       {"arxivid": "broken", "doi": DOI}, {"eprint": "arXiv:bad-id"},
                       {"archivePrefix": "arXiv", "eprint": "bad-id"},
                       {"eprinttype": "arxiv", "eprint": "bad-id"}):
            with self.subTest(fields=fields):
                result = research_mcp_server.dispatch_research_mcp_tool(
                    "citation_verify", {"entry": {"title": "Synthetic", **fields}}, fetch_fn=same_title)
                self.assertFalse(result["metadataVerified"])
                self.assertEqual(result["bibtex"], "")
                requests = result["metadataAudit"]["receipts"]
                self.assertFalse(any("search=" in r.get("url", "") for r in requests))
                if fields.get("arxiv_id"):
                    self.assertIn("id_list=math%2F0000001", requests[0]["url"])
        for fields in ({"eprint": "SSRN-123"}, {"archiveprefix": "other", "eprint": "1234.56789"}):
            with self.subTest(fields=fields):
                result = research_mcp_server.dispatch_research_mcp_tool(
                    "citation_verify", {"entry": {"title": "Synthetic", **fields}}, fetch_fn=same_title)
                self.assertTrue(result["metadataVerified"])
                self.assertFalse(any(r["provider"] == "arxiv" for r in result["metadataAudit"]["receipts"]))

    def test_patrol_requires_real_metadata_in_both_records(self):
        local = {"doi": DOI, "title": "示例研究题名", "year": 2026}
        remote = dict(local, found=True)
        for a, b, expected in (
            (local, remote, "external_verified"),
            ({"doi": DOI}, remote, "local_bib_only"),
            (local, dict(remote, year=None), "local_bib_only"),
            (local, dict(remote, year="invalid"), "local_bib_only"),
            (local, dict(remote, title="另一篇不相干的文献"), "metadata_conflict"),
            (local, dict(remote, doi="10.0000/other"), "metadata_conflict"),
            (local, dict(remote, year=2025), "metadata_conflict"),
        ):
            with self.subTest(a=a, b=b):
                self.assertEqual(automations._classify_single_citation("example", a, b)[0], expected)

    def test_patrol_checks_returned_doi_instead_of_echoing_requested_doi(self):
        fake = {"doi": "10.0000/other", "display_name": "Synthetic", "publication_year": 2026}
        local = {"doi": DOI, "title": "Synthetic", "year": 2026}
        cache = {"doi:" + DOI: {**local, "found": True}}
        with patch.object(automations.urllib.request, "build_opener") as build:
            build.return_value.open.return_value = io.BytesIO(json.dumps(fake).encode())
            remote = automations._default_citation_metadata_resolver(local, cache_dict=cache)
        self.assertEqual(automations._classify_single_citation("demo", local, remote)[0], "metadata_conflict")

    def test_one_registry_404_is_unconfirmed_and_not_cached_as_a_conflict(self):
        local = {"doi": DOI, "title": "Synthetic", "year": 2026}
        cache = {}
        with patch.object(automations.urllib.request, "build_opener") as build:
            build.return_value.open.side_effect = HTTPError("https://example.invalid", 404, "not found", {}, None)
            remote = automations._default_citation_metadata_resolver(local, cache_dict=cache)
        self.assertEqual(automations._classify_single_citation("demo", local, remote)[0], "local_bib_only")
        self.assertEqual(cache, {})

    def test_patrol_reports_scope_when_it_scans_only_part_of_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i in range(13):
                (root / f"{i:02}.tex").write_text("example", encoding="utf8")
            # A second batch is now scanned. A real unreadable input must still prevent success.
            (root / "12.tex").write_bytes(b"\xff")
            with patch.object(automations, "_resolve_project_workspace", return_value=("demo", root)):
                status, summary, metrics, name = automations._execute_template(
                    None, {"template": "manuscript_citation_check", "params": {"onlineVerify": False}}, "test")
            self.assertEqual(status, "attention")
            self.assertEqual(metrics["manuscriptCount"], 12)
            self.assertEqual(metrics["citationAuditVersion"], citation_audit.AUDIT_VERSION)
            self.assertEqual(metrics["candidateManuscriptCount"], 13)
            self.assertEqual(metrics["coverage"]["batchCount"], 2)
            self.assertFalse(metrics["coverage"]["complete"])
            self.assertEqual(metrics["coverage"]["unchecked"][0]["path"], "12.tex")
            self.assertIn("12/13", summary)
            self.assertIn("12/13", (root / name).read_text(encoding="utf8"))

    def test_patrol_warns_if_requested_checks_are_unconfirmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "demo.tex").write_text(r"\parencite*[see][p. 2]{demo}", encoding="utf8")
            (root / "demo.bib").write_text(BIB, encoding="utf8")
            with patch.object(automations, "_resolve_project_workspace", return_value=("demo", root)):
                status, _, metrics, _ = automations._execute_template(
                    None, {"template": "manuscript_citation_check", "params": {"onlineVerify": True}},
                    "test", citation_metadata_resolver=lambda entry: None)
            self.assertEqual(metrics["citationTiers"]["local_bib_only"], ["demo"])
            self.assertEqual(status, "attention")
        rule = next(r for r in automations.AUTOMATION_TEMPLATES if r["id"] == "manuscript_citation_check")
        self.assertIn("12", rule["paramSchema"]["manuscriptPath"])
        self.assertNotIn("编译", rule["title"])
