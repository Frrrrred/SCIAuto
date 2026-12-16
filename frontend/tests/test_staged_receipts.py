"""Receipt and held-file checks for benign project attachment fixtures."""
import base64
import hashlib
import json
import zipfile
from types import SimpleNamespace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from local_backend import Library
import local_goals
import local_home


class StagedReceipts(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_BLIND_VAULT_DIR": str(root / "vault")}))
        self.home = root / "library"
        self.lib = Library(self.home, [])
        self.a = self.lib.create("first")["id"]
        self.b = self.lib.create("second")["id"]
        self.raw = b"receipt fixture\n"
        self.encoded = base64.b64encode(self.raw).decode()
        self.item = self.lib.stage_attachment(self.a, "sample.txt", self.encoded)["attachment"]

    def consume(self, value, key=None):
        with self.lib.selected(key or self.a) as (project, lease, _):
            return local_home.attachment(project, lease, self.lib.member_key, value)

    def test_process_exit_before_and_after_publication_reopens_one_receipt(self):
        import subprocess, sys
        code = """
import os, sys
from contextlib import contextmanager
from pathlib import Path
from local_backend import Library
from workbench import exclusive_files
original = exclusive_files.staging
@contextmanager
def interrupted(*args, **kwargs):
    with original(*args, **kwargs) as (fd, publish):
        def commit(*args):
            if sys.argv[4] == 'after':
                publish(*args)
            os._exit(73)
        yield fd, commit
exclusive_files.staging = interrupted
Library(Path(sys.argv[1]), []).stage_attachment(sys.argv[2],sys.argv[4]+'.bin',sys.argv[3])
"""
        for when in ("before","after"):
            run = subprocess.run([sys.executable,"-B","-c",code,str(self.home),self.a,self.encoded,when],
                                 cwd=Path(__file__).resolve().parents[1], timeout=20)
            self.assertEqual(73,run.returncode)
            lib = Library(self.home, [])
            renewed = lib.stage_attachment(self.a,when+".bin",self.encoded)["attachment"]
            with lib.selected(self.a) as (project,lease,_), project.transaction() as db:
                members = list((project.path/"uploads").glob("*-"+when+".bin"))
                self.assertEqual([self.raw], [p.read_bytes() for p in members])
                self.assertEqual(1,db.execute("SELECT count(*) FROM staged_attachment_receipts WHERE path=?",
                                              (renewed["stagedPath"],)).fetchone()[0])
                self.assertEqual(0,db.execute("SELECT count(*) FROM staged_attachment_pending").fetchone()[0])
            self.assertEqual(renewed["sha256"], self.consume(renewed)["sha256"])

    def test_restart_and_goal_use_the_same_verified_bytes(self):
        self.lib = Library(self.home, [])
        out = self.consume(self.item)
        self.assertEqual(out["sha256"], hashlib.sha256(self.raw).hexdigest())
        self.assertIn(self.raw.decode().strip(), out["text"])
        with self.lib.selected(self.a) as (project, lease, _):
            refs, _ = local_goals._agent_selections(project, lease, self.lib.member_key,
                                                    [dict(self.item, text="cached display only")], bound=True)
            self.assertEqual(refs, [{"path": self.item["stagedPath"], "sha": out["sha256"], "bytes": len(self.raw)}])
            self.assertEqual((project.path / out["stagedPath"]).read_bytes(), self.raw)

    def test_missing_digest_legacy_and_wrong_project_never_generate_summary(self):
        other = self.lib.stage_attachment(self.b, "sample.txt", self.encoded)["attachment"]
        cases = [(self.a, {k:v for k,v in self.item.items() if k != "sha256"}),
                 (self.a, {k:v for k,v in self.item.items() if k != "stagedReceipt"}),
                 (self.a, {k:v for k,v in self.item.items() if k != "stagedPath"}),
                 (self.b, dict(other, stagedReceipt=self.item.get("stagedReceipt")))]
        with patch.object(local_home, "_summarize_staged") as summary:
            for key, value in cases:
                with self.subTest(key=key, fields=list(value)), self.assertRaises(PermissionError):
                    self.consume(value, key)
            summary.assert_not_called()

    def test_goal_restart_private_receipt_and_same_content_replacement(self):
        from workbench import agent_tools, goal_plan, models, research_contracts, researchflow_evidence
        from local_goal_store import public
        endpoint = models.Endpoint(str(self.home / "fixture.exe"), "c" * 64, 15721)
        model = models.PublishedModel("agy-gemini--gemini-4-carbon-high", "Fixture")
        self.lib.manager = Mock()
        self.lib.manager.catalogue.return_value = models.Catalogue(endpoint, (1, 1), (model,))
        chat = self.lib.new_chat(self.a)["id"]
        version = self.lib.models(self.a, chat)["version"]
        self.lib.choose(self.a, chat, version, model.id)
        with self.lib.selected(self.a) as scope:
            local_goals.create(self.lib, scope, chat, "e"*32, "review input",
                               [self.item, {"researchAction": "review"}], model.id, version)
        self.lib = Library(self.home, [])
        with self.lib.selected(self.a) as (project, lease, _):
            with project.transaction() as db:
                state = json.loads(db.execute("SELECT state FROM research_goals WHERE id=?", ("e"*32,)).fetchone()[0])
            run = SimpleNamespace(project=project, lease=lease, chat=chat)
            reader = local_goals._staged_reader(run, state)
            rel = self.item["stagedPath"]
            private = self.item["stagedReceipt"]
            self.assertNotIn(private, json.dumps(goal_plan.model_body(state, model.id)))
            self.assertNotIn(private, json.dumps(public(state)))
            ref = researchflow_evidence.inspect_file(project.path, rel, preview=True, read_staged=reader)
            self.assertEqual(ref["preview"], self.raw.decode())
            self.assertNotIn(private, json.dumps(ref))
            ctx = agent_tools.ToolContext(project.path, chat, "job", lease=lease)
            ctx.read_staged = reader
            ctx.review_versions = {rel: self.item["sha256"]}
            with patch.object(research_contracts.parallel_subagents, "run_parallel_subagents", return_value={"results":[]}) as reviews:
                research_contracts._tool_specialist_review(ctx, {"specialists":["research-methods"]})
                self.assertEqual(reviews.call_args.args[1][0]["review_inputs"][0]["preview"], self.raw.decode())
                self.assertNotIn(private, json.dumps(reviews.call_args.args[1]))
            record = {"run":"fixture", "inputs":state["inputs"], "required":state["inputs"]}
            research_contracts.export_evidence_bundle(project.path, "release.zip", run_record=record, read_staged=reader)
            with zipfile.ZipFile(project.path/"release.zip") as archive:
                self.assertEqual(archive.read("workspace/"+rel), self.raw)
                self.assertNotIn(private.encode(), archive.read("manifest.json"))
            target = project.path / rel
            displaced = target.with_suffix(".old")
            target.rename(displaced)
            target.write_bytes(self.raw)
            with patch.object(research_contracts.parallel_subagents, "run_parallel_subagents") as dispatch:
                with self.assertRaises(PermissionError):
                    research_contracts._tool_specialist_review(ctx, {"specialists":["research-methods"]})
                dispatch.assert_not_called()
            with self.assertRaises(PermissionError):
                agent_tools._tool_read_file(ctx, {"path":rel})
            with self.assertRaises(PermissionError):
                research_contracts.export_evidence_bundle(project.path, "invalid.zip", run_record=record, read_staged=reader)
            self.assertFalse((project.path / "invalid.zip").exists())
            with self.assertRaises(PermissionError):
                local_goals._staged_reader(run, {"inputs":state["inputs"]})

    def test_valid_host_edit_requires_an_unbroken_scoped_change_record(self):
        from workbench import agent_tools
        revised = b"revised fixture"
        chat = self.lib.new_chat(self.a)["id"]
        with self.lib.selected(self.a) as (project, lease, _):
            target = project.path / self.item["stagedPath"]
            target.write_bytes(revised)
            ctx = agent_tools.ToolContext(project.path, chat, "job", lease=lease)
            change = agent_tools._record_file_change(ctx, self.item["stagedPath"], target, self.raw, revised)
            with project.transaction(write=True) as db:
                agent_tools.apply_artifacts(db, chat, "job", lease, file_changes=ctx.file_changes)
            edge = {"old":change["oldsha"], "new":change["newsha"], "change":change["id"]}
            with self.assertRaises(PermissionError):
                self.consume(self.item)
            self.assertEqual(local_home.staged_bytes(project, lease, self.item, chat=chat, changes=[edge]), revised)
            for invalid in (dict(edge, change="unregistered"), dict(edge, old="0"*64)):
                with self.assertRaises(PermissionError):
                    local_home.staged_bytes(project, lease, self.item, chat=chat, changes=[invalid])

    def test_failed_stage_leaves_no_consumable_receipt_and_repeat_reuses_file(self):
        second = self.lib.stage_attachment(self.a, "sample.txt", self.encoded)["attachment"]
        self.assertEqual(second["stagedPath"], self.item["stagedPath"])
        with patch.object(local_home, "_summarize_staged", side_effect=ValueError("preview failure")), self.assertRaises(ValueError):
            self.lib.stage_attachment(self.a, "failed.txt", self.encoded)
        with self.lib.selected(self.a) as (project, lease, _), project.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM staged_attachment_receipts WHERE path LIKE '%-failed.txt'").fetchone()[0], 0)
            self.assertFalse(list((project.path / "uploads").glob("*-failed.txt")))

    def test_external_directory_is_rejected_before_opening_its_file(self):
        with self.lib.selected(self.a) as (project, lease, _):
            folder = project.path / "uploads"
            external = self.home.parent / "outside"
            external.mkdir()
            (external / self.item["stagedPath"].split("/")[-1]).write_bytes(b"outside fixture")
            folder.rename(project.path / "original-uploads")
            folder.symlink_to(external, target_is_directory=True)
            with patch.object(local_home, "_read_staged_member") as read, patch.object(local_home, "_summarize_staged") as summary:
                with self.assertRaises((OSError, ValueError)):
                    local_home.prepare_turn(project, lease, self.lib.member_key, "read", None, [self.item])
                read.assert_not_called()
                summary.assert_not_called()

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFO")
    def test_special_member_denied_without_opening_a_byte_stream(self):
        with self.lib.selected(self.a) as (project, lease, _):
            target = project.path / self.item["stagedPath"]
            target.unlink()
            os.mkfifo(target)
            with patch.object(os, "fdopen") as stream, self.assertRaises(PermissionError):
                self.consume(self.item)
            stream.assert_not_called()

    def test_changed_content_and_linked_member_never_reach_summary(self):
        with self.lib.selected(self.a) as (project, lease, _):
            target = project.path / self.item["stagedPath"]
            target.write_bytes(b"changed fixture\n")
            with self.assertRaises(PermissionError):
                self.consume(self.item)
            target.write_bytes(self.raw)
            sentinel = self.home.parent / "sentinel.txt"
            os.link(target, sentinel)
            with patch.object(os, "fdopen", wraps=os.fdopen) as read, patch.object(local_home, "_summarize_staged") as summary:
                with self.assertRaises(PermissionError):
                    self.consume(self.item)
                read.assert_not_called()
                summary.assert_not_called()

    def test_directory_link_and_revocation_stop_before_read(self):
        with self.lib.selected(self.a) as (project, lease, _):
            folder = project.path / "uploads"
            renamed = project.path / "held-uploads"
            folder.rename(renamed)
            try:
                folder.symlink_to(renamed, target_is_directory=True)
                with patch.object(local_home, "_summarize_staged") as summary, self.assertRaises((OSError, ValueError)):
                    self.consume(self.item)
                summary.assert_not_called()
            finally:
                if folder.is_symlink():
                    folder.unlink()
                renamed.rename(folder)
            with project.transaction(write=True) as db:
                db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?", (lease.sid,))
            with self.assertRaises(PermissionError):
                local_home.attachment(project, lease, self.lib.member_key, self.item)
