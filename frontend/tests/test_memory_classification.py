from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from workbench.memory_fabric import MemoryFabric

class ClassifiedMemory(unittest.TestCase):
    def test_unclassified_requires_explicit_review_and_source(self):
        with TemporaryDirectory() as folder:
            p=Path(folder);(p/"source.txt").write_text("measured: 42")
            fabric=MemoryFabric(p)
            row=fabric.propose_memory(title="result",body="42",provenance={"file_line":"source.txt:L1"})
            self.assertEqual("unclassified",row["claim_type"])
            self.assertEqual("proposed",row["review_state"])
            with self.assertRaises(ValueError): fabric.decide_proposal(row["id"],action="approve")
            out=fabric.decide_proposal(row["id"],action="edit",edited_claim_type="negative_result",expected_revision=1)
            self.assertEqual("negative_result",out["claim_type"])
            self.assertEqual("unclassified",out["provenance"]["_classification"]["previous"])
            (p/"source.txt").write_text("changed")
            self.assertEqual([],fabric.search("result"))

    def test_missing_restored_reason_does_not_reactivate_recall(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);source=root/"evidence.md";source.write_text("value = 5")
            fabric=MemoryFabric(root)
            row=fabric.propose_memory(title="observation",body="5",claim_type="verified_observation",provenance={"file_line":"evidence.md:L1"})
            fabric.decide_proposal(row["id"],action="approve")
            source.unlink()
            self.assertEqual(fabric.refresh_provenance_validity(),[row["id"]])
            stale=fabric.list_entries(review_state="stale")[0]
            self.assertIn("缺失",stale["staleReason"])
            source.write_text("value = 5")
            self.assertEqual(fabric.list_entries(review_state="stale")[0]["sourceStatus"],"restored")
            self.assertEqual(fabric.list_entries(review_state="approved"),[])

    def test_legacy_approval_opens_in_tray_and_retains_history_on_reject(self):
        import json
        from contextlib import closing
        from local_backend import Library
        with TemporaryDirectory() as folder:
            lib=Library(Path(folder),[]);proj=lib.create("legacy");root=Path(proj["workdir"])
            (root/"x.txt").write_text("evidence");key=proj["id"];chat=lib.new_chat(key)["id"]
            fabric=MemoryFabric(root)
            row=fabric.propose_memory(title="legacy observation",body="prior text",claim_type="verified_observation",provenance={"file_line":"x.txt:L1"})
            prior=fabric.decide_proposal(row["id"],action="approve",reviewer="historic-reviewer")
            with closing(fabric._connect()) as db,db:
                prov=dict(prior["provenance"]);prov.pop("_classification");db.execute("UPDATE memory_entries SET provenance=? WHERE id=?",(json.dumps(prov),row["id"]))
            index=root/".sciauto/memory/MEMORY.md"
            self.assertIn("legacy observation",index.read_text("utf8"))
            lab=lambda **a:lib.lab_resources(key,"r12-memory-proposal",dict(chat=chat,**a))
            opened=lab(action="list")
            self.assertEqual([],opened["approved"]);self.assertEqual(row["id"],opened["proposed"][0]["id"])
            self.assertNotIn("legacy observation",opened["memoryIndexMd"])
            self.assertFalse((fabric.topics_dir/"verified_observation.md").exists())
            rejected=lab(action="reject",proposalId=row["id"],expectedRevision=prior["revision"])["entry"]
            old=rejected["provenance"]["_reviewHistory"][-1]
            self.assertEqual(("approved","historic-reviewer","prior text",prior["revision"]),
                             (old["review_state"],old["reviewer"],old["body"],old["revision"]))
