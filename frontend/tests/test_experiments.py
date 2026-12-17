"""Experiment versions through the desktop HTTP boundary and the local DAG executor."""
import json
import sqlite3
import sys
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_local_http, test_workflow_delivery
from workbench import dag_executor as dag, runtime_paths
from workbench.tests.test_experiment_snapshot import seed_workflow


class History(TestCase):
    request = test_local_http.DesktopHTTPTests.request

    def setUp(self):
        test_local_http.DesktopHTTPTests.setUp(self)
        self.enterContext(patch.object(runtime_paths, "execution_python", return_value=sys.executable))
        self.lib = self.server.library
        project = self.lib.create("合成 实验")
        self.pid = project["id"]
        self.root = Path(project["workdir"])
        self.chat = self.lib.new_chat(self.pid)["id"]

    def call(self, op, *, status=200, **kwargs):
        body = dict(action="workflow-experiment-"+op, chat=self.chat)
        body.update(kwargs)
        code, reply = self.request("POST", "/local/lab-resources",
                                   dict(project=self.pid, op="r18-front", args=body))
        self.assertEqual(code, status, reply)
        if status == 200:
            self.assertIs(reply["ok"], True)
        return reply

    def seed(self, workflow="example", **extra):
        with self.lib.lane_reader(self.pid) as (project, lease, _):
            state = seed_workflow(project, lease, workflow=workflow, chat=self.chat, **extra)
            dag.save_workflow_state(project.path, state)
            return dict(workflowId=workflow, workflowRevision=dag.workflow_revision(state))

    def test_browse_is_read_only_and_closed_to_unexpected_arguments(self):
        self.assertEqual(self.call("list"), dict(ok=True, offset=0, limit=20, items=[], total=0))
        self.call("list", offset=True, status=422)
        self.call("record", workflowId="../x", workflowRevision="a"*64, status=422)
        self.call("record", **self.seed(), label="x"*81, status=422)
        self.call("check", versionId="not-id", status=422)
        self.call("compare", leftId="1"*64, rightId="1"*64, status=422)
        self.call("fork", versionId="f"*64, intent="a"*32, executeNow=True, status=422)
        self.call("reuse", versionId="f"*64, status=404)
        with self.lib.lane_reader(self.pid) as (project, _, _), project.transaction() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='experiment_versions'").fetchone())

    def test_record_compare_reference_fork_and_recheck_after_input_change(self):
        one = self.seed()
        row = self.call("record", label="  基线  ", **one)["item"]
        self.assertEqual(row["label"], "基线")
        version = row["id"]
        self.assertTrue(self.call("record", **one)["existing"])
        self.assertEqual(self.call("list")["items"], [row])
        self.assertTrue(self.call("check", versionId=version)["current"]["reusable"])
        reference = self.call("reuse", versionId=version)
        for value in [version, one["workflowRevision"], "metrics.json", reference["outputs"][0]["sha256"]]:
            self.assertIn(value, reference["reference"])
        intent = dict(versionId=version, intent="a"*32)
        draft = self.call("fork", **intent)
        self.assertEqual((draft["status"], draft["intent"], draft["versionId"]), ("ready","a"*32,version))
        self.assertTrue(self.call("fork", **intent)["replayed"])
        other = self.call("record", **self.seed("repeat"))["item"]
        self.assertEqual(other["duplicateOf"], version)
        pair = dict(leftId=version, rightId=other["id"])
        self.assertTrue(self.call("compare", **pair)["duplicate"])
        (self.root/"data.json").write_bytes(b"changed")
        result = self.call("compare", **pair)
        self.assertFalse(result["left"]["reusable"])
        self.assertEqual(result["right"]["status"], "changed")
        self.call("reuse", versionId=version, status=409)
        self.call("fork", versionId=version, intent="b"*32, status=409)
        self.assertEqual(self.call("list")["items"][1], row)
        check = self.call("check", versionId=version)
        self.assertIn("calculate", check["current"]["changedNodes"])
        self.assertTrue(check["metrics"])
        self.assertNotIn("private", json.dumps(check))

    def test_stale_revision_and_cross_chat_access(self):
        spec = self.seed()
        self.call("record", workflowId="example", workflowRevision="0"*64, status=409)
        row = self.call("record", **spec)["item"]
        second = self.lib.new_chat(self.pid)["id"]
        self.assertEqual(self.call("list", chat=second)["total"], 0)
        self.call("check", chat=second, versionId=row["id"], status=404)
        self.call("record", chat=second, **spec, status=409)
        (self.root/".sciauto/workflows/example.json").unlink()
        current = self.call("check", versionId=row["id"])["current"]
        self.assertFalse(current["reusable"])
        self.call("reuse", versionId=row["id"], status=409)

    def lock_output(self):
        with closing(sqlite3.connect(self.root/".sciauto/provenance.sqlite3")) as db:
            db.execute("CREATE TABLE IF NOT EXISTS blind_locks(path TEXT PRIMARY KEY, locked INTEGER)")
            db.execute("INSERT INTO blind_locks(path,locked) VALUES('metrics.json',1)")
            db.commit()

    def test_blind_lock_hides_even_archived_measurements_without_the_source(self):
        first = self.call("record", **self.seed())["item"]["id"]
        last = self.call("record", **self.seed("second"))["item"]["id"]
        (self.root/".sciauto/workflows/example.json").unlink()
        self.lock_output()
        for op, args in [("check", dict(versionId=first)), ("list", {}),
                         ("compare", dict(leftId=first, rightId=last)), ("reuse", dict(versionId=last))]:
            with self.subTest(op=op):
                denied = self.call(op, status=403, **args)
                self.assertNotIn("accuracy", json.dumps(denied))

    def test_lock_during_check_prevents_publishing_the_result(self):
        from workbench import experiment_snapshot
        version = self.call("record", **self.seed())["item"]["id"]
        capture = experiment_snapshot.capture

        def locked(*args):
            result = capture(*args)
            self.lock_output()
            return result

        with patch.object(experiment_snapshot, "capture", side_effect=locked):
            self.call("reuse", versionId=version, status=403)

    def test_file_replaced_after_waiting_for_writer_prevents_a_new_draft(self):
        import local_experiment_fork as drafts
        version = self.call("record", **self.seed())["item"]["id"]
        check_slots = drafts._check_slots

        def change_after_check(project, draft):
            check_slots(project, draft)
            (self.root/"metrics.json").write_bytes(b"changed after waiting")

        with patch.object(drafts, "_check_slots", side_effect=change_after_check):
            self.call("fork", versionId=version, intent="b"*32, status=409)
        self.assertFalse((self.root/".sciauto/workflows"/("wf_"+"b"*32+".json")).exists())

    def test_replacement_during_record_prevents_publishing_verified_history(self):
        from workbench import experiment_snapshot
        spec = self.seed()
        capture = experiment_snapshot.capture

        def after_read(*args, **kwargs):
            result = capture(*args, **kwargs)
            self.assertTrue(result["reusable"])
            (self.root/"metrics.json").write_bytes(b"changed before insertion")
            return result

        with patch.object(experiment_snapshot, "capture", side_effect=after_read):
            self.call("record", status=409, **spec)
        self.assertEqual(self.call("list")["total"], 0)

    def test_evidence_recovery_is_a_new_observation_with_immutable_history(self):
        spec = self.seed()
        with patch("workbench.experiment_comparison.collect_metrics", return_value=[dict(issue="invalid",node="calculate")]):
            first = self.call("record", **spec)["item"]
        self.assertFalse(self.call("check", versionId=first["id"])["current"]["reusable"])
        second = self.call("record", **spec)["item"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertTrue(self.call("check", versionId=second["id"])["current"]["reusable"])
        (self.root/"data.json").write_bytes(b"different")
        changed = self.call("record", **spec)["item"]
        self.assertEqual(changed["status"], "changed")
        self.assertEqual(self.call("list")["items"], [changed, second, first])

    def test_safe_mode_allows_read_but_not_capture_or_fork(self):
        spec = self.seed()
        version = self.call("record", **spec)["item"]["id"]
        with patch.object(self.lib, "safe_mode", True, create=True):
            self.assertEqual(self.call("list")["total"], 1)
            self.call("record", **spec, status=403)
            self.call("fork", versionId=version, intent="a"*32, status=403)

    def test_reject_sensitive_identifiers_and_untrusted_fields(self):
        secret_shape = "ghp_"+"x"*28
        spec = self.seed()
        self.call("record", **spec, label=secret_shape, status=422)
        self.call("record", workflowId=secret_shape, workflowRevision="b"*64, status=422)
        self.call("record", **spec, label="two\nlines", status=422)
        self.call("check", versionId="a"*64, chat="", status=422)
        self.call("list", offset=-1, status=422)
        self.call("list", offset=2**31, status=422)
        self.call("list", offset="20", status=422)
        self.assertEqual(self.call("list")["total"], 0)

    def test_pagination_scope_and_label_replay(self):
        spec = self.seed()
        row = self.call("record", label="原始", **spec)["item"]
        self.assertEqual(self.call("record", label="重命名", **spec)["item"], row)
        self.call("record", **self.seed("other"))
        self.assertEqual(self.call("list", offset=1)["items"], [row])
        self.assertFalse(self.call("list", offset=2)["items"])
        with self.lib.lane_reader(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?", (lease.sid,))
        self.assertEqual(self.call("list")["total"], 0)
        self.call("check", versionId=row["id"], status=404)

    def test_parallel_capture_is_immutable_and_corruption_fails_closed(self):
        spec = self.seed()
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: self.call("record", **spec), range(2)))
        self.assertEqual(sorted(r["existing"] for r in replies), [False, True])
        self.assertEqual(replies[0]["item"], replies[1]["item"])
        with self.lib.lane_reader(self.pid) as (project, _, _), project.transaction(write=True) as db:
            db.execute("UPDATE experiment_versions SET body='{}'")
        self.call("check", versionId=replies[0]["item"]["id"], status=409)
        self.call("list", status=409)


class LiveAnalysis(TestCase):
    setUp = test_workflow_delivery.Delivery.setUp
    rpc = test_workflow_delivery.Delivery.rpc
    run_analysis = test_workflow_delivery.Delivery.run_analysis

    def test_copied_reference_distinguishes_direct_writes_from_computation(self):
        from local_experiments import _reference
        nodes = [dict(id="calculate", tool="sciauto_run_python", outputs={"means.csv": "a"*64}),
                 dict(id="note", tool="sciauto_write_file", outputs={"note.md": "b"*64})]
        snapshot = dict(workflowId="series", workflowRevision="d"*64, nodes=nodes)
        reply = _reference(dict(id="c"*64, snapshot=snapshot))
        self.assertIn('计算输出 calculate · "means.csv"', reply["reference"])
        self.assertIn('辅助写入 note · "note.md"', reply["reference"])
        self.assertEqual([o["path"] for o in reply["outputs"]], ["means.csv","note.md"])

    def experiment(self, op, **data):
        return self.lib.lab_resources(self.pid, "r18-front",
                                      dict(action="workflow-experiment-"+op, chat=self.chat, **data))

    def test_approved_local_python_analysis_reopens_with_a_bound_reference(self):
        self.assertEqual(self.run_analysis()["status"], "complete")
        source = dag.load_workflow_state(self.root, "series", include_relay=False)
        args = dict(workflowId="series", workflowRevision=dag.workflow_revision(source))
        row = self.experiment("record", **args)["item"]
        self.assertTrue(row["reusable"], row)
        self.lib = test_workflow_delivery.Library(self.home/"projects", [])
        self.assertEqual(self.experiment("list")["items"], [row])
        reply = self.experiment("reuse", versionId=row["id"])
        self.assertIn("means.csv", reply["reference"])
        self.assertEqual(self.output.read_bytes(), b"x,y\n1,3\n2,5\n3,7\n")
        self.output.write_bytes(b"unrelated")
        self.assertFalse(self.experiment("check", versionId=row["id"])["current"]["reusable"])
        self.assertEqual(dag.load_workflow_state(self.root, "series", include_relay=False), source)
