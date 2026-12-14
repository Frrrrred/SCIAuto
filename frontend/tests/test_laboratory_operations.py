"""Project-backed checks for the local laboratory facade. No external providers."""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import unittest
from unittest.mock import Mock, patch

import local_laboratory as lab
from local_backend import Library


class LaboratoryOperations(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(root / "projects", [])
        project = self.lib.create("Laboratory")
        self.key = project["id"]
        self.root = Path(project["workdir"])
        self.chat = self.lib.new_chat(self.key)["id"]

    def call(self, op, **args):
        return self.lib.lab_resources(self.key, op, args)

    def plan(self):
        phase = dict(id="p1", title="整理索引", outputs=["index.md"])
        pkg = self.call("harness-init", taskId="notes", goal="生成文件索引", chat=self.chat, phases=[phase])["package"]
        return dict(taskId=pkg["taskId"], revision=pkg["revision"], digest=pkg["reviewDigest"])

    def test_invalid_requests_never_create_a_default_project(self):
        library = Mock()
        for op, args in [("unknown", {}), ("launch", {"resource":[]}), ("launch", {"resource":True}),
                         ("export-deliverable", []), ("export-deliverable", {"kind":"nonsense"})]:
            with self.subTest(op=op, args=args), self.assertRaises(ValueError):
                lab.operate(library, "", op, args)
        library.ensure_default_project.assert_not_called()

    def test_review_needs_the_explicit_revision_and_digest(self):
        review = self.plan()
        for op in ("harness-approve", "harness-revise"):
            for fields in ({"revision":None}, {"revision":True}, {"revision":1.0}, {"digest":None}):
                with self.subTest(op=op, fields=fields), self.assertRaises((ValueError,PermissionError)):
                    self.call(op, **(review | fields))
        with self.assertRaises(ValueError):
            self.call("harness-revise", **review, decision="approve")
        current, = self.call("harness-list")["packages"]
        self.assertFalse(current["approved"])
        self.assertEqual(current["reviewDigest"], review["digest"])

    def test_malformed_review_must_not_reach_the_approval_writer(self):
        review = self.plan()
        with patch("workbench.builtin_harness.approve_package") as publish:
            for change in ({"revision":True}, {"revision":0}, {"revision":1.0}, {"digest":5}, {"digest":""}):
                with self.subTest(change=change), self.assertRaises(PermissionError):
                    self.call("harness-approve", **(review | change))
            publish.assert_not_called()

    def test_approved_phase_is_bound_to_the_chat_and_stops_cleanly(self):
        review = self.plan()
        self.assertTrue(self.call("harness-approve", **review)["package"]["approved"])
        for fields in ({}, {"phaseId":"missing"}, {"phaseId":[]}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.call("harness-stop", **review, **fields)
        phase = dict(review, phaseId="p1")
        executing = self.call("harness-begin", **phase)["package"]["tasks"]["p1"]
        self.assertEqual(executing["writer"], self.chat)
        stopped = self.call("harness-stop", **phase, runId=executing["runId"], observation="等待输入")
        self.assertEqual(stopped["package"]["tasks"]["p1"]["status"], "blocked")

    def test_verification_requires_a_text_observation(self):
        review = self.plan()
        self.call("harness-approve", **review)
        phase = dict(review, phaseId="p1")
        executing = self.call("harness-begin", **phase)["package"]["tasks"]["p1"]
        phase["runId"] = executing["runId"]
        (self.root/"index.md").write_text("local document index", encoding="utf8")
        self.call("harness-submit", **phase)
        for note in (" ", True, {"a":"b"}):
            with self.subTest(note=note), self.assertRaises(ValueError):
                self.call("harness-verify", **phase, observation=note)
        verified = self.call("harness-verify", **phase, observation="列表与原文件匹配")
        self.assertEqual(verified["package"]["tasks"]["p1"]["status"], "verified")

    def test_malformed_phase_arrays_are_not_treated_as_individual_paths(self):
        for key in ("inputs", "outputs", "dependsOn"):
            phase = dict(id="p1", title="索引", outputs=["listing.md"])
            phase[key] = "index"
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.call("harness-init", taskId=key, goal="整理", phases=[phase])
        self.assertEqual(self.call("harness-list")["packages"], [])

    def test_no_run_request_can_silently_fall_back_to_project_export(self):
        for run in ("", " ", None, False, []):
            with self.subTest(run=run), self.assertRaises(ValueError):
                self.call("export-deliverable", kind="repro-bundle", runId=run, chat=self.chat)
        with self.assertRaisesRegex(ValueError, "已完成"):
            self.call("export-deliverable", kind="repro-bundle", runId="unknown", chat=self.chat)
        self.assertFalse((self.root/"releases").exists())
        snapshot = self.call("export-deliverable", kind="repro-bundle")
        self.assertEqual(snapshot["kind"],"project-snapshot")
        self.assertFalse(snapshot["scientificVerified"])
        self.assertTrue((self.root/snapshot["bundlePath"]).is_file())

    def test_run_receipts_are_validated_against_the_archive_and_active_chat(self):
        from workbench import research_contracts
        path = "releases/goal-record-evidence-v2.zip"
        (self.root/"note.md").write_text("index", encoding="utf8")
        receipt = research_contracts.export_evidence_bundle(
            self.root, path, run_record={"run":"record", "required":[
                {"path":"note.md","sha":hashlib.sha256(b"index").hexdigest()}]})
        args = dict(kind="repro-bundle", runId="record", chat=self.chat)
        state = {"id":"record", "status":"complete"}
        with patch("local_goal_store.rows",return_value=[state]):
            for invalid in (None, {"evidenceBundle":"invalid"}, {"evidenceBundle":dict(receipt,bundlePath="old")}):
                state["outputs"] = invalid
                with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError,"回执"):
                    self.call("export-deliverable", **args)
            state["outputs"] = {"evidenceBundle":receipt}
            result = self.call("export-deliverable", **args)
            self.assertEqual(result["runEvidenceDigest"],receipt["runEvidenceDigest"])
            self.assertEqual(result["kind"],"run-bundle")
            with self.assertRaisesRegex(ValueError,"回执"):
                self.call("export-deliverable", **args, runEvidenceDigest="stale")
            (self.root/path).write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError,"验证失败"):
                self.call("export-deliverable", **args)

    def test_selection_errors_never_trigger_manual_export(self):
        for item in ("file.md", {}, [], {"name":"x"}):
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.call("export-deliverable", kind="pptx", title="notes", slides=[{"title":"a"}], item=item)
        self.assertFalse((self.root/"releases").exists())

    def test_source_hash_matches_current_file_bytes(self):
        p = self.root/"note.md"
        p.write_bytes(b"Hello\r\n")
        item, = self.lib.members(self.key,"")["items"]
        res = self.call("export-deliverable", kind="bind-source", item=item)
        self.assertEqual(res["sha256"],hashlib.sha256(p.read_bytes()).hexdigest())
        p.write_bytes(b"Changed content")
        from workbench.project import Busy
        with self.assertRaises(Busy):
            self.call("export-deliverable", kind="bind-source", item=item)

    def test_model_lookup_failure_does_not_create_an_empty_chat(self):
        with patch.object(self.lib,"draft_models",side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError,"offline"):
                self.call("launch", resource="notes")
        self.assertEqual([c["id"] for c in self.lib.open(self.key)["chats"]],[self.chat])

    def test_launch_is_a_draft_only(self):
        with patch.object(self.lib,"draft_models",return_value={"recommended":None}):
            result = self.call("launch", resource="notes", title="索引", prompt="整理项目")
        self.assertEqual(result["draft"],"整理项目")
        self.assertEqual(self.lib.conversation(self.key,result["chat"])["messages"],[])
