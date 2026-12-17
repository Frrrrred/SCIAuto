"""Exercise both manuscript statistics endpoints with a temporary synthetic project."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from local_backend import Library
from rpc.evolution_rpc import _handle_integrity_audit, _handle_release_gate


class IntegrityRpc(unittest.TestCase):
    def test_both_entries_validate_real_types_and_the_admitted_source(self):
        lib = Library(Path(self.enterContext(tempfile.TemporaryDirectory())), [])
        project = lib.create("Statistics")
        key = project["id"]
        root = Path(project["workdir"])
        code = "train_test_split(data)"
        meta = dict(proposedTrials=1, baselineTrials=1, totalBenchmarks=1, reportedBenchmarks=1)
        args = dict(codeText=code, manuscriptText="Primary endpoint.", runMeta=meta)
        self.assertTrue(_handle_integrity_audit(lib, key, args)["passed"])
        for changes in (dict(manuscriptText=True), dict(codeText=[code]), dict(runMeta=[meta]),
                        dict(codeLanguage="R"), dict(codePath="analysis.unknown")):
            with self.subTest(changes=changes):
                self.assertFalse(_handle_integrity_audit(lib, key, args | changes)["passed"])

        (root/"analysis.py").write_bytes(code.encode())
        (root/"run.json").write_bytes(json.dumps(meta).encode())
        direct = dict(manuscriptText=True, codePath="analysis.py", runMetaPath="run.json")
        self.assertFalse(_handle_release_gate(lib, key, direct)["integrity"]["passed"])
        (root/"稿件 test.md").write_bytes(b"Primary endpoint.")
        manifest = dict(manuscriptPath="稿件 test.md", codePath="analysis.py", runMetaPath="run.json")
        (root/"manifest.json").write_bytes(json.dumps(manifest).encode())
        good = _handle_release_gate(lib, key, dict(manifestPath="manifest.json"))
        self.assertTrue(good["integrity"]["passed"])
        raw = b"def broken("
        (root/"analysis.py").write_bytes(raw)
        broken = _handle_release_gate(lib, key, dict(manifestPath="manifest.json"))
        self.assertFalse(broken["integrity"]["passed"])
        self.assertEqual(broken["integrity"]["inputStatus"]["analysisCode"]["state"], "syntax_error")
        self.assertEqual(broken["integrity"]["sourceDigests"]["codePath"], hashlib.sha256(raw).hexdigest())
        self.assertNotEqual(good["bodyReview"]["version"], broken["bodyReview"]["version"])
