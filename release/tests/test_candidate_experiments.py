"""Offline Windows release check. Set SCIAUTO_TEST_CANDIDATE to a trusted quick ZIP
and SCIAUTO_TEST_CANDIDATE_SHA256 to its independently verified release digest.
Review the retained receipt and screenshots under artifacts/candidate-experiments.
"""
from pathlib import Path
from io import BytesIO
import json
import os
import sys
import tempfile
import unittest
from zipfile import ZipFile


class CandidateExperiments(unittest.TestCase):
    def test_receipt_requires_approval_evidence_and_stable_outputs(self):
        from release.tests import candidate_experiments as runner
        timeline = []
        for stage, shots in (("record", ["base_run", "variant_run", "compare", "reference", "draft"]),
                             ("reopen", ["compare", "reference"]), ("blocked", ["blocked"]),
                             ("restored", ["compare", "reference"])):
            timeline.append(dict(stage=stage, ui={"steps":["approve-base_run","approve-variant_run"]
                                                  if stage=="record" else []},
                                 status="changed" if stage=="blocked" else "verified",
                                 ids=["a","b"], draft="new", outputs={"result":"same"},
                                 captures={s+".png":"checksum" for s in shots}))
        runner.validate(timeline)
        for index, field, value in ((0,"captures",{}), (1,"outputs",{}), (2,"status","verified"),
                                    (3,"ids",["a","d"]), (3,"draft","changed"), (0,"ui",{"steps":[]})):
            with self.subTest(index=index, field=field), self.assertRaises(AssertionError):
                changed = timeline.copy()
                changed[index] = dict(timeline[index], **{field:value})
                runner.validate(changed)
        with self.assertRaises(AssertionError):
            runner.validate(timeline[:-1])

    def test_wrong_archive_is_rejected_before_startup(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = root / "package.zip"
        with ZipFile(archive, "w") as bundle:
            bundle.writestr("SCIAuto.exe", b"not an application")
        with self.assertRaises(ValueError):
            runner.extract(archive, "0"*64, root/"payload")
        self.assertFalse((root/"payload").exists())

    def test_extracts_only_the_pinned_nested_distribution(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        archive = root / "candidate.zip"
        wheel = BytesIO()
        with ZipFile(wheel, "w") as bundle:
            bundle.writestr("frontend/ui/module.js", b"// fixture")
        with ZipFile(archive, "w") as bundle:
            bundle.writestr("SCIAuto/SCIAuto.exe", b"test only")
            bundle.writestr("SCIAuto/test.whl", wheel.getvalue())
        result = runner.extract(archive, runner.checksum(archive), root/"payload")
        self.assertEqual((root/"app/frontend/ui/module.js").read_bytes(), b"// fixture")
        self.assertEqual(result["desktop"], runner.checksum(root/"payload/SCIAuto/SCIAuto.exe"))

    def test_windows_ambiguous_or_out_of_root_members_are_never_written(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # Windows ZipFile.writestr normalizes this separator before storing the entry.
        with self.assertRaises(ValueError):
            runner._member_key("SCIAuto\\other")
        for n, suffix in enumerate(("../outside", "C:device", "SCIAuto/../same",
                                    "SCIAuto/run.", "SCIAuto/aux", "SCIAuto/TEST.exe")):
            archive = root / f"package-{n}.zip"
            with ZipFile(archive, "w") as bundle:
                bundle.writestr("SCIAuto/test.exe", b"first")
                bundle.writestr(suffix, b"ambiguous")
            dest = root / f"destination-{n}"
            with self.subTest(name=suffix):
                with self.assertRaises(ValueError):
                    runner.extract(archive, runner.checksum(archive), dest)
                self.assertFalse(any(dest.iterdir()))
                self.assertFalse((root/"outside").exists())

    def test_rejects_nonempty_run_directory_without_changing_it(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        receipt = root/"receipt.json"
        receipt.write_bytes(b"previous")
        with self.assertRaises(ValueError):
            runner.run(root, root/"missing.zip", "0"*64, root/"host")
        self.assertEqual(receipt.read_bytes(), b"previous")

    def test_only_the_test_profile_and_expected_interpreter_are_inherited(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = runner.profile(root, dict(SCIAUTO_MODEL_URL="dummy", HTTPS_PROXY="sentinel",
                                        GITHUB_TOKEN="sentinel", SystemRoot="C:/Windows"))
        self.assertNotIn("sentinel", env.values())
        self.assertNotIn("SCIAUTO_MODEL_URL", env)
        self.assertEqual(env["SCIAUTO_BIND_HOST"], "127.0.0.1")
        self.assertEqual(env["SCIAUTO_PYTHON"], sys.executable)
        for name in ("SCIAUTO_DESKTOP_STATE", "SCIAUTO_BLIND_VAULT_DIR", "LOCALAPPDATA", "USERPROFILE"):
            self.assertTrue(Path(env[name]).is_relative_to(root))
        marker = Path(env["SCIAUTO_HOME"]) / "previous-session"
        marker.write_bytes(b"retained")
        again = runner.profile(root, {})
        self.assertEqual(again["SCIAUTO_HOME"], env["SCIAUTO_HOME"])
        self.assertEqual(marker.read_bytes(), b"retained")

    @unittest.skipUnless(os.name=="nt" and os.environ.get("SCIAUTO_TEST_CANDIDATE"),
                         "Explicit local release ZIP and SHA-256 required")
    def test_packaged_restart_and_invalidation(self):
        from release.tests import candidate_experiments as runner
        from release.tests.webview_probe import ROOT, compile_probe
        # Windows input services may keep logs open inside the disposable profile.
        # Retain each release run separately with its evidence, even on failure.
        parent = ROOT / "artifacts" / "candidate-experiments"
        parent.mkdir(parents=True, exist_ok=True)
        output = Path(tempfile.mkdtemp(dir=parent, prefix="run-"))
        print("Candidate evidence:", output, flush=True)
        host = compile_probe(output, "CandidateWindow")
        root = output / "case"
        root.mkdir()
        runner.run(root, Path(os.environ["SCIAUTO_TEST_CANDIDATE"]),
                   os.environ["SCIAUTO_TEST_CANDIDATE_SHA256"], host)
        receipt = json.loads((root/"receipt.json").read_text(encoding="utf8"))
        self.assertEqual([r["stage"] for r in receipt["stages"]], list(runner.STAGES))
        self.assertEqual(receipt["stages"][-1]["versions"], 2)
        self.assertIn("approve-variant_run", receipt["stages"][0]["ui"]["steps"])
        self.assertTrue(all(r["closed"] for r in receipt["stages"]))
