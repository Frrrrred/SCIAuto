"""C5.3: immutable local experiment evidence across DAG versions and sessions."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from frontend import local_experiment_store as store
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag, dag_receipts, experiment_snapshot, goal_plan, runtime_paths
from workbench.project import Project
from workbench.tests.test_experiment_snapshot import seed_workflow


def _writer(path, **extra):
    return dict(id="write", tool="sciauto_write_file", args=dict(path=path, content="replacement"), **extra)


class Protection(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.project = self.enterContext(Project.create(base / "保护 实验"))
        self.root = self.project.path
        lease = self.project.enter()
        self.addCleanup(self.project.leave, lease)
        self.enterContext(patch.object(runtime_paths, "execution_python", return_value=sys.executable))
        self.ctx = agent_tools.ToolContext(project_path=self.root, lease=lease, chat_id="", job_id="test")
        self.source = seed_workflow(self.project, lease)
        dag.save_workflow_state(self.root, self.source)
        self.snapshot = experiment_snapshot.capture(self.project, self.source, dag.workflow_revision(self.source))
        self.assertEqual(self.snapshot["status"], "verified")
        self.original = (self.root / "metrics.json").read_bytes()

    def publish(self, snap=None, scope="a"*64):
        with self.project.transaction(write=True) as db:
            return store.append(db, scope, "Other user's private history", snap or self.snapshot)["item"]["id"]

    def pending(self, *steps):
        nodes = [dict(id="first", tool="sciauto_read_file", args=dict(path="data.json")), *steps]
        return dag._build_or_merge_workflow_state(self.root, self.ctx, dict(workflow_id="draft", nodes=nodes))

    def conflicts(self, state):
        from workbench import experiment_protection
        with self.project.transaction() as db:
            before = db.total_changes
            result = experiment_protection.conflicts(db, self.root, state)
            self.assertEqual(db.total_changes, before)
            return result

    def blocked(self, call, code="experiment_protected"):
        with self.assertRaises(DomainError) as caught:
            call()
        self.assertEqual((caught.exception.code, caught.exception.http_status), (code, 409))
        self.assertFalse(caught.exception.details)
        self.assertNotIn("metrics", str(caught.exception))
        self.assertNotIn("Other user", str(caught.exception))
        self.assertEqual((self.root / "metrics.json").read_bytes(), self.original)

    def test_pending_contracts_and_tools_scan_every_scope_without_leaking_or_mutating(self):
        state = self.pending(_writer("data.json", outputs=["metrics.json"], writeScope=["unrelated"]))
        before = deepcopy(state)
        self.assertEqual(self.conflicts(state), [])
        with self.project.transaction() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='experiment_versions'").fetchone())
        self.publish()
        for i in range(store.PAGE+1):
            self.publish(dict(self.snapshot, workflowId="other"+str(i), nodes=[], status="incomplete",
                              fingerprint=None, reusable=False), scope="b"*64)
        self.assertEqual(self.conflicts(state), ["data.json", "metrics.json"])
        self.assertEqual(state, before)
        self.assertEqual(self.conflicts(self.source), [])

    def test_rejects_before_any_wave_review_or_gate_with_no_partial_dispatch(self):
        self.publish()
        first = _writer("safe.txt")
        last = dict(id="later", tool="sciauto_run_python", after=["write"], args=dict(code="pass"),
                    outputs=["metrics.json"], writeScope=["other"], requiresHumanApproval=True)
        draft = self.pending(first, last)
        dag.save_workflow_state(self.root, draft)
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected execution")):
            self.blocked(lambda: dag.run_workflow_from_rpc(self.root, "draft", lease=self.ctx.lease, one_wave=True))
            self.blocked(lambda: dag.mutate_workflow_graph(self.root,"draft","approve_gate",node_id="later"))
        self.assertFalse((self.root / "safe.txt").exists())
        self.assertEqual(dag_receipts.history(self.root, "draft", "first"), [])
        self.assertEqual(dag.load_workflow_state(self.root, "draft"), draft)

    def test_rerun_or_edit_cannot_retire_source_checkpoint_even_when_retargeting(self):
        self.publish()
        key = self.source["id"]
        before = dag._workflow_file(self.root, key).read_bytes()
        self.blocked(lambda: dag.update_workflow_state_atomic(self.root, key,
            lambda state: goal_plan.apply_node_action(state, "read", "rerun") and state))
        self.blocked(lambda: dag.mutate_workflow_graph(self.root, key, "update_node", node_id="calculate",
            node_spec=dict(outputs=["new"], writeScope=["new"])))
        self.blocked(lambda: dag.execute_dag_workflow(self.ctx,
            dict(workflow_id=key, action="rerun_node", node_id="calculate")))
        self.assertEqual(dag._workflow_file(self.root, key).read_bytes(), before)
        self.assertEqual(dag.execute_dag_workflow(self.ctx, dict(action="resume", workflow_id=key))["waves"], [])
        self.assertEqual(dag._workflow_file(self.root, key).read_bytes(), before)

    def test_extending_a_bound_source_cannot_invalidate_its_revision(self):
        self.publish()
        key = self.source["id"]
        steps = [_writer("safe.txt"), dict(id="extra", tool="sciauto_read_file", args=dict(path="data.json"))]
        self.blocked(lambda: dag.execute_dag_workflow(self.ctx, dict(action="execute", workflow_id=key, nodes=steps)))
        self.assertEqual(dag.load_workflow_state(self.root, key), self.source)
        self.assertFalse((self.root / "safe.txt").exists())

    def test_pause_handoff_or_a_read_only_rewind_cannot_drop_a_bound_revision(self):
        key = self.source["id"]
        # An independently changed input can rewind just a terminal reader.
        # The original computation and all output digests are still current.
        from workbench.tests.test_experiment_snapshot import _commit
        from hashlib import sha256
        path = self.root / "note.txt"
        path.write_bytes(b"1")
        self.source["tasks"]["terminal"] = dict(title="Note", tool="sciauto_read_file",
                                                 args=dict(path="note.txt"), after=["calculate"])
        dag._rebuild_topological_pending(self.source)
        _commit(self.project, self.ctx.lease, self.source, "terminal",
                dict(ok=True, path="note.txt", sourceSha256=sha256(b"1").hexdigest()))
        self.source["pending"] = []
        dag.save_workflow_state(self.root, self.source)
        snap = experiment_snapshot.capture(self.project, self.source, dag.workflow_revision(self.source))
        self.assertEqual(snap["status"], "verified")
        self.publish(snap)
        self.blocked(lambda: dag.update_workflow_state_atomic(self.root, key, lambda s: dict(s, status="paused")))
        with patch.object(dag, "relay_memberships", return_value={key: "chat2"}):
            self.blocked(lambda: dag.mutate_workflow_graph(self.root, key, "toggle_breakpoint", node_id="terminal"))
            path.write_bytes(b"2")
            self.blocked(lambda: dag.execute_dag_workflow(self.ctx, dict(action="resume", workflow_id=key)))
        self.assertEqual(dag.load_workflow_state(self.root, key), self.source)

    def test_no_history_never_adds_a_new_requirement_to_the_tool(self):
        state = self.pending(_writer("old"))
        step = state["pending"][-1]
        step["args"] = {}
        from workbench import experiment_protection
        for table in (False, True):
            with self.project.transaction(write=True) as db:
                if table:
                    store.append(db, "a"*64, "local", self.snapshot)
                    db.execute("DELETE FROM experiment_versions")
                self.assertEqual(experiment_protection.conflicts(db, self.root, state), [])
                experiment_protection.dispatch(db, self.root, state, step)

    def test_recovery_that_would_actually_restart_a_writer_is_not_a_read_only_projection(self):
        from workbench import program_recovery
        self.publish()
        state = self.pending(dict(id="run", tool="sciauto_run_python", outputs=["metrics.json"],
                                  args=dict(code="pass", checkpoint_id="sample")))
        state.update(runningNodes=["run"], status="running", nodeReceipts={}, nodeEpochs={})
        state["tasks"]["first"]["after"] = ["run"]
        step = dag._resolved_step(state["pending"][-1], state)
        version, _ = dag._input_identity(self.root, step, state)
        with dag_receipts.transaction(self.root, self.ctx) as db:
            claim = dag_receipts.claim(db, "draft", "run", 0, version, ["*"], [])
            db.execute("UPDATE dag_operations SET owner='',until=0 WHERE op=?", (claim["op"],))
        with patch.object(program_recovery, "redeem", return_value={"environment":"host", "inputs":{}}), \
                patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected restart")):
            self.blocked(lambda: dag._recover_wave(self.root, self.ctx, state))
        self.assertEqual(len(dag_receipts.history(self.root, "draft", "run")), 1)

    def test_late_bound_destination_checked_between_waves_before_the_second_review(self):
        self.publish()
        expression = "{{nodes.first.output.path}}"
        state = self.pending(_writer(expression, after=["first"]))
        self.assertEqual(self.conflicts(state), [])
        self.blocked(lambda: dag._run_waves(self.root, self.ctx, state, 1))
        saved = dag.load_workflow_state(self.root, "draft")
        self.assertEqual(saved["done"], ["first"])
        self.assertEqual(self.conflicts(saved), [expression])
        self.assertEqual(dag_receipts.history(self.root, "draft", "write"), [])
        self.assertEqual((self.root / "data.json").read_bytes(), b'{"score": 80.2}')

    def test_concurrent_publication_during_desktop_review_prevents_dispatch(self):
        from workbench.program_review import DesktopReview

        draft = self.pending(_writer("metrics.json"))
        draft["pending"].reverse()
        draft["tasks"]["first"]["after"] = ["write"]
        self.ctx.desktop_review = DesktopReview("resume_workflow", None)
        self.ctx.desktop_review.revision = dag.workflow_revision(draft)
        def publish_from_another_connection():
            with Project.open(self.root) as project, project.transaction(write=True) as db:
                store.append(db, "d"*64, "separate", self.snapshot)
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(
                self.ctx.desktop_review, "check",
                side_effect=lambda *a: pool.submit(publish_from_another_connection).result(timeout=15)) as review:
            dag._run_waves(self.root, self.ctx, draft, 1)
        review.assert_called_once()
        self.assertEqual(draft["status"], "blocked")
        self.assertEqual(draft["nodeStates"]["write"], "failed")
        self.assertEqual(dag_receipts.history(self.root, "draft", "write"), [])
        self.assertEqual((self.root / "metrics.json").read_bytes(), self.original)

    def test_after_preflight_new_record_rolls_back_claim_but_recovery_projects_existing_receipt(self):
        state = self.pending(_writer("metrics.json"))
        state.update(nodeReceipts={}, nodeEpochs={})
        step = state["pending"][-1]
        self.assertEqual(self.conflicts(state), [])
        self.publish()
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected execution")):
            self.blocked(lambda: dag._run_node(self.root, self.ctx, state, step))
            self.assertEqual(dag_receipts.history(self.root, "draft", "write"), [])
            with self.project.transaction() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM dag_operations WHERE wf='draft'").fetchone())
            result, child = dag._run_node(self.root, self.ctx, self.source,
                                          self.source["retryActions"]["calculate"], recover_only=True)
            self.assertIsNone(child)
            self.assertTrue(result["ok"])

    def test_corruption_cannot_hide_behind_an_earlier_conflict_or_a_size_limit(self):
        self.publish()
        other = self.publish(scope="f"*64)
        state = self.pending(_writer("metrics.json"))
        for field, value in (("checksum", "bad"), ("body", "x" * ((1 << 20) + 1))):
            with self.project.transaction(write=True) as db:
                db.execute(f"UPDATE experiment_versions SET {field}=? WHERE id=?", (value, other))
            self.blocked(lambda: self.conflicts(state), "experiment_protection_unavailable")

    def test_invalid_record_or_path_fails_closed(self):
        self.publish()
        for path in ("../metrics.json", "a/../metrics.json", "C:/outside", "/outside", "bad\0name"):
            with self.subTest(path=path):
                self.blocked(lambda: self.conflicts(self.pending(_writer(path))), "experiment_protection_unavailable")
        malformed = deepcopy(self.snapshot)
        malformed["nodes"][0]["inputs"] = {"../outside": "a"*64}
        self.publish(malformed)
        self.blocked(lambda: self.conflicts(self.pending(_writer("ok.txt"))), "experiment_protection_unavailable")

    def test_changed_versions_remain_protected_even_if_the_original_is_missing(self):
        self.publish(dict(self.snapshot, status="changed", fingerprint=None, reusable=False))
        (self.root / "data.json").rename(self.root / "moved.json")
        self.assertEqual(self.conflicts(self.pending(_writer("data.json"))), ["data.json"])
        with self.project.transaction(write=True) as db:
            db.execute("UPDATE experiment_versions SET fingerprint='bad'")
        self.blocked(lambda: self.conflicts(self.pending(_writer("unrelated"))), "experiment_protection_unavailable")

    def test_malformed_history_cannot_look_like_absent_history(self):
        state = self.pending(_writer("unrelated"))
        with self.project.transaction(write=True) as db:
            db.execute("CREATE VIEW experiment_versions AS SELECT 'bad' AS body")
        self.blocked(lambda: self.conflicts(state), "experiment_protection_unavailable")

    def test_standalone_is_allowed_but_an_invalid_database_path_fails_closed(self):
        from workbench import experiment_protection
        root = Path(self.enterContext(TemporaryDirectory()))
        db = root / ".sciauto" / "project.sqlite3"
        def check():
            experiment_protection.preflight(root, self.pending(_writer("free")))
        check()
        self.assertFalse(db.parent.exists())
        db.mkdir(parents=True)
        # SQLite itself may reject a directory. The guard must refuse it before
        # opening any path, even on systems that do not permit test symlinks.
        with patch.object(experiment_protection.sqlite3, "connect", side_effect=AssertionError("opened directory")):
            self.blocked(check, "experiment_protection_unavailable")
        db.rename(root / "folder")
        try:
            db.symlink_to(self.root / ".sciauto" / "project.sqlite3")
        except OSError:
            return
        self.blocked(check, "experiment_protection_unavailable")
        db.parent.rename(root / "real")
        db.parent.symlink_to(root / "folder", target_is_directory=True)
        self.blocked(check, "experiment_protection_unavailable")

    def test_single_link_filesystem_aliases_and_directory_scopes_by_identity(self):
        # Model an alternate OS spelling of one directory entry even on
        # filesystems without 8.3 names or canonical Unicode equivalence.
        (self.root / "results").mkdir()
        (self.root / "results" / "summary.json").write_bytes(b"measured")
        (self.root / "different.json").write_bytes(self.original)
        prior = deepcopy(self.snapshot)
        prior["nodes"][-1]["outputs"]["results/summary.json"] = "a"*64
        self.publish(prior)
        self.publish(prior, scope="e"*64)
        state = self.pending(_writer("METRIC~1.JSO", writeScope=["RESULT~1", "different.json"]))
        lstat = Path.lstat
        seen = []
        def alternate_spelling(path):
            seen.append(path.name)
            if path.name == "METRIC~1.JSO":
                return lstat(self.root / "metrics.json")
            if path.name == "RESULT~1":
                return lstat(self.root / "results")
            return lstat(path)
        with patch.object(Path, "lstat", alternate_spelling):
            self.assertEqual(self.conflicts(state), ["METRIC~1.JSO", "RESULT~1"])
        self.assertEqual(seen.count("metrics.json"), 1)
        self.assertEqual(seen.count("summary.json"), 1)

    def test_invalid_scope_or_file_list_and_empty_verified_evidence_rejected(self):
        state = self.pending(_writer("unrelated"))
        for scope, changes in (("x"*64, {}), ("a"*64, dict(nodes=[])), ("b"*64, dict(status="bad")),
                               ("c"*64, dict(workflowRevision="bad")),
                               ("d"*64, dict(nodes=[dict(inputs={}, outputs={})]))):
            with self.subTest(scope=scope):
                self.publish(self.snapshot | changes, scope)
                self.blocked(lambda: self.conflicts(state), "experiment_protection_unavailable")
                with self.project.transaction(write=True) as db:
                    db.execute("DELETE FROM experiment_versions WHERE scope=?", (scope,))

    def test_bad_pending_shape_and_symlink_never_expose_the_destination(self):
        self.publish()
        state = self.pending(_writer("other"))
        state["pending"][1]["writeScope"] = "not-a-list"
        self.blocked(lambda: self.conflicts(state), "experiment_protection_unavailable")
        try:
            (self.root / "link").symlink_to(self.root / "metrics.json")
        except OSError:
            return
        self.blocked(lambda: self.conflicts(self.pending(_writer("link"))), "experiment_protection_unavailable")

    def test_case_aliases_prefixes_wildcards_and_hard_links(self):
        prior = deepcopy(self.snapshot)
        prior["nodes"][-1]["outputs"] = {"results/sub/final.json":"a"*64}
        self.publish(prior)
        self.publish()
        os.link(self.root / "metrics.json", self.root / "alias.txt")
        for path, hits in (("alias.txt", True), ("results", True), ("result", False),
                           ("metrics.json/child", True), (r"results\sub\final.json", True),
                           ("./metrics.json", True), ("METRICS.json", (self.root/"METRICS.json").exists())):
            with self.subTest(path=path):
                self.assertEqual(self.conflicts(self.pending(_writer(path))), [path] if hits else [])
        self.assertEqual(self.conflicts(self.pending(_writer("other", writeScope=["*"]))), ["*"])
        self.assertEqual(self.conflicts(self.pending(_writer("other", writeScope=["results"]))), ["results"])
        manuscript = dict(id="paper",tool="sciauto_compile_manuscript",args=dict(path="metrics.json"))
        self.assertEqual(self.conflicts(self.pending(manuscript)), ["metrics.json"])

    def test_undeclared_python_wildcard_does_not_block_a_distinct_draft(self):
        self.publish()
        script = dict(id="calc", tool="sciauto_run_python", args=dict(code="pass"), outputs=["new.txt"])
        self.assertEqual(self.conflicts(self.pending(script)), [])
        self.assertEqual(self.conflicts(self.pending(dict(script, writeScope=["metrics.json"]))), ["metrics.json"])
        self.assertEqual(self.conflicts(self.pending(dict(script, outputs=["data.json"]))), ["data.json"])
        result = dag.execute_dag_workflow(self.ctx, dict(action="execute", workflow_id="fresh",
            nodes=[_writer("new.txt"), dict(id="read", tool="sciauto_read_file", after=["write"],
                                           args=dict(path="new.txt"))]))
        self.assertEqual(result["status"], "complete")
        self.assertEqual((self.root / "new.txt").read_text(), "replacement")
