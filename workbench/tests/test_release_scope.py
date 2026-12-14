import hashlib
import tempfile
import unittest
from pathlib import Path
from workbench.release_gate import validate_manuscript_release_gate


class ReleaseScope(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.raw = b"README\nA file can be found."
        (self.root / "readme.txt").write_bytes(self.raw)
        self.claim = dict(id="c", text="Green notebooks improve attention.", tier="verified_literature",
                          evidence=dict(path="readme.txt", sha256=hashlib.sha256(self.raw).hexdigest(), locator="A file can be found."))
        fig = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="2"/></svg>'
        (self.root / "fig.svg").write_bytes(fig)
        self.fig = dict(path="fig.svg", sha256=hashlib.sha256(fig).hexdigest())

    def gate(self, text, claim):
        return validate_manuscript_release_gate(self.root, manuscript_text="## Proof\n" + text, claim_inventory=[claim],
                figures_manifest=[self.fig], contributions=[dict(type="theory", claimIds=["c"])])

    def test_unrelated_source(self):
        report = self.gate(self.claim["text"], self.claim)
        self.assertFalse(report["passed"], report)

    def test_omitted_sentence(self):
        report = self.gate(self.claim["text"] + " The same intervention eliminates reading errors.",
                           dict(self.claim, tier="bounded_assumption"))
        self.assertFalse(report["passed"], report)
        self.assertEqual(len(report["bodyReview"]["unreviewed"]), 1)

    def test_typst_abstract(self):
        for heading in ("= Abstract","### Abstract"):
            with self.subTest(heading=heading):
                report = self.gate(heading+"\n"+self.claim["text"], dict(self.claim, tier="simulator"))
                self.assertIn("simulator_claim_in_abstract_forbidden",[v["code"] for v in report["violations"]])

    def test_quoted_claim_remains_in_review_scope(self):
        report=self.gate(self.claim["text"]+"\n> An unsupported claim remains visible.",dict(self.claim,tier="bounded_assumption"))
        self.assertEqual(report["bodyReview"]["pending"],["An unsupported claim remains visible."])
