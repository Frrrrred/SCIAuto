"""Human decisions must be about fresh, source-bound evidence on the reviewed revision."""
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from workbench.memory_fabric import MemoryFabric


class HypothesisEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name)
        self.enterContext(patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(self.ws / "test-vault")))
        self.ws.joinpath("notes.md").write_text("Research question\n", encoding="utf8")
        self.result = self.ws / "结果.txt"
        self.result.write_bytes(b"held-out improvement = 3%\n")
        self.fab = MemoryFabric(self.ws)
        self.hyp = self.create("working_hypothesis")
        self.mid = self.hyp["id"]
        self.source = {"file_line": "结果.txt:L1"}

    def create(self, claim, approved=True):
        return self.fab.propose_memory(
            title="Improvement", body="Does A improve B?", claim_type=claim,
            provenance={"file_line": "notes.md:L1"}, created_by="user", auto_approve=approved,
        )

    def evolve(self, **kwargs):
        args = dict(outcome="supported", evidence_note="Hold-out gain 3%", expected_revision=1, provenance=self.source)
        return self.fab.evolve_hypothesis(kwargs.pop("mid", self.mid), **{**args, **kwargs})

    def propose(self, source=None):
        return self.fab.propose_hypothesis_evolution(
            self.mid, proposed_outcome="supported", evidence_note="Hold-out gain 3%", provenance=source or self.source,
        )

    def test_cannot_promote_from_text_alone_or_old_page(self):
        with self.assertRaises(ValueError):
            self.fab.evolve_hypothesis(self.mid, outcome="supported", evidence_note="Only an opinion")
        for switch in (dict(expected_revision=None), dict(expected_revision=True), dict(expected_revision=2),
                       dict(provenance=None), dict(provenance={}), dict(provenance={"turn": "@turn:question"}),
                       dict(provenance={"file_line": "notes.md:1"}), dict(provenance={"file_line": "结果.txt:L9"}),
                       dict(provenance={"data_sha256": {"结果.txt": "0" * 64}}), dict(evidence_note=" ")):
            with self.subTest(switch=switch), self.assertRaises(ValueError):
                self.evolve(**switch)
        self.assertEqual(self.hyp, self.fab.get_entry(self.mid))

    def test_new_path_for_original_bytes_or_out_of_scope_path_is_not_new_evidence(self):
        (self.ws / "copy.txt").write_bytes((self.ws / "notes.md").read_bytes())
        for name in ("copy.txt:L1", "../else.txt:L1", ".sciauto/memory/MEMORY.md:L1"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.evolve(provenance={"file_line": name})

    def test_only_approved_working_hypotheses_are_eligible(self):
        for row in (self.create("working_hypothesis", False), self.create("preference"),
                    self.fab.decide_proposal(self.mid, action="reject")):
            with self.subTest(row=row["id"]), self.assertRaises(ValueError):
                self.evolve(mid=row["id"], expected_revision=row["revision"])
            self.assertEqual(row, self.fab.get_entry(row["id"]))
        with self.assertRaises(PermissionError):
            self.evolve(_from_agent_tool=True)

    def test_cannot_bypass_evolution_via_general_edit(self):
        for claim in ("verified_observation", "negative_result"):
            with self.assertRaises(ValueError):
                self.fab.decide_proposal(self.mid, action="edit", edited_claim_type=claim)
        self.assertEqual(self.hyp, self.fab.get_entry(self.mid))
        self.fab.decide_proposal(self.mid, action="edit", edited_claim_type="preference")
        with self.assertRaises(ValueError):
            self.fab.decide_proposal(self.mid, action="edit", edited_claim_type="verified_observation")

    def test_opinion_without_result_never_implies_falsification_and_is_preserved(self):
        item = self.evolve(outcome="tested", evidence_note="未显著，仍待复验", provenance=None)
        self.assertEqual(item["claim_type"], "working_hypothesis")
        self.assertEqual(item["body"], self.hyp["body"])
        self.assertEqual(item["provenance"]["_hypothesis"]["evidenceNote"], "未显著，仍待复验")
        with self.assertRaises(ValueError):
            self.evolve()
        final = self.evolve(expected_revision=item["revision"])
        self.assertEqual(final["claim_type"], "verified_observation")
        prov = final["provenance"]
        self.assertEqual(prov["_hypothesisHistory"], [item["provenance"]["_hypothesis"]])
        self.assertEqual(prov["_hypothesis"]["resultSources"], self.source)
        self.assertEqual(set(prov["_resolved"]), {"notes.md:L1", "结果.txt:L1"})
        self.result.write_bytes(b"changed")
        self.assertEqual([self.mid], self.fab.refresh_provenance_validity())

    def test_data_hash_and_original_source_are_both_required_after_falsification(self):
        sha = hashlib.sha256(self.result.read_bytes()).hexdigest()
        row = self.evolve(outcome="falsified", provenance={"data_sha256": [{"path": "结果.txt", "sha256": sha}]})
        self.assertEqual(row["claim_type"], "negative_result")
        self.assertEqual(row["provenance"]["data_sha256"], {"结果.txt": sha})
        self.ws.joinpath("notes.md").unlink()
        self.assertEqual([self.mid], self.fab.refresh_provenance_validity())

    def test_changed_original_evidence_cannot_be_replaced(self):
        self.ws.joinpath("notes.md").write_bytes(b"changed\n")
        with self.assertRaises(ValueError):
            self.evolve()
        self.assertEqual(self.hyp, self.fab.get_entry(self.mid))

    def test_review_rechecks_frozen_source_and_proposal_status(self):
        prop = self.propose()
        self.result.write_bytes(b"drift\n")
        with self.assertRaises(ValueError):
            self.fab.approve_hypothesis_proposal(prop["proposalId"])
        self.assertEqual(self.hyp, self.fab.get_entry(self.mid))
        self.assertEqual([prop], self.fab.list_hypothesis_proposals())
        self.fab.reject_hypothesis_proposal(prop["proposalId"])
        with self.assertRaises((ValueError, KeyError)):
            self.fab.approve_hypothesis_proposal(prop["proposalId"])

    def test_distinct_results_must_not_replace_an_existing_review(self):
        prop = self.propose()
        self.result.write_bytes(b"new result\n")
        newer = self.propose()
        self.assertNotEqual(prop["proposalId"], newer["proposalId"])
        self.assertEqual(2, len(self.fab.list_hypothesis_proposals()))
        row = self.fab.approve_hypothesis_proposal(newer["proposalId"])
        self.assertEqual(row["claim_type"], "verified_observation")
        with self.assertRaises(ValueError):
            self.fab.approve_hypothesis_proposal(prop["proposalId"])

    def test_corrupt_inbox_must_not_be_silently_overwritten(self):
        path = self.fab.mem_dir / "hypothesis_proposals.json"
        path.write_bytes(b"[{")
        with self.assertRaises(ValueError):
            self.propose()
        self.assertEqual(path.read_bytes(), b"[{")

    def test_partial_receipt_failure_is_not_a_second_decision(self):
        prop = self.propose()
        with patch.object(self.fab, "_save_hypothesis_proposals", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "已写入"):
                self.fab.approve_hypothesis_proposal(prop["proposalId"])
        self.assertEqual(self.fab.list_hypothesis_proposals(), [])
        self.assertEqual(self.fab.list_hypothesis_proposals(status=None)[0]["status"], "approved")
        with self.assertRaises(ValueError):
            self.fab.reject_hypothesis_proposal(prop["proposalId"])
        self.assertEqual(self.fab.get_entry(self.mid)["revision"], 2)

    def test_projected_markdown_failure_reports_the_committed_record(self):
        with patch.object(self.fab, "rebuild_markdown_views", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "已写入"):
                self.evolve()
        self.assertEqual(self.fab.get_entry(self.mid)["claim_type"], "verified_observation")
        with self.assertRaises(ValueError):
            self.evolve()

    def test_old_proposal_without_snapshot_cannot_be_silently_upgraded(self):
        import json
        prop = self.propose()
        del prop["resultSnapshot"]
        path = self.fab.mem_dir / "hypothesis_proposals.json"
        path.write_text(json.dumps([prop]), encoding="utf8")
        with self.assertRaises(ValueError):
            self.fab.approve_hypothesis_proposal(prop["proposalId"])
        self.assertEqual(self.fab.get_entry(self.mid), self.hyp)
        self.assertEqual(self.fab.list_hypothesis_proposals(), [prop])

    def test_outstanding_review_is_idempotent_but_does_not_inherit_an_old_rejection(self):
        first = self.propose()
        self.assertEqual(first, self.propose())
        self.fab.reject_hypothesis_proposal(first["proposalId"])
        new = self.propose()
        self.assertNotEqual(first["proposalId"], new["proposalId"])
        with self.assertRaises(ValueError):
            self.fab.approve_hypothesis_proposal(first["proposalId"])
        approved = self.fab.approve_hypothesis_proposal(new["proposalId"], steering_note="held-out only")
        self.assertIn("held-out only", approved["provenance"]["_hypothesis"]["evidenceNote"])
        with self.assertRaises(ValueError):
            self.propose()

    def test_blind_lock_after_the_proposal_blocks_review(self):
        prop = self.propose()
        self.lock("结果.txt")
        with self.assertRaisesRegex(ValueError, "盲锁"):
            self.fab.approve_hypothesis_proposal(prop["proposalId"])
        self.assertEqual(self.fab.list_hypothesis_proposals(), [prop])
        self.assertEqual(self.fab.get_entry(self.mid), self.hyp)

    def test_approval_cannot_adopt_a_new_version_mid_review(self):
        prop = self.propose()
        evolve = self.fab.evolve_hypothesis
        def changed(*args, **kwargs):
            self.fab.decide_proposal(self.mid, action="edit", edited_body="Revised premise")
            return evolve(*args, **kwargs)
        with patch.object(self.fab, "evolve_hypothesis", side_effect=changed):
            with self.assertRaises(ValueError):
                self.fab.approve_hypothesis_proposal(prop["proposalId"])
        self.assertEqual(self.fab.get_entry(self.mid)["body"], "Revised premise")
        self.assertEqual(self.fab.list_hypothesis_proposals(), [prop])

    def test_none_and_empty_source_paths_fail_explicitly(self):
        for source in ({"file_line": []}, {"file_line": None}, {"file_line": "结果.txt:L0"},
                       {"data_sha256": {"": "f" * 64}}):
            with self.assertRaises(ValueError):
                self.propose(source)
        with self.assertRaises(KeyError):
            self.evolve(mid="nonexistent")
        self.assertEqual(self.fab.list_hypothesis_proposals(), [])

    @property
    def ledger(self):
        return self.ws / ".sciauto" / "provenance.sqlite3"

    def lock(self, path):
        from contextlib import closing
        with closing(sqlite3.connect(self.ledger)) as db, db:
            db.execute("INSERT INTO blind_locks VALUES(?,1,'test','reviewer',1)", (path,))

    def test_lost_ledger_cannot_be_recreated_by_approval_or_new_memory(self):
        prop = self.propose()
        self.ledger.unlink()
        with self.assertRaises(ValueError):
            self.fab.approve_hypothesis_proposal(prop["proposalId"])
        with self.assertRaises(ValueError):
            self.create("working_hypothesis")
        self.assertFalse(self.ledger.exists())
        self.assertEqual(self.fab.get_entry(self.mid), self.hyp)
        self.assertEqual(self.fab.list_hypothesis_proposals(), [prop])
        self.assertEqual(self.fab.refresh_provenance_validity(), [self.mid])
        self.assertFalse(self.ledger.exists())

    def test_replaced_ledger_without_lock_table_is_not_repaired_on_read(self):
        self.ledger.unlink()
        self.ledger.touch()
        with self.assertRaises(ValueError):
            self.evolve()
        self.assertEqual(self.ledger.read_bytes(), b"")

    def test_untrusted_links_and_nested_projects_cannot_be_used_as_results(self):
        alias = self.ws / "alias.txt"
        alias.hardlink_to(self.result)
        self.lock(self.result.name)
        nested = self.ws / "separate"
        (nested / ".sciauto").mkdir(parents=True)
        (nested / "output.txt").write_bytes(b"nested result")
        for source in ("alias.txt:L1", "separate/output.txt:L1"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.evolve(provenance={"file_line": source})
        self.assertEqual(self.fab.get_entry(self.mid), self.hyp)

    def test_protected_hardlink_added_after_approval_cannot_be_read_by_dreamer(self):
        from workbench import memory_dreamer, knowledge_history
        alias = self.ws / "other.txt"
        alias.hardlink_to(self.ws / "notes.md")
        self.assertFalse(knowledge_history.fabric_current(self.ws, self.hyp, {}))
        with self.assertRaises(ValueError):
            memory_dreamer.document_checkpoints(self.fab, [self.hyp])

    def test_blank_file_or_blank_selected_lines_are_not_results(self):
        self.result.write_bytes(b" \t\n \n")
        digest = hashlib.sha256(self.result.read_bytes()).hexdigest()
        with self.assertRaises(ValueError):
            self.evolve(provenance={"data_sha256": {self.result.name: digest}})
        self.result.write_text("\ufeff\u3000\n", encoding="utf8")
        with self.assertRaises(ValueError):
            self.evolve()
        self.result.write_bytes(b"header\n\t\n \nresult\n")
        with self.assertRaises(ValueError):
            self.evolve(provenance={"file_line": "结果.txt:L2-L3"})
        row = self.evolve(provenance={"file_line": "结果.txt:L2-L4"})
        self.assertEqual(row["claim_type"], "verified_observation")

    def test_read_only_checks_cannot_initialize_a_fresh_ledger(self):
        from workbench import memory_sources
        bare = self.ws / "bare"
        bare.mkdir()
        (bare / "notes.txt").write_bytes(b"note")
        with self.assertRaises(ValueError):
            memory_sources.resolve(bare, {"file_line": "notes.txt:L1"})
        self.assertFalse((bare / ".sciauto").exists())

    def test_ledger_detection_is_read_only_and_conservative_on_damage(self):
        from workbench import memory_sources, provenance
        other = self.ws / "fresh"
        other.mkdir()
        self.assertFalse(memory_sources.ledger_expected(other))
        self.assertFalse((other / ".sciauto").exists())
        manifest = provenance.workspace_vault_path(other) / "manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_bytes(b"{}")
        self.assertTrue(memory_sources.ledger_expected(other))
        manifest.unlink()
        control = other / ".sciauto"
        control.mkdir()
        broken = control / "memory_fabric.sqlite3"
        broken.write_bytes(b"not a database")
        self.assertTrue(memory_sources.ledger_expected(other))
        with self.assertRaises(ValueError):
            memory_sources.prepare_first_ledger(other)
        self.assertEqual(broken.read_bytes(), b"not a database")
        self.assertFalse((control / "provenance.sqlite3").exists())

    def test_ledger_detection_does_not_need_a_proposal_to_recognize_missing_evidence(self):
        from workbench import memory_sources
        self.ledger.unlink()
        self.assertTrue(memory_sources.ledger_expected(self.ws))
        with self.assertRaises(ValueError):
            self.create("working_hypothesis")
        self.assertFalse(self.ledger.exists())

    def test_blind_lock_blocks_unicode_aliases_in_descendant_paths(self):
        directory = self.ws / "café"
        directory.mkdir()
        (directory / "run.txt").write_bytes(b"value")
        self.lock("CAFE\u0301")
        with self.assertRaisesRegex(ValueError, "盲锁"):
            self.evolve(provenance={"file_line": "café/run.txt:L1"})
