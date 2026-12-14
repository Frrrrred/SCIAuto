"""Offline contracts shared by the in-process and standalone research MCP."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tarfile
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

from workbench import research_mcp_server as mcp


class ResearchMcpDispatch(TestCase):
    def test_advertised_tools_and_aliases_match_standalone_stdio(self):
        tools = mcp.handle_jsonrpc_message({"method": "tools/list"})["result"]["tools"]
        names = [tool["name"] for tool in tools]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(set(mcp._TOOL_ALIASES.values()) <= set(names))
        self.assertTrue(set(mcp._TOOL_ALIASES).isdisjoint(names))
        # Empty tool-specific input must either use defaults or reach the tool's own validation.
        with tempfile.TemporaryDirectory() as root:
            messages = [
                {"jsonrpc": "2.0", "id": i, "method": "tools/call",
                 "params": {"name": f" {name} ", "arguments": {"project_path": root}}}
                for i, name in enumerate([*names, *mcp._TOOL_ALIASES])
            ]
            proc = subprocess.run(
                [sys.executable, "-B", mcp.__file__], cwd=root, timeout=20, check=True,
                input="".join(json.dumps(message) + "\n" for message in messages),
                capture_output=True, text=True, encoding="utf-8",
            )
            responses = [json.loads(line) for line in proc.stdout.splitlines()]
            self.assertEqual(len(responses), len(messages))
            results = {}
            for msg, reply in zip(messages, responses):
                name = msg["params"]["name"].strip()
                with self.subTest(tool=name):
                    expected = mcp.handle_jsonrpc_message(msg, fetch_fn=self.fail)
                    self.assertEqual(reply, expected)
                    results[name] = reply["result"]
                    self.assertNotIn("Unknown MCP tool", results[name]["content"][0]["text"])
            for alias, canonical in mcp._TOOL_ALIASES.items():
                self.assertEqual(results[alias], results[canonical])

    def test_validation_exceptions_and_tool_errors_keep_distinct_envelopes(self):
        def call(name, arguments):
            return mcp.handle_jsonrpc_message(
                {"method": "tools/call", "params": {"name": name, "arguments": arguments}},
                fetch_fn=self.fail,
            )["result"]

        for name, error in (("  unknown  ", "Unknown MCP tool: '  unknown  '"),
                            ("_text", "Unknown MCP tool: '_text'"),
                            ("academic_search", "query is required"),
                            ("verify_doi_bibtex", "entry object or doi is required")):
            response = call(name, [])
            self.assertTrue(response["isError"])
            self.assertNotIn("structuredContent", response)
            self.assertEqual(json.loads(response["content"][0]["text"]), {"ok": False, "error": error})
        result = call("paper_extract_sections", {"pdf_path": "../paper.pdf"})
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"], json.loads(result["content"][0]["text"]))
        self.assertEqual(result["structuredContent"]["error"], "pdf_path must be a safe relative path inside pdf_root")

    def test_legacy_citation_inputs_and_bibtex_require_matching_metadata(self):
        reply = {"title": ["Paper"], "DOI": "10.1000/example", "author": [{"given": "Abel", "family": "Baker"}],
                 "published": {"date-parts": [[2025]]}, "container-title": ["Journal"], "volume": "4"}

        def verify(**args):
            return mcp.dispatch_research_mcp_tool("verify_doi_bibtex", {"doi": reply["DOI"], **args},
                                                  fetch_fn=lambda url: {"message": reply})

        valid = verify(expected_title="Paper", title="Different")
        self.assertTrue(valid["verified"] and valid["metadataVerified"])
        self.assertEqual(valid["bibtex"], "@article{baker2025,\n  title = {Paper},\n  author = {Abel Baker},\n"
                                          "  journal = {Journal},\n  year = {2025},\n  volume = {4},\n"
                                          "  doi = {10.1000/example},\n}")
        mismatch = verify(title="Different")
        self.assertFalse(mismatch["verified"] or mismatch["metadataVerified"])
        self.assertEqual((mismatch["bibtex"], mismatch["error"]), ("", "Needs fix"))
        legacy = mismatch["metadataAudit"].copy()
        legacy.pop("verificationStatus")
        with patch.object(mcp.citation_audit, "verify", return_value=legacy):
            self.assertEqual(verify(title="Different")["error"], "metadata_mismatch")
        title_only = mcp.dispatch_research_mcp_tool(
            "citation_verify", {"title": "Paper"},
            fetch_fn=lambda url: {"message": {"items": [{"title": ["Paper"]}]}},
        )
        self.assertTrue(title_only["metadataVerified"])
        self.assertNotIn("doi =", title_only["bibtex"])

    def test_no_verified_bibtex_for_conflicting_or_unconfirmed_values(self):
        doi = "10.1000/example"
        remote = {"title": ["Paper"], "DOI": doi, "published": {"date-parts": [[2025]]},
                  "author": [{"given": "Abel", "family": "Baker"}]}
        for entry, reply in (({"doi": doi, "year": "1999"}, remote),
                             ({"doi": doi, "author": "Different Name"}, remote),
                             ({"doi": doi}, {"title": ["Other"]}),
                             ({"doi": doi, "journal": "Missing"}, remote)):
            with self.subTest(entry=entry):
                result = mcp.dispatch_research_mcp_tool("citation_verify", {"entry": entry},
                                                        fetch_fn=lambda url: {"message": reply})
                self.assertFalse(result["verified"] or result["metadataVerified"])
                self.assertEqual(result["bibtex"], "")

    def test_arxiv_fetch_preserves_requested_version_in_source_and_destination(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as archive:
            item = tarfile.TarInfo("main.tex")
            item.size = 4
            archive.addfile(item, io.BytesIO(b"body"))
        urls = []
        def fetch(url, raw=False):
            urls.append(url)
            return data.getvalue()
        with tempfile.TemporaryDirectory() as root:
            for version in ("2401.10000v2", "hep-th/9901001v1"):
                result = mcp.dispatch_research_mcp_tool(
                    "paper_fetch_arxiv_tex", {"arxiv_id": "arXiv:" + version, "project_path": root},
                    fetch_fn=fetch,
                )
                self.assertEqual(result["texPreview"], "body")
                self.assertEqual(urls[-1], "https://arxiv.org/e-print/" + version)
                self.assertEqual(result["arxivId"], version)
                self.assertEqual(Path(result["extractedDir"]).name, version.replace("/", "_"))

    def test_pdf_fallback_keeps_order_and_digest_after_provider_failure(self):
        from workbench.tests.test_r20_s1_mcp_and_skills import _make_pdf_bytes
        data = _make_pdf_bytes("Paper\nDOI: 10.1000/example")
        downloads = []

        def fetch(url, raw=False):
            if raw:
                downloads.append(url)
                return data if url == "second" else b"HTML"
            if "openalex" in url:
                return {"open_access": {"oa_url": "second"}}
            raise OSError("provider unavailable")

        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, UNPAYWALL_EMAIL=""):
            result = mcp.dispatch_research_mcp_tool(
                "paper_download_verified_pdf", {"project_path": root, "pdf_url": "first", "doi": "10.1000/example"},
                fetch_fn=fetch,
            )
            self.assertEqual(downloads, ["first", "second"])
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["tier"], "openalex_oa")
            self.assertEqual(result["sha256"], hashlib.sha256(data).hexdigest())
            self.assertEqual(Path(result["savedPath"]).read_bytes(), data)

    def test_provider_error_is_closed_before_reporting_backoff(self):
        body = io.BytesIO(b"provider failure")
        self.addCleanup(body.close)

        error = HTTPError("https://example.invalid", 429, "busy", {"Retry-After": "19"}, body)
        self.addCleanup(error.close)

        def fetch(url):
            raise error

        result = mcp.dispatch_research_mcp_tool(
            "paper_search", {"query": "offline", "sources": ["openalex"], "bypass_cache": True}, fetch_fn=fetch,
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["coverage"]["attempts"][0]["retryAfter"], "19")
        self.assertTrue(body.closed)

    def test_dataset_identity_cannot_be_silently_substituted(self):
        def verify(requested, returned, **details):
            return mcp.dispatch_research_mcp_tool("dataset_verify", {"dataset_id": requested},
                                                  fetch_fn=lambda url: dict(id=returned, **details))

        for requested, returned in (("lab/source", "other/source"), ("source", "lab/other")):
            with self.subTest(requested=requested, returned=returned):
                reply = verify(requested, returned)
                self.assertFalse(reply["ok"])
                self.assertEqual(reply["datasetId"], requested)
                self.assertIn(returned, reply["error"])
        self.assertIsNone(verify("lab/source", "lab/source")["downloads"])
        self.assertEqual(verify("source", "lab/source", downloads=0)["downloads"], 0)

    def test_dataset_needs_an_authoritative_identifier_and_a_successful_response(self):
        def verify(payload):
            return mcp.dispatch_research_mcp_tool("dataset_verify", {"dataset_id": "example"},
                                                  fetch_fn=lambda url: payload)

        for invalid in ({}, {"error": "not available", "id": "example"}, {"id": "   "}, {"id": 42}):
            with self.subTest(provider=invalid):
                res = verify(invalid)
                self.assertFalse(res["ok"])
                self.assertEqual(res["datasetId"], "example")
                self.assertTrue(res["error"])
        result = verify({"id": "owner/example", "siblings": [{"rfilename": str(n)} for n in range(27)]})
        self.assertEqual(result["datasetId"], "owner/example")
        self.assertEqual(result["fileSample"], [str(i) for i in range(20)])

    def test_section_worker_failure_cannot_report_success(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        pdf = root / "example.pdf"
        pdf.write_bytes(b"%PDF-1.7")
        args = {"pdf_root": str(root), "pdf_path": pdf.name}
        for code, stdout in ((1, b'{"ok":true}'), (0, b'{"ok":"yes"}'), (0, b"[]"), (0, b"not JSON")):
            with self.subTest(code=code, stdout=stdout), patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], code, stdout, b"worker failed")
            ):
                result = mcp.dispatch_research_mcp_tool("paper_extract_sections", args)
                self.assertEqual(result, {"ok": False, "error": "worker failed"})
        for expected in ({"ok": False, "error": "no sections"}, {"ok": True, "sections": []}):
            code = 0 if expected["ok"] else 1
            worker = subprocess.CompletedProcess([], code, json.dumps(expected).encode(), b"")
            with patch.object(subprocess, "run", return_value=worker), \
                    patch("workbench._pdf_section_worker.MAX_PDF_BYTES", pdf.stat().st_size):
                self.assertEqual(mcp.dispatch_research_mcp_tool("paper_extract_sections", args), expected)
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 30)):
            result = mcp.dispatch_research_mcp_tool("paper_extract_sections", args)
            self.assertFalse(result["ok"])
            self.assertIn("timed out", result["error"])

    def test_large_pdf_is_rejected_before_spawning_a_worker(self):
        from workbench._pdf_section_worker import MAX_PDF_BYTES
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        pdf = root / "large.pdf"
        with pdf.open("wb") as f:
            f.truncate(MAX_PDF_BYTES + 1)
        with patch.object(subprocess, "run", side_effect=AssertionError("unexpected parser launch")):
            result = mcp.dispatch_research_mcp_tool("paper_extract_sections",
                                                    {"pdf_root": str(root), "pdf_path": pdf.name})
        self.assertFalse(result["ok"])
        self.assertIn("limit", result["error"])

    def test_invalid_stdio_message_does_not_break_following_requests(self):
        nested = "[" * (sys.getrecursionlimit() + 50) + "]" * (sys.getrecursionlimit() + 50)
        stream = '\ninvalid\n' + nested + '\n{"method":"notifications/initialized"}\n{"id":5,"method":"ping"}\n'
        with patch.object(sys, "stdin", io.StringIO(stream)), patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(mcp.serve_stdio(), 0)
        parse, failure, ping = map(json.loads, out.getvalue().splitlines())
        self.assertEqual(parse["error"]["code"], -32700)
        # Some decoders reject deep nesting at parse time, others parse a non-request array.
        self.assertIn(failure["error"]["code"], {-32700, -32600})
        self.assertEqual(ping, {"id": 5, "jsonrpc": "2.0", "result": {}})

    def test_stdio_stops_reading_when_the_supervising_process_is_gone(self):
        with patch.object(mcp, "os") as platform, patch.object(sys, "stdin", io.StringIO('{"id":1,"method":"ping"}\n')), \
                patch.object(sys, "stdout", io.StringIO()) as out:
            platform.name = "posix"
            platform.getppid.side_effect = [45, 1]
            self.assertEqual(mcp.serve_stdio(), 0)
            self.assertEqual(out.getvalue(), "")

    def test_invalid_cli_arguments_remain_machine_readable(self):
        for raw in ("[", "[]", "{}"):
            with self.subTest(args=raw), patch.object(sys, "stdout", io.StringIO()) as out:
                self.assertEqual(mcp.main(["--cli", "paper_search", "--args", raw]), 1)
                payload = json.loads(out.getvalue())
                self.assertFalse(payload["ok"])
                self.assertTrue(payload["error"])

    def test_protocol_negotiation_and_unknown_method_preserve_request_id(self):
        for version, expected in (("2024-11-05", "2024-11-05"), ("unsupported", "2025-06-18")):
            reply = mcp.handle_jsonrpc_message(
                {"id": 0, "method": "initialize", "params": {"protocolVersion": version}},
            )
            self.assertEqual(reply["id"], 0)
            self.assertEqual(reply["result"]["protocolVersion"], expected)
            self.assertEqual(reply["result"]["serverInfo"]["name"], "sciauto-research-mcp")
        unknown = mcp.handle_jsonrpc_message({"id": "rpc-id", "method": "unknown"})
        self.assertEqual((unknown["id"], unknown["error"]["code"]), ("rpc-id", -32601))
        self.assertEqual(mcp.handle_jsonrpc_message(None)["error"]["code"], -32600)

    def test_http_foreground_loop_closes_after_interrupt_or_io_failure(self):
        for failure in (KeyboardInterrupt(), OSError("listener")):
            with self.subTest(failure=failure), patch.object(mcp, "build_http_server") as build:
                srv = build.return_value
                srv.serve_forever.side_effect = failure
                if isinstance(failure, OSError):
                    with self.assertRaisesRegex(OSError, "listener"):
                        mcp.serve_http("127.0.0.1", 9000)
                else:
                    self.assertEqual(mcp.serve_http("127.0.0.1", 9000), 0)
                srv.server_close.assert_called_once()

    def test_no_verified_pdf_keeps_unconfirmed_and_conflicting_candidates_distinct(self):
        from workbench.tests.test_r20_s1_mcp_and_skills import _make_pdf_bytes
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = _make_pdf_bytes("Sample")

        def fetch(url, raw=False):
            if not raw:
                if "europepmc" in url:
                    return {"resultList": {"result": [{"pmcid": "PMC1"}]}}
                if "unpaywall" in url:
                    return {"best_oa_location": {"url_for_pdf": "third"}}
                return {}
            if url == "third":
                raise OSError("unavailable")
            return data

        args = {"project_path": str(root), "doi": "10.1000/example", "pdf_url": "first"}
        verdicts = [(False, "article identity unconfirmed"), (False, "article DOI mismatch")]
        with patch.dict(os.environ, UNPAYWALL_EMAIL="test@example.invalid"), \
                patch.object(mcp, "_verify_pdf_bytes", side_effect=verdicts):
            result = mcp.dispatch_research_mcp_tool("paper_download_verified_pdf", args, fetch_fn=fetch)
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "unpaywall_oa: unavailable")
        self.assertEqual([(c["tier"], c["identity"]) for c in result["candidates"]],
                         [("direct", "pending"), ("europepmc_oa", "conflict")])
        self.assertNotIn("savedPath", result)

    def test_arxiv_doi_fallback_does_not_certify_structure_only_pdf(self):
        from workbench.tests.test_r20_s1_mcp_and_skills import _make_pdf_bytes

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        requests = []

        def fetch(url, raw=False):
            if not raw:
                return {}
            requests.append(url)
            return _make_pdf_bytes("Pending identity")

        with patch.dict(os.environ, UNPAYWALL_EMAIL=""):
            result = mcp.dispatch_research_mcp_tool(
                "paper_download_verified_pdf", {"project_path": str(root), "doi": "10.48550/arXiv.2401.10000"},
                fetch_fn=fetch,
            )
        self.assertFalse(result["ok"])
        self.assertEqual(requests, ["https://arxiv.org/pdf/2401.10000.pdf"])
        self.assertEqual(result["candidates"][0]["identity"], "pending")
        self.assertTrue(Path(result["candidates"][0]["savedPath"]).is_file())

    def test_empty_or_partial_dataset_file_records_are_not_invented_files(self):
        info = {"id": "owner/data", "siblings": [None, {}, {"rfilename": None}, {"rfilename": " "},
                                           {"rfilename": 123}, {"rfilename": "data.csv"}]}
        res = mcp.dispatch_research_mcp_tool("dataset_verify", {"dataset_id": info["id"]},
                                           fetch_fn=lambda url: info)
        self.assertEqual(res["fileSample"], ["data.csv"])
