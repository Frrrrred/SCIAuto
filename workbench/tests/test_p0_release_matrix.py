import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from workbench.release_gate import validate_manuscript_release_gate


class ReleaseMatrix(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.text="## Abstract\nThe proof gives a finite bound.\n## Proof\nSee lemma A."
        proof=self.write("proof.md",b"Lemma A. Both finite addends have a finite sum.")
        self.claim=dict(id="c",tier="analytical_derivation",text="The proof gives a finite bound.",
                        evidence=dict(**proof,locator="Lemma A."))
        self.protocol=self.write("protocol.json",json.dumps({"studyType":"theory","noFiguresReason":"Algebraic bound."}).encode())

    def write(self,name,raw):
        (self.root/name).write_bytes(raw)
        return dict(path=name,sha256=hashlib.sha256(raw).hexdigest())

    def gate(self,**kw):
        args=dict(manuscript_text=self.text,claim_inventory=[self.claim],
                  contributions=[dict(type="theory",claimIds=["c"])],protocol=self.protocol,
                  protocol_resolver=lambda ref:ref==self.protocol)
        return validate_manuscript_release_gate(self.root,**(args|kw))

    def test_t06_frozen_theory_and_missing_reference(self):
        result=self.gate()
        self.assertTrue(result["passed"],result["violations"])
        self.assertTrue(result["coverage"]["figuresNotApplicable"])
        self.assertFalse(self.gate(protocol_resolver=lambda _:False)["passed"])
        self.assertFalse(self.gate(claim_inventory=[dict(self.claim,id="",figures=["missing.svg"])])["passed"])
        self.assertFalse(self.gate(claim_inventory=[dict(self.claim,tier="verified_experiment")])["passed"])
        sim=self.gate(claim_inventory=[dict(self.claim,tier="simulator")])
        self.assertIn("simulator_claim_in_abstract_forbidden",[v["code"] for v in sim["violations"]])

    def test_t06_selective_figure_change(self):
        a=self.write("a.svg",b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="2"/></svg>')
        b=self.write("b.svg",b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="3"/></svg>')
        claims=[dict(self.claim,figures=["a.svg"]),dict(self.claim,id="d",figures=["b.svg"])]
        self.assertTrue(self.gate(claim_inventory=claims,figures_manifest=[a,b])["passed"])
        self.write("a.svg",b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        out=self.gate(claim_inventory=claims,figures_manifest=[a,b])
        self.assertFalse(out["passed"])
        self.assertEqual(["c"],[v["claimId"] for v in out["violations"] if v["code"]=="claim_figure_stale"])

    def test_simulation_claim_in_second_abstract_still_blocks_release(self):
        for prefix in ("##", "="):
            with self.subTest(prefix=prefix):
                text = f"{prefix} Abstract\n{self.claim['text']}\n{prefix} 摘要\n模拟结果。\n{prefix} Proof"
                report = self.gate(manuscript_text=text, claim_inventory=[
                    self.claim, dict(id="s", text="模拟结果。", tier="simulator")])
                self.assertIn("simulator_claim_in_abstract_forbidden", [v["code"] for v in report["violations"]])

    def test_structured_abstract_includes_subheadings_until_a_peer_or_parent(self):
        claims = [dict(self.claim, tier="simulator")]
        for header in ("## Abstract ##", "  ## 摘要 ###\r\n### 结果", "## Abstract\n### Results",
                       "= Abstract\n== Results"):
            with self.subTest(header=header):
                report = self.gate(manuscript_text=header + "\n" + self.claim["text"], claim_inventory=claims)
                self.assertIn("simulator_claim_in_abstract_forbidden", [v["code"] for v in report["violations"]])
        for end in ("## Proof", "# Proof"):
            with self.subTest(end=end):
                text = f"## Abstract\n### Results\n{end}\n{self.claim['text']}"
                report = self.gate(manuscript_text=text, claim_inventory=claims)
                self.assertTrue(report["passed"], report["violations"])

    def test_contribution_type_whitespace_does_not_bypass_empirical_requirements(self):
        text = "The confidence interval separates both groups."
        figure = self.write("a.svg", b'<svg><circle r="2"/></svg>')
        for kind in ("empirical_finding", " empirical_finding\t"):
            with self.subTest(kind=kind):
                report = self.gate(manuscript_text=text, figures_manifest=[figure],
                                   claim_inventory=[dict(id="c", tier="bounded_assumption", text=text)],
                                   contributions=[dict(type=kind, claimIds=["c"])])
                codes = {v["code"] for v in report["violations"]}
                self.assertTrue({"contribution_claim_missing", "integrity_inputs_missing"} <= codes, codes)
        self.assertTrue(self.gate(contributions=[dict(type=" theory ", claimIds=["c"])])["passed"])

    def test_figure_review_and_validation_share_the_admitted_version(self):
        original = self.write("a.svg", b'<svg><circle r="2"/></svg>')
        staged = b'<svg><circle r="3"/></svg>'
        current = dict(original, sha256=hashlib.sha256(staged).hexdigest())
        admitted = Mock(return_value=staged)
        report = self.gate(figures_manifest=[current], document_reader=admitted)
        admitted.assert_called_once_with("a.svg")
        self.assertTrue(report["passed"], report["violations"])
        self.assertEqual(report["bodyReview"]["figures"], {"a.svg": current["sha256"]})
        self.assertFalse(self.gate(figures_manifest=[original], document_reader=lambda name: staged)["passed"])

    def test_denied_figure_is_not_reread_from_the_disk(self):
        fig = self.write("a.svg", b'<svg><circle r="2"/></svg>')
        denied = Mock(side_effect=PermissionError("fixture"))
        report = self.gate(figures_manifest=[fig], document_reader=denied)
        denied.assert_called_once_with("a.svg")
        self.assertFalse(report["passed"])
        self.assertIsNone(report["bodyReview"]["figures"]["a.svg"])
        self.assertEqual(report["checkedFigures"], 0)

    def test_headers_alone_do_not_make_figures_publishable(self):
        for path, payload in (("f.png", b"\x89PNG\r\n\x1a\n"), ("f.jpg", b"\xff\xd8"),
                              ("f.pdf", b"%PDF-"), ("f.tif", b"II*\0"), ("f.svg", b"<svg/>")):
            with self.subTest(path=path):
                report = self.gate(figures_manifest=[self.write(path, payload)])
                self.assertFalse(report["passed"])
                self.assertNotEqual(report["readiness"], "ready_with_caveats")

    def test_invalid_and_duplicate_figure_records_do_not_inflate_coverage(self):
        fig = self.write("a.svg", b'<svg><circle r="2"/></svg>')
        report = self.gate(figures_manifest=[fig, fig])
        self.assertFalse(report["passed"])
        self.assertEqual(report["coverage"]["checkedFigures"], 1)
        for entry in (dict(fig, sha256=" "), dict(fig, mtimeNs="bad"), dict(fig, path=["a.svg"])):
            with self.subTest(field=entry):
                self.assertFalse(self.gate(figures_manifest=[entry])["passed"])

    def test_raster_format_and_pixels_are_verified(self):
        from io import BytesIO
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("requires Pillow")
        for suffix, fmt in (("png", "PNG"), ("jpg", "JPEG"), ("tif", "TIFF")):
            with self.subTest(format=fmt):
                data = BytesIO()
                Image.new("RGB", (4, 4), color="blue").save(data, format=fmt)
                fig = self.write("fig." + suffix, data.getvalue())
                self.assertTrue(self.gate(figures_manifest=[fig])["passed"])
                truncated = self.write("fig." + suffix, data.getvalue()[:len(data.getvalue()) // 2])
                self.assertFalse(self.gate(figures_manifest=[truncated])["passed"])

    def test_pdf_requires_a_readable_page_tree(self):
        from io import BytesIO
        try:
            from pypdf import PdfWriter
        except ImportError:
            self.skipTest("requires pypdf")
        data = BytesIO()
        pdf = PdfWriter()
        pdf.add_blank_page(width=72, height=72)
        pdf.write(data)
        fig = self.write("f.pdf", data.getvalue())
        self.assertTrue(self.gate(figures_manifest=[fig])["passed"])
        truncated = self.write("f.pdf", data.getvalue()[:-100])
        self.assertFalse(self.gate(figures_manifest=[truncated])["passed"])

    def test_tool_uses_one_authoritative_manifest(self):
        from workbench.scientific_engines_pack import _h_release
        ctx = SimpleNamespace(project_path=self.root)
        args = dict(manifest_path="release.json", manuscript_text=self.text,
                    claim_inventory=[self.claim], contributions=[dict(type="theory", claimIds=["c"])],
                    figures_manifest=[self.write("a.svg", b'<svg><circle r="2"/></svg>')])
        self.write("release.json", b"{}")
        self.assertFalse(_h_release(ctx, args)["passed"])
        for raw in (b'{"claimInventory":[],"claimInventory":[]}', b'[]', b'{"figuresManifest":{}}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.write("release.json", raw)
                _h_release(ctx, args)
        self.write("release.json", b'{"manuscriptPath":"first.md"}')
        with self.assertRaisesRegex(ValueError, "稿件"):
            _h_release(ctx, dict(args, manuscript_path="second.md"))

    def test_invalid_claim_metadata_is_reported_instead_of_aborting_review(self):
        for fields in (dict(claim_inventory=[dict(self.claim, id=["c"])]),
                       dict(claim_inventory=[dict(self.claim, figures=[{}])]),
                       dict(contributions=[dict(type="theory", claimIds=[["c"]])]),
                       dict(contributions=[dict(type=["theory"], claimIds=["c"])])):
            with self.subTest(fields=fields):
                self.assertFalse(self.gate(**fields)["passed"])

    def test_repeated_includes_cannot_mix_different_revisions_of_one_source(self):
        from workbench import manuscript_scope
        first = b"First revision."
        other = b"Second revision."
        entry = b'!INCLUDE "part.md"\nseparator\n!INCLUDE "part.md"'
        source = Mock(side_effect=[entry, first, other])
        text, versions = manuscript_scope.document(self.root, "paper.md", read=source)
        self.assertEqual(text, "First revision.\nseparator\nFirst revision.")
        self.assertEqual(source.call_count, 2)
        self.assertEqual(versions["part.md"], hashlib.sha256(first).hexdigest())

    def test_repeated_includes_respect_the_document_expansion_limit(self):
        from workbench import manuscript_scope
        entry = b'!INCLUDE "part.md"\n' * 257
        with self.assertRaisesRegex(ValueError, "范围"):
            manuscript_scope.document(self.root, "paper.md",
                                      read=lambda name: entry if name == "paper.md" else b"Text.")

    def test_expanded_utf8_byte_limit_stops_before_reading_later_sections(self):
        from workbench import manuscript_scope
        part = "文" * 20
        sources = {"paper.md": b'!INCLUDE "ch.md"\n!INCLUDE "ch.md"\n!INCLUDE "tail.md"',
                   "ch.md": b'!INCLUDE "part.md"', "part.md": part.encode(), "tail.md": b"z"}
        expected = f"{part}\n{part}\nz"
        size = len(expected.encode())
        with patch.object(manuscript_scope, "MAX_DOCUMENT_BYTES", size):
            text, _ = manuscript_scope.document(self.root, "paper.md", read=sources.__getitem__)
            self.assertEqual(text, expected)
            with self.assertRaisesRegex(ValueError, "单个"):
                manuscript_scope.document(self.root, "staged.md", read=lambda _: b"<!--" + b"x" * size + b"-->")
        read = Mock(side_effect=sources.__getitem__)
        with patch.object(manuscript_scope, "MAX_DOCUMENT_BYTES", size - 2):
            with self.assertRaisesRegex(ValueError, "展开"):
                manuscript_scope.document(self.root, "paper.md", read=read)
        self.assertEqual([call.args[0] for call in read.call_args_list], ["paper.md", "ch.md", "part.md"])
