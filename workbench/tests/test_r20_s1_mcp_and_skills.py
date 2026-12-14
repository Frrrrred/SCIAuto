"""R20 Stage 1 TDD Suite: 12-Source Research MCP, Normalized Citation Audit, Internal MCP Bridge & Unified Skill Router."""
from __future__ import annotations

import gzip
import io
import json
import os
from pathlib import Path
import socket
import sys
import tarfile
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT), str(REPO_ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from frontend import local_mcp, local_mcp_agent_bridge
from sciauto.builtin_skills import BUILTIN_SKILLS_DIR
from workbench import agent_tools, citation_audit, interactive_controls, research_mcp_server


def _make_pdf_bytes(first_page_text: str) -> bytes:
    try:
        import pymupdf

        buf = io.BytesIO()
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 72), first_page_text)
            doc.save(buf)
        return buf.getvalue()
    except ImportError:
        # Pure-stdlib valid PDF-1.4 synthesizer for bare CI runners without PyMuPDF
        tj_ops = []
        y = 740
        for line in first_page_text.splitlines():
            esc = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            tj_ops.append(f"1 0 0 1 72 {y} Tm ({esc}) Tj")
            y -= 16
        stream = ("BT /F1 12 Tf " + " ".join(tj_ops) + " ET").encode("latin-1", errors="replace")
        objs = [
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
            b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
            f"4 0 obj << /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream\nendobj\n",
            b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        ]
        out = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for o in objs:
            offsets.append(len(out))
            out.extend(o)
        xref_pos = len(out)
        out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
        return bytes(out)


class R20Stage1McpAndSkillsTests(unittest.TestCase):
    def test_01_multi_source_paper_search_arxiv_tex_verified_pdf_and_section_sandbox(self):
        def fake_fetch(url: str, raw: bool = False):
            if "api.openalex.org" in url:
                return {
                    "results": [
                        {
                            "title": "Attention Is All You Need",
                            "doi": "https://doi.org/10.48550/arXiv.1706.03762",
                            "publication_year": 2017,
                            "cited_by_count": 120000,
                            "authorships": [{"author": {"display_name": "Ashish Vaswani"}}],
                            "open_access": {"oa_url": "https://arxiv.org/pdf/1706.03762.pdf"},
                        }
                    ]
                }
            if "export.arxiv.org/api/query" in url:
                xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<feed xmlns="http://www.w3.org/2005/Atom">'
                    "<entry>"
                    "<id>http://arxiv.org/abs/1706.03762v7</id>"
                    "<title>Attention Is All You Need</title>"
                    "<summary>Transformer architecture based solely on attention mechanisms.</summary>"
                    "<published>2017-06-12T17:57:34Z</published>"
                    "<author><name>Ashish Vaswani</name></author>"
                    "</entry>"
                    "<entry>"
                    "<id>http://arxiv.org/abs/2401.99999v1</id>"
                    "<title>Sparse Optical 4D-STEM Ptychography</title>"
                    "<summary>Fast phase retrieval under low dose.</summary>"
                    "<published>2024-01-15T00:00:00Z</published>"
                    "<author><name>Alice Chen</name></author>"
                    "</entry>"
                    "</feed>"
                )
                return xml.encode("utf-8") if raw else {"xml": xml}
            if "api2.openreview.net" in url:
                return {
                    "notes": [
                        {
                            "id": "or_note_1",
                            "content": {
                                "title": {"value": "Modular Flow Matching on Manifolds"},
                                "authors": {"value": ["Bob Li"]},
                                "abstract": {"value": "Riemannian generative modeling."},
                            },
                        }
                    ]
                }
            if "huggingface.co/api/datasets/" in url:
                return {"id": "squad", "downloads": 50000, "cardData": {"license": "mit"}, "siblings": [{"rfilename": "train.parquet"}]}
            return {}

        # Both canonical `paper_search` and UI alias `academic_search` must work and deduplicate across sources
        res = research_mcp_server.dispatch_research_mcp_tool(
            "academic_search",
            {"query": "attention", "sources": ["openalex", "arxiv", "openreview"], "max_results": 5},
            fetch_fn=fake_fetch,
        )
        self.assertTrue(res["ok"], res)
        titles = [it["title"] for it in res["items"]]
        # "Attention Is All You Need" appears in both OpenAlex and arXiv -> deduplicated to 1 entry!
        self.assertEqual(titles.count("Attention Is All You Need"), 1)
        self.assertIn("Sparse Optical 4D-STEM Ptychography", titles)
        self.assertIn("Modular Flow Matching on Manifolds", titles)
        self.assertGreaterEqual(len(research_mcp_server.SUPPORTED_ACADEMIC_SOURCES), 12)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Build in-memory arXiv tar.gz with safe main.tex + unsafe ../escape.tex
            tar_buf = io.BytesIO()
            with tarfile.open(fileobj=tar_buf, mode="w:gz") as tf:
                tex_bytes = b"\\section{Method}\nWe optimize $\\mathcal{L}(\\theta) = \\|Ax - b\\|_2^2$.\n"
                ti = tarfile.TarInfo("main.tex")
                ti.size = len(tex_bytes)
                tf.addfile(ti, io.BytesIO(tex_bytes))
                bad = tarfile.TarInfo("../escape.tex")
                bad.size = 4
                tf.addfile(bad, io.BytesIO(b"evil"))
            archive_bytes = tar_buf.getvalue()

            tex_res = research_mcp_server.dispatch_research_mcp_tool(
                "paper_fetch_arxiv_tex",
                {"arxiv_id": "1706.03762", "save_dir": str(root / "ref-papers")},
                fetch_fn=lambda url, raw=False: archive_bytes,
            )
            self.assertTrue(tex_res["ok"], tex_res)
            self.assertTrue((root / "ref-papers" / "1706.03762" / "main.tex").is_file())
            self.assertFalse((root / "escape.tex").exists())

            # Verified PDF download: reject HTML interstitial & mismatched title PDF, accept matching PDF
            bad_html = research_mcp_server.dispatch_research_mcp_tool(
                "paper_download_verified_pdf",
                {
                    "pdf_url": "https://example.org/fake.pdf",
                    "expected_title": "Sparse Optical 4D-STEM Ptychography",
                    "save_dir": str(root / "pdfs"),
                },
                fetch_fn=lambda url, raw=False: b"<html>Cloudflare challenge</html>",
            )
            self.assertFalse(bad_html["ok"])

            wrong_pdf = _make_pdf_bytes("Completely Unrelated Cooking Recipe Collection")
            bad_mismatch = research_mcp_server.dispatch_research_mcp_tool(
                "paper_download_verified_pdf",
                {
                    "pdf_url": "https://example.org/wrong.pdf",
                    "expected_title": "Sparse Optical 4D-STEM Ptychography",
                    "save_dir": str(root / "pdfs"),
                },
                fetch_fn=lambda url, raw=False: wrong_pdf,
            )
            self.assertFalse(bad_mismatch["ok"])

            good_pdf = _make_pdf_bytes(
                "Sparse Optical 4D-STEM Ptychography\nAbstract\nLow-dose electron ptychography.\n"
                "Introduction\nPhase problem background.\nMethods\nIterative gradient solver.\nConclusion\nValidated."
            )
            ok_dl = research_mcp_server.dispatch_research_mcp_tool(
                "paper_download_verified_pdf",
                {
                    "pdf_url": "https://example.org/good.pdf",
                    "expected_title": "Sparse Optical 4D-STEM Ptychography",
                    "save_dir": str(root / "pdfs"),
                },
                fetch_fn=lambda url, raw=False: good_pdf,
            )
            self.assertTrue(ok_dl["ok"], ok_dl)
            saved_pdf = Path(ok_dl["savedPath"])
            self.assertTrue(saved_pdf.is_file())

            # Subprocess sandboxed PDF section extraction
            sec_res = research_mcp_server.dispatch_research_mcp_tool(
                "paper_extract_sections",
                {"pdf_path": saved_pdf.name, "pdf_root": str(root / "pdfs")},
            )
            self.assertTrue(sec_res["ok"], sec_res)
            sec_names = {s["heading"].lower() for s in sec_res["sections"]}
            self.assertTrue({"abstract", "methods"} <= sec_names, sec_names)

            ds_res = research_mcp_server.dispatch_research_mcp_tool(
                "dataset_verify",
                {"dataset_id": "squad"},
                fetch_fn=fake_fetch,
            )
            self.assertTrue(ds_res["ok"], ds_res)
            self.assertEqual(ds_res["datasetId"], "squad")

    def test_02_citation_audit_handles_latex_braces_initials_abbreviations_and_arxiv(self):
        authority = {
            "type": "journal-article",
            "DOI": "10.1038/s41467-024-12345-6",
            "title": ["Deep Phase Retrieval for {4D-STEM} Imaging".replace("{", "").replace("}", "")],
            "author": [
                {"given": "Ashish", "family": "Vaswani"},
                {"given": "Noam", "family": "Shazeer"},
            ],
            "published": {"date-parts": [[2024]]},
            "container-title": ["Nature Communications"],
            "volume": "15",
            "article-number": "4321",
        }
        entry_abbrev = {
            "key": "vaswani2024",
            "doi": "10.1038/s41467-024-12345-6",
            "title": "Deep Phase Retrieval for {4D-STEM} Imaging",
            "author": "Vaswani, A. and N. Shazeer",
            "year": "2024",
            "journal": "Nat. Commun.",
            "volume": "15",
            "pages": "4321",
        }
        res_ok = citation_audit.verify(entry_abbrev, lambda _u: {"message": authority})
        self.assertEqual(res_ok["status"], "verified", res_ok)

        # Reversed author order MUST still fail verification
        entry_reversed = {**entry_abbrev, "author": "N. Shazeer and A. Vaswani"}
        res_rev = citation_audit.verify(entry_reversed, lambda _u: {"message": authority})
        self.assertEqual(res_rev["status"], "metadata_mismatch")
        self.assertEqual(res_rev["fields"]["authors"]["status"], "mismatch")

        # Alias `verify_doi_bibtex` must also work in MCP dispatcher
        alias_res = research_mcp_server.dispatch_research_mcp_tool(
            "verify_doi_bibtex",
            {"entry": entry_abbrev},
            fetch_fn=lambda _u: {"message": authority},
        )
        self.assertTrue(alias_res["ok"])
        self.assertEqual(alias_res["metadataAudit"]["status"], "verified")

    def test_03_paper_mcp_auto_registered_in_bridge_and_internal_http_secret_supported(self):
        with tempfile.TemporaryDirectory() as tmp:
            sec_file = Path(tmp) / "rpc.secret"
            sec_file.write_text("r20-test-shared-secret-999", encoding="utf-8")

            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]

            old_env = {k: os.environ.get(k) for k in ("SCIAUTO_INTERNAL_RPC_SECRET_FILE", "SCIAUTO_PAPER_MCP_URL")}
            os.environ["SCIAUTO_INTERNAL_RPC_SECRET_FILE"] = str(sec_file)
            os.environ["SCIAUTO_PAPER_MCP_URL"] = f"http://127.0.0.1:{port}"
            srv = research_mcp_server.build_http_server("127.0.0.1", port)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            try:
                local_mcp_agent_bridge.ensure_builtin_research_mcp_registered()
                schemas = local_mcp_agent_bridge.offered_mcp_schemas("sciauto_research_mcp")
                names = {s["name"] for s in schemas}
                self.assertIn("mcp__sciauto_research_mcp__paper_search", names)
                ctx = agent_tools.ToolContext(project_path=Path(tmp), chat_id="c1", job_id="0" * 32)
                call_out = local_mcp_agent_bridge.execute_mcp_tool(
                    ctx,
                    "mcp__sciauto_research_mcp__dag_workflow_validate",
                    {
                        "objective": "test",
                        "nodes": [
                            {"id": "n1", "title": "Step 1", "tool": "sciauto_list_files"},
                            {"id": "n2", "title": "Step 2", "tool": "sciauto_list_files", "dependsOn": ["n1"]},
                        ],
                    },
                )
                self.assertTrue(call_out["ok"], call_out)
            finally:
                srv.shutdown()
                srv.server_close()
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_04_twelve_builtin_mit_skills_fuzzy_search_and_progressive_skill_router(self):
        from workbench import skill_router

        skills = skill_router.discover_builtin_skills()
        self.assertGreaterEqual(len(skills), 12, [s["slug"] for s in skills])
        for s in skills:
            self.assertEqual(s["license"], "MIT", s)
            self.assertLessEqual(len(s["description"]), 240, s)

        compact_idx = skill_router.build_compact_skill_index()
        self.assertLessEqual(len(compact_idx), 1600)
        self.assertIn("sciauto_activate_skill", compact_idx)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mentions = interactive_controls.search_fuzzy_mentions(root, query="@skill:idea")
            slugs = {it["value"] for it in mentions["items"]}
            self.assertIn("sciauto-idea-mve", slugs)

            expanded = interactive_controls.expand_mention_tokens(root, "请按 @skill:sciauto-idea-mve 进行立项审查")
            self.assertTrue(any("sciauto-idea-mve" in b for b in expanded["blocks"]), expanded)

            ctx = agent_tools.ToolContext(project_path=root, chat_id="c1", job_id="0" * 32)
            act = skill_router.activate_skill(ctx, {"slug": "sciauto-idea-mve"})
            self.assertTrue(act["ok"], act)
            self.assertIn("MVE", act["content"])


if __name__ == "__main__":
    unittest.main()
