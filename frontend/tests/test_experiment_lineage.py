"""Read-only lineage over real, scoped local HTTP/version/operation stores."""
import json
from hashlib import sha256
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_experiments as history
from workbench import agent_tools, dag_executor as dag, experiment_lineage, experiment_snapshot, runtime_paths
from workbench.tests.test_experiment_snapshot import seed_workflow, _commit


class Lineage(TestCase):
    request = history.History.request
    call = history.History.call
    lock_output = history.History.lock_output

    def setUp(self):
        history.History.setUp(self)
        self.enterContext(patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected replay")))

    def record(self, workflow="example", seed=7, after=None):
        # Explicit order, implicit file hand-off, both, and an independent equal-byte input.
        with self.lib.lane_reader(self.pid) as (project, lease, _):
            state = seed_workflow(project, lease, workflow=workflow, chat=self.chat, seed=seed)
            (self.root/"copy.json").write_bytes((self.root/"metrics.json").read_bytes())
            edges = [("by_file", "metrics.json", after or []), ("both", "metrics.json", ["calculate"]),
                     ("tail", "copy.json", ["by_file"]), ("parallel", "copy.json", [])]
            dag._merge_tasks(state, [dict(id=key, tool="sciauto_read_file", args=dict(path=name), after=parents)
                                     for key, name, parents in edges])
            for key, name, _ in edges:
                _commit(project, lease, state, key, dict(ok=True, path=name, content="private copy"))
            dag.save_workflow_state(project.path, state)
        result = self.call("record", workflowId=workflow, workflowRevision=dag.workflow_revision(state))
        self.assertTrue(result["item"]["reusable"], result)
        return result["item"]["id"]

    def check(self, version, **kw):
        return self.call("check", versionId=version, **kw)

    def test_verified_edges_preserve_distinct_proof_and_hide_source(self):
        version = self.record()
        before = self.call("list")
        result = self.check(version)
        graph = result["lineage"]
        self.assertEqual(graph["versionId"], version)
        self.assertEqual(graph["status"], "verified")
        self.assertEqual(graph["format"], "sciauto.experiment-lineage.v1")
        self.assertIsNone(graph["links"])
        self.assertEqual([step["node"] for step in graph["steps"]], [n["id"] for n in result["nodes"]])
        self.assertEqual({step["state"] for step in graph["steps"]}, {"unchanged"})
        edges = {step["node"]:step["parents"] for step in graph["steps"]}
        self.assertEqual(edges, dict(read=[], calculate=[dict(node="read", after=True, files=[])],
            by_file=[dict(node="calculate", after=False, files=["metrics.json"])],
            both=[dict(node="calculate", after=True, files=["metrics.json"])],
            tail=[dict(node="by_file", after=True, files=[])], parallel=[]))
        self.assertEqual(self.call("list"), before)
        for hidden in ("private", "fixed cohort", "json.dump", str(self.root)):
            self.assertNotIn(hidden, json.dumps(result, ensure_ascii=False))

    def test_changed_input_keeps_historical_metrics_and_limits_the_impact(self):
        version = self.record()
        prior = self.check(version)
        data = self.root/"data.json"
        raw = data.read_bytes()
        data.write_bytes(b"other")
        observed = self.check(version)
        self.assertEqual(observed["lineage"]["status"], "changed")
        self.assertFalse(observed["current"]["reusable"])
        self.assertEqual(observed["metrics"], prior["metrics"])
        self.assertEqual({s["node"]:s["state"] for s in observed["lineage"]["steps"]},
            dict(read="direct", calculate="direct", by_file="downstream", both="downstream",
                 tail="downstream", parallel="unchanged"))
        data.write_bytes(raw)
        self.assertEqual(self.check(version), prior)
        (self.root/"metrics.json").unlink()
        missing = self.check(version)
        self.assertEqual({c["status"] for c in missing["current"]["changes"]}, {"missing"})
        self.assertEqual([s["state"] for s in missing["lineage"]["steps"]],
                         ["unchanged","direct","direct","direct","downstream","unchanged"])

    def test_environment_change_reaches_transitive_readers(self):
        version = self.record()
        with patch.object(runtime_paths, "python_launcher_stamp", return_value="a"*64):
            result = self.check(version)
        self.assertEqual(result["current"]["changes"],
                         [dict(node="calculate", role="environment", path="", status="changed")])
        self.assertEqual([s["state"] for s in result["lineage"]["steps"]],
                         ["unchanged","direct","downstream","downstream","downstream","unchanged"])

    def test_link_scan_explicit_and_authorized_only(self):
        version = self.record()
        other = self.lib.new_chat(self.pid)["id"]
        self.check(version, status=404, chat=other, includeLinks=True)
        self.check(version, status=422, includeLinks=1)
        self.call("reuse", status=422, versionId=version, includeLinks=True)
        with patch("local_research_impact.associated_results", side_effect=AssertionError("unexpected scan")):
            self.assertIsNone(self.check(version, includeLinks=False)["lineage"]["links"])
        reply = self.check(version, includeLinks=True)
        self.assertEqual(reply["lineage"]["links"], dict(figures=[], manuscripts=[], claims=[], partial=False))
        self.lock_output()
        self.check(version, status=403, includeLinks=True)

    def test_missing_checkpoint_does_not_backfill_from_another_version(self):
        first = self.record()
        second = self.record("alt")
        (self.root/".sciauto/workflows/example.json").unlink()
        result = self.check(first, includeLinks=True)
        self.assertEqual(result["lineage"]["status"], "unverified")
        self.assertIsNone(result["lineage"]["links"])
        self.assertEqual(result["lineage"]["steps"],
                         [dict(node=n["id"], state="unknown", parents=[]) for n in result["nodes"]])
        self.assertEqual(self.call("compare", leftId=first, rightId=second)["impact"],
                         dict(status="unverified", before=[], after=[]))

    def test_revision_or_files_changing_during_scan_blocks_publication(self):
        version = self.record()
        def raced(*_args):
            target.write_bytes(b"raced")
            return dict(figures=[], manuscripts=[], claims=[], partial=False)
        with patch("local_experiment_links.links", side_effect=raced):
            for path in ("metrics.json", ".sciauto/workflows/example.json"):
                target = self.root/path
                raw = target.read_bytes()
                self.check(version, status=409, includeLinks=True)
                target.write_bytes(raw)

    def test_compare_tracks_seed_changes_even_when_visible_differences_truncate(self):
        first = self.record()
        second = self.record("alt", seed=17)
        with patch("workbench.experiment_comparison._MAX_CHANGES", 1):
            pair = self.call("compare", leftId=first, rightId=second)
        self.assertTrue(pair["truncated"])
        affected = [dict(node=key, state="direct" if key=="calculate" else "downstream")
                    for key in ("calculate", "by_file", "both", "tail")]
        self.assertEqual(pair["impact"], dict(status="compared", before=affected, after=affected))

    def test_compare_detects_changed_dependency_even_if_node_fields_match(self):
        first = self.record()
        second = self.record("alt", after=["read"])
        pair = self.call("compare", leftId=first, rightId=second)
        self.assertFalse(pair["differences"])
        expected = [dict(node="by_file", state="direct"),dict(node="tail", state="downstream")]
        self.assertEqual(pair["impact"], dict(status="compared", before=expected, after=expected))

    def bound(self, name, reverse=False):
        with self.lib.lane_reader(self.pid) as (project, lease, _):
            state = seed_workflow(project, lease, chat=self.chat, workflow=name)
            output = "summary.txt"
            value = b"private inputprivate input"
            (self.root/output).write_bytes(value)
            binding = "{{nodes.read.output.content}}"
            content = binding + "private input" if reverse else "private input" + binding
            dag._merge_tasks(state, [
                dict(id="render", tool="sciauto_write_file", args=dict(path=output, content=content),
                     outputs=[output], writeScope=[output]),
                dict(id="verify", tool="sciauto_read_file", args=dict(path=output), after=["render"])])
            _commit(project, lease, state, "render",
                    dict(ok=True, path=output, outputDigests={output:sha256(value).hexdigest()}))
            _commit(project, lease, state, "verify", dict(ok=True, path=output, content=value.decode()))
            dag.save_workflow_state(project.path, state)
            rev = dag.workflow_revision(state)
            snap = experiment_snapshot.capture(project, state, rev)
            old = dict(read=[], calculate=["read"], render=[], verify=["render"])
            self.assertEqual(snap["fingerprint"], experiment_snapshot._fingerprint(snap["nodes"], old))
        item = self.call("record", workflowId=state["id"], workflowRevision=rev)["item"]
        self.assertTrue(item["reusable"])
        return item, state

    def test_same_resolved_content_does_not_hide_changed_argument_template(self):
        first, _ = self.bound("left")
        second, _ = self.bound("right", reverse=True)
        pair = self.call("compare", leftId=first["id"], rightId=second["id"])
        self.assertEqual(pair["differences"], [])
        self.assertFalse(pair["duplicate"])
        self.assertEqual(pair["impact"]["after"], [dict(node="render", state="direct"),
                                                    dict(node="verify", state="downstream")])

    def test_out_of_order_binding_cannot_be_used_to_certify_a_prior_execution(self):
        _, state = self.bound("unordered")
        state["done"].insert(0, state["done"].pop(2))
        with self.lib.lane_reader(self.pid) as (project, _, _):
            result = experiment_snapshot.capture(project, state, dag.workflow_revision(state))
            self.assertEqual(result["status"], "unverified")

    def test_argument_binding_without_after_is_a_dependency_not_a_file(self):
        item, _ = self.bound("wf_result")
        (self.root/"data.json").write_bytes(b"new")
        result = self.check(item["id"])
        steps = result["lineage"]["steps"]
        self.assertEqual([s["state"] for s in steps], ["direct", "direct", "downstream", "downstream"])
        parent, = steps[2]["parents"]
        self.assertEqual((parent["node"],parent["after"],parent["files"]), ("read", False, []))
        self.assertRegex(parent["referenceSha256"], "^[a-f0-9]{64}$")
        self.assertNotIn("private input", json.dumps(result))

    def test_retired_adoption_or_other_revision_must_not_relabel_a_figure(self):
        import local_research_impact as impact
        trace = dict(rows=[dict(id="step", outputs={"plot.csv":"a"*64})])
        evidence = dict(workflowId="example", workflowRevision="f"*64)
        for record in (None, dict(id="id", workflowRevision="e"*64)):
            records = {("example", ("plot.csv","b"*64)): record}
            with patch.object(impact.adopted, "history", return_value=records):
                links, partial = impact._adopted_links(None, None, self.chat, evidence, trace, set(),
                                                       version_scoped=True)
                self.assertTrue(partial)
                self.assertEqual(links, {})
                history_links, partial = impact._adopted_links(None, None, self.chat, evidence, trace, set())
                self.assertTrue(history_links["plot.csv","b"*64]["affected"])
                self.assertEqual(partial, record is not None)

    def test_legacy_aggregate_cannot_confirm_a_missing_input(self):
        from workbench import file_evidence, workflow_evidence
        with self.lib.lane_reader(self.pid) as (project, lease, _):
            state = seed_workflow(project, lease, chat=self.chat)
            result = dict(dag._current_result(state, "read"))
            inputs = result.pop("inputDigests")
            for missing in (False, True):
                if missing:
                    (self.root/"data.json").unlink()
                files = file_evidence.FileCheck(project, full=True)
                row, valid, changes = workflow_evidence._inspect_node(
                    self.root, state, "read", result, files, {}, set())
                files.finish()
                self.assertIs(valid, not missing)
                self.assertEqual(row["inputs"], None if missing else inputs)
                self.assertEqual(changes, [])


class Propagation(TestCase):
    def test_third_changed_root_beyond_visible_limit_and_version_specific_branches(self):
        def version(seed, branch):
            nodes = [dict(id=key, tool="sciauto_run_python", parameters=dict(seed=seed), inputs={}, outputs={})
                     for key in ("a", "b", "c", branch)]
            nodes.append(dict(id="dependent", tool="sciauto_read_file", inputs={}, outputs={}))
            return dict(nodes=nodes)

        def edges(branch):
            return dict.fromkeys(["a","b","c",branch], []) | {"dependent":[dict(node="c", after=True, files=[])]}

        with patch("workbench.experiment_comparison._MAX_CHANGES", 1):
            pair = experiment_lineage.compare(version(1,"old"),version(2,"new"),edges("old"),edges("new"))
        self.assertEqual([r["node"] for r in pair["differences"]], ["a"])
        for key, branch in (("before", "old"), ("after", "new")):
            self.assertEqual(pair["impact"][key], [dict(node=k, state="direct") for k in ("a","b","c",branch)]
                             + [dict(node="dependent", state="downstream")])

    def test_inconsistent_propagation_cannot_be_published(self):
        trace = dict(incoming=dict(parent=[], child=[dict(node="parent", after=True, files=[])]))
        live = dict(status="changed", changes=[dict(node="parent")], changedNodes=["parent"])
        with self.assertRaises(ValueError):
            experiment_lineage.project(dict(id="v"), live, trace)
