"""Offline human review, durable originals, conflict detection and recovery."""
import base64
import hashlib
import io
from unittest import TestCase
from unittest.mock import patch
import zipfile

from frontend.tests import test_selective_recompute as flow
from local_backend import Library
from sciauto.contracts import DomainError


def edit_after_read(case, read):
    def changed(*args, **kwargs):
        reply = read(*args, **kwargs)
        state = flow.dag.load_workflow_state(case.root, "series", include_relay=False)
        state["tasks"]["means"]["label"] = "edited during review"
        flow.dag.save_workflow_state(case.root, state)
        return reply
    return changed


class Versions(TestCase):
    setUp = flow.Selective.setUp
    rpc = flow.Selective.rpc
    prepare = flow.Selective.prepare
    two_scripts = flow.Selective.two_scripts
    preview = flow.Selective.preview
    approve = flow.Selective.approve
    plot = flow.Selective.plot
    save = flow.Selective.save

    def call(self, op, **args):
        return self.rpc("workflow-recompute-" + op, workflowRevision=self.revision, **args)

    def review(self, key, intent="adopt"):
        return self.call("change-preview", intent=intent, sourceId=key)["change"]

    def apply(self, plan, **extra):
        approval = dict(reviewId=plan["reviewId"], paths=[r["path"] for r in plan["files"]])
        approval.update(extra)
        return self.call("change", intent=plan["intent"], sourceId=plan["sourceId"], approval=approval)["version"]

    def sample(self):
        self.prepare()
        return self.approve(self.preview())["id"]

    def versions(self):
        return self.call("versions")["versions"]

    def test_edited_workflow_blocks_results_timeline_and_backup_before_delivery(self):
        import local_result_versions as records
        import local_workflow_recompute as comparisons
        key = self.sample()
        version = self.apply(self.review(key))["id"]
        for action, args, module, name in (
            ("result", dict(resultId=key, download=True), comparisons, "_verified_comparison"),
            ("versions", {}, records, "include_reviews"),
            ("backup", dict(versionId=version), records, "export"),
        ):
            with self.subTest(action=action):
                self.checkpoint.write_bytes(self.original)
                with patch.object(module, name, edit_after_read(self, getattr(module, name))):
                    with self.assertRaisesRegex(DomainError, "流程版本"):
                        self.call(action, **args)
                self.assertNotEqual(self.checkpoint.read_bytes(), self.original)
        # After a deliberate refresh, historical evidence remains readable in the original chat.
        fresh = flow.dag.load_workflow_state(self.root, "series", include_relay=False)
        self.revision = flow.dag.workflow_revision(fresh)
        with patch.object(flow.dag, "relay_memberships", return_value={"series":"other-chat"}):
            self.assertEqual(self.versions()[0]["id"], version)
            self.assertEqual(self.call("backup", versionId=version)["versionId"], version)

    def test_version_source_is_bound_to_original_comparison_after_another_run(self):
        first = self.sample()
        version = self.apply(self.review(first))
        before = self.src.read_bytes()
        self.src.write_bytes(before.replace(b"3,12",b"3,14"))
        second = self.approve(self.preview())
        self.lib = Library(self.home/"projects",[])
        args = dict(versionId=version["id"],resultId=first)
        reply = self.call("result",**args)
        source = reply["source"]
        self.assertEqual(source["versionId"],version["id"])
        self.assertEqual(source["resultId"],first)
        self.assertEqual(source["inputs"],{"series.csv":hashlib.sha256(before).hexdigest()})
        self.assertEqual(source["steps"][0]["id"],"means")
        self.assertEqual(source["steps"][0]["codeSha256"],hashlib.sha256(flow.base.CODE.encode()).hexdigest())
        self.assertEqual(source["steps"][0]["transport"],"host")
        self.assertNotIn("launcherStamp",str(source))
        self.assertEqual(self.rpc()["lastRecompute"]["id"],second["id"])
        self.assertEqual(self.output.read_bytes(),flow.NEW)
        for invalid in (dict(resultId=second["id"]),dict(resultId=[]),dict(versionId="7"*32),dict(versionId=None)):
            with self.subTest(invalid=invalid), self.assertRaises(DomainError):
                self.call("result",**(args|invalid))
        restored = self.apply(self.review(version["id"],"restore"))
        with self.assertRaises(DomainError):
            self.call("result",resultId=first,versionId=restored["id"],download=True)
        self.assertEqual(self.call("result",**args)["source"],source)

    def test_version_source_refuses_misattributed_execution_and_reads_legacy_archives(self):
        import local_workflow_recompute as recompute
        key = self.sample()
        version = self.apply(self.review(key))
        verified = recompute._verified_comparison
        def read(executions):
            def records(*args,**kwargs):
                result, manifest = verified(*args,**kwargs)
                if executions is None:
                    manifest.pop("executions")
                else:
                    manifest["executions"] = executions
                return result, manifest
            with patch.object(recompute,"_verified_comparison",side_effect=records):
                return self.call("result",versionId=version["id"],resultId=key)["source"]
        self.assertNotIn("version",read(None)["steps"][0])
        row = dict(node="means",transport="host",version="3.11.16")
        for wrong in ([row,row], [dict(row,node="verify")], [dict(row,node="absent")]):
            with self.subTest(wrong=wrong), self.assertRaises(DomainError):
                read(wrong)

    def test_explicit_adoption_then_restore_and_undo_restore_across_reopen(self):
        self.prepare()
        image = self.plot()
        self.save(image)
        key = self.approve(self.preview())["id"]
        plan = self.review(key)
        self.assertEqual(plan["updates"]["manuscripts"][0]["attachments"][0]["name"], "chart.svg")
        self.assertEqual(plan["files"][0]["beforeSha256"], hashlib.sha256(flow.OLD).hexdigest())
        self.assertEqual(self.versions(), [])
        with self.assertRaises(DomainError):
            self.call("change", intent="adopt", sourceId=key)
        with self.assertRaises(DomainError):
            self.apply(plan, paths=[])
        self.assertEqual(self.output.read_bytes(), flow.OLD)
        plan = self.review(key)
        done = self.apply(plan)
        self.assertEqual(done["status"], "done")
        self.assertEqual(self.output.read_bytes(), flow.NEW)
        with self.assertRaises(DomainError):
            self.apply(plan)
        self.lib = Library(self.home / "projects", [])
        self.assertEqual(self.versions(), [done])
        self.assertEqual(self.rpc()["lastVersion"]["id"], done["id"])
        data = self.call("backup", versionId=done["id"])
        raw = base64.b64decode(data["base64"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(), data["sha256"])
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            self.assertEqual(archive.read("before/means.csv"), flow.OLD)
        self.src.write_bytes(flow.UPDATED + b"4,9\n")
        restore = self.review(done["id"], "restore")
        self.assertEqual(self.output.read_bytes(), flow.NEW)
        undo = self.apply(restore)
        self.assertEqual(self.output.read_bytes(), flow.OLD)
        self.apply(self.review(undo["id"], "restore"))
        self.assertEqual(self.output.read_bytes(), flow.NEW)
        self.assertEqual(len(self.versions()), 3)
        self.assertEqual(self.src.read_bytes(), flow.UPDATED + b"4,9\n")
        self.assertEqual(self.checkpoint.read_bytes(), self.original)
        self.assertEqual(self.rpc()["evidence"]["status"], "changed")
        self.assertEqual(self.lib.vector_image(self.pid, image["id"])["svg"], image["svg"])
        self.assertEqual(self.lib.research_desk(self.pid, self.chat, "typ")["rev"], 1)

    def test_stale_inputs_baseline_and_late_manual_changes_never_overwritten(self):
        key = self.sample()
        plan = self.review(key)
        self.src.write_bytes(flow.UPDATED + b"4,9\n")
        with self.assertRaises(DomainError):
            self.apply(plan)
        with self.assertRaises(DomainError):
            self.review(key)
        self.src.write_bytes(flow.UPDATED)
        self.output.write_bytes(b"manual")
        with self.assertRaises(DomainError):
            self.review(key)
        self.assertEqual(self.versions(), [])
        self.output.write_bytes(flow.OLD)
        original = self.apply(self.review(key))
        restore = self.review(original["id"], "restore")
        self.output.write_bytes(b"later")
        with self.assertRaises(DomainError):
            self.apply(restore)
        with self.assertRaises(DomainError):
            self.review(original["id"], "restore")
        self.assertEqual(self.output.read_bytes(), b"later")

    def test_backup_integrity_and_independence_from_comparison(self):
        key = self.sample()
        done = self.apply(self.review(key))
        with self.lib.selected(self.pid) as (project, _, _):
            with project.transaction(write=True) as db:
                db.execute("UPDATE workflow_comparisons SET bundle=x'00'")
        self.assertEqual(self.review(done["id"], "restore")["intent"], "restore")
        with self.lib.selected(self.pid) as (project, _, _):
            with project.transaction(write=True) as db:
                db.execute("UPDATE workflow_originals SET content=x'00'")
        with self.assertRaises(DomainError):
            self.review(done["id"], "restore")
        with self.assertRaises(DomainError):
            self.call("backup", versionId=done["id"])
        self.assertEqual(self.output.read_bytes(), flow.NEW)

    def both(self):
        self.two_scripts(dict(id="sum", tool="sciauto_run_python", after=["means"], inputs=["means.csv"],
                         outputs=["total.txt"], args=dict(checkpoint_id="total", use_docker=False,
                         code="import csv\nrows=csv.DictReader(open('means.csv'))\n"
                              "open('total.txt','w').write(str(sum(int(row['y']) for row in rows)))")))
        return self.review(self.approve(self.preview())["id"])

    def test_second_write_failure_rolls_back_first_file_with_persisted_backup(self):
        plan = self.both()
        import local_file_changes
        real = local_file_changes.write_checked
        def fail(fd, before, after):
            if after == b"17":
                raise OSError("disk")
            return real(fd, before, after)
        with patch.object(local_file_changes, "write_checked", fail), self.assertRaises(DomainError):
            self.apply(plan)
        self.assertEqual(self.output.read_bytes(), flow.OLD)
        self.assertEqual((self.root / "total.txt").read_bytes(), b"15")
        self.assertEqual(self.versions()[0]["status"], "rolledBack")
        self.apply(self.review(plan["sourceId"]))
        self.assertEqual((self.root / "total.txt").read_bytes(), b"17")
        failed = self.versions()[-1]
        with self.assertRaises(DomainError):
            self.review(failed["id"], "restore")

    def other_pending(self, plan, path, chat):
        """Another flow committed its backup but has not yet touched its output."""
        import local_result_versions as records
        from workbench import rule_files
        data = (self.root / path).read_bytes()
        row = dict(plan["files"][0], path=path, fileKey=rule_files.identity((self.root/path).stat()),
                   beforeBytes=len(data), beforeSha256=records.sha(data))
        with self.lib.selected(self.pid) as (project, _, _), project.transaction(write=True) as db:
            return records.stage(db, (chat, "other", "a"*64), dict(plan, files=[row]), {path:data})

    def test_another_flows_interrupted_write_blocks_shared_reads_and_late_confirmation(self):
        plan = self.review(self.sample())
        other = self.lib.new_chat(self.pid)["id"]
        self.other_pending(plan, "series.csv", other)
        with self.assertRaisesRegex(DomainError, "恢复") as error:
            self.preview()
        self.assertNotIn(other, str(error.exception))
        with self.assertRaisesRegex(DomainError, "恢复"):
            self.apply(plan)
        self.assertEqual(self.output.read_bytes(), flow.OLD)
        self.assertEqual(self.versions(), [])

    def test_pending_input_after_calculation_blocks_publication_and_figure_adoption(self):
        import local_workflow_recompute as recompute
        plan = self.review(self.sample())
        prior = self.apply(plan)
        self.src.write_bytes(flow.UPDATED.replace(b"3,12", b"3,14"))
        compare = recompute._comparison
        def interrupt(*args):
            result = compare(*args)
            self.other_pending(plan, "series.csv", self.chat)
            return result
        with patch.object(recompute, "_comparison", interrupt), self.assertRaisesRegex(DomainError, "恢复"):
            self.approve(self.preview())
        self.assertEqual(self.rpc()["lastRecompute"]["id"], plan["sourceId"])
        self.src.write_bytes(flow.UPDATED)
        with self.assertRaisesRegex(DomainError, "恢复"):
            self.call("publication", versionId=prior["id"])
        self.assertEqual(self.output.read_bytes(), flow.NEW)

    def test_overlapping_writes_are_blocked_but_unrelated_pending_files_are_independent(self):
        plan = self.review(self.sample())
        (self.root/"independent.csv").write_bytes(b"x,y\n3,4\n")
        self.other_pending(plan, "independent.csv", self.chat)
        saved = self.apply(plan)
        restore = self.review(saved["id"], "restore")
        self.other_pending(restore, "means.csv", self.chat)
        with self.assertRaisesRegex(DomainError, "恢复"):
            self.apply(restore)
        self.assertEqual(self.output.read_bytes(), flow.NEW)
        self.assertEqual(self.versions(), [saved])

    def test_interrupted_batch_reopens_as_pending_and_needs_confirmed_recovery(self):
        plan = self.both()
        import local_file_changes
        real = local_file_changes.write_checked
        def stop(fd, before, after):
            if after == b"17":
                raise SystemExit
            return real(fd, before, after)
        with patch.object(local_file_changes, "write_checked", stop), self.assertRaises(SystemExit):
            self.apply(plan)
        self.lib = Library(self.home / "projects", [])
        current, = self.versions()
        self.assertEqual(current["status"], "pending")
        from workbench.project import Busy
        import local_navigation
        with self.lib.selected(self.pid) as (project, lease, _):
            # This guard must stop before the chat or any original can be removed.
            with self.assertRaises(Busy):
                with project.transaction() as db:
                    local_navigation.check_pending_versions(db, self.chat)
        self.assertEqual(self.output.read_bytes(), flow.NEW)
        with self.assertRaises(DomainError):
            self.review(plan["sourceId"])
        with self.assertRaisesRegex(PermissionError, "恢复"):
            with flow.dag.workflow_lock(self.root, "series"):
                self.fail("mixed state is unsafe to re-run or edit")
        recovery = self.review(current["id"], "restore")
        self.assertTrue(recovery["recovery"])
        self.apply(recovery)
        self.assertEqual(self.output.read_bytes(), flow.OLD)
        self.assertEqual((self.root / "total.txt").read_bytes(), b"15")
        self.assertEqual(self.versions()[0]["status"], "recovered")
        with flow.dag.workflow_lock(self.root, "series"):
            self.assertEqual(self.output.read_bytes(), flow.OLD)

    def test_external_change_between_backup_and_first_open_does_not_strand_a_pending_write(self):
        import local_result_versions as records
        key = self.sample()
        plan = self.review(key)
        real = records._locked
        def edit(*a):
            self.output.write_bytes(b"manual")
            return real(*a)
        with patch.object(records, "_locked", edit), self.assertRaises(DomainError):
            self.apply(plan)
        self.assertEqual(self.versions()[0]["status"], "conflict")
        self.assertEqual(self.output.read_bytes(), b"manual")
        key = self.approve(self.preview())["id"]
        self.apply(self.review(key))
        self.assertEqual(self.output.read_bytes(), flow.NEW)

    def test_version_read_crosses_checkpoint_only_inside_the_same_chat_and_workflow(self):
        import local_result_versions as records
        done = self.apply(self.review(self.sample()))
        with self.lib.selected(self.pid) as (project, _, _), project.transaction() as db:
            scope = (self.chat, "series", "f"*64)
            self.assertEqual(records.timeline(db, scope)[0]["id"], done["id"])
            self.assertEqual(records.timeline(db, ("another", *scope[1:])), [])
            self.assertEqual(records.timeline(db, (self.chat, "other", scope[2])), [])
            self.assertEqual(records.export(db, scope, done["id"])["versionId"], done["id"])
            with self.assertRaises(DomainError):
                records.originals(db, scope, done["id"])
            with self.assertRaises(DomainError):
                records.export(db, ("another", *scope[1:]), done["id"])

    def test_recovery_budget_handles_a_large_then_small_output_and_unchanged_member(self):
        import local_result_adoption as adoption
        first, second = b"1", b"2"*8
        (self.root / "a.csv").write_bytes(second)
        (self.root / "b.csv").write_bytes(second)
        target = {"a.csv":first, "b.csv":second}
        with self.lib.selected(self.pid) as (project, _, _):
            before = {p:(adoption._live(project,p,9)[0],hashlib.sha256(data).hexdigest())
                      for p,data in target.items()}
            pending = {p:hashlib.sha256(data).hexdigest() for p,data in zip(target,(second,first))}
            with patch.object(adoption.runs,"MAX_BYTES",9):
                rows, contents, _ = adoption._files(project,target,before,pending)
                self.assertEqual(len(rows),2)
                self.assertEqual(contents["a.csv"],second)
            before["a.csv"] = before["a.csv"][0],pending["a.csv"]
            rows, contents, _ = adoption._files(project,target,before,{})
            self.assertEqual(len(rows),2)

    def test_review_binds_live_figure_head_and_rejects_a_changed_approval_scope(self):
        self.prepare()
        image = self.plot()
        key = self.approve(self.preview())["id"]
        plan = self.review(key)
        self.lib.save_vector(self.pid, image["id"], image["version"], image["svg"].replace("#2563a5","red"))
        with self.assertRaises(DomainError):
            self.apply(plan)
        self.assertEqual(self.review(key)["updates"]["figures"][0]["status"], "conflict")
        self.assertEqual(self.output.read_bytes(), flow.OLD)
        self.assertEqual(self.versions(), [])

    def test_protections_cover_raw_control_and_persistence_targets(self):
        import local_result_versions as records
        with self.lib.selected(self.pid) as (project, _, _):
            for name in ("raw/x.csv","DATA/Raw/y.tsv",".sciauto/a.csv","run.py",".git/config.txt","venv/x.csv"):
                with self.assertRaises((ValueError, DomainError),msg=name):
                    records.allowed(project,name)
            records.allowed(project, "analysis/means.csv")
