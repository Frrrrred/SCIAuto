"""Run a real local analysis, then audit its links without executing anything again."""
import base64
import json
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_workflow_delivery as base
from local_backend import Library
from workbench import agent_tools

BIB = "@article{sample, author={Doe, Jane}, title={Local study}, journal={Test}, year={2024}}"
BODY = '#image("chart.svg")\nStudy @sample. #bibliography("references.bib")'


class Impact(TestCase):
    setUp = base.Delivery.setUp
    rpc = base.Delivery.rpc
    run_analysis = base.Delivery.run_analysis
    simple_flow = base.Delivery.simple_flow

    def plot(self, name="means.csv", intent="e"):
        item = next(x for x in self.lib.members(self.pid, "")["items"] if x["name"] == name)
        meta = self.lib.data_fields(self.pid, self.chat, item)
        data = self.lib.data_figure(self.pid, self.chat, item, meta["sha256"], intent * 32,
                                    dict(x="x", y="y", xUnit="", yUnit="", method="ols"))
        return self.lib.vector_image(self.pid, data["id"])

    def save(self, image, rev=0):
        files = {"chart.svg": base64.b64encode(image["svg"].encode()).decode(), "references.bib": BIB}
        content = dict(source=BODY, package=dict(folder="", entry="main.typ", files=files))
        return self.lib.save_draft(self.pid, self.chat, "typ", rev, content)

    def check(self, revision):
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("unexpected replay")):
            return self.rpc(verifyFiles=True, includeImpact=True, workflowRevision=revision)["impact"]

    def test_early_attachment_survives_figure_batch_boundary(self):
        import local_research_impact as impact
        revision = self.run_analysis()["workflowRevision"]
        first = self.plot(intent="a")
        self.save(first)
        last = self.plot(intent="b")
        with patch.object(impact, "FIGURE_BATCH", 1):
            data = self.check(revision)
        self.assertEqual([f["id"] for f in data["figures"]], [last["id"], first["id"]])
        self.assertFalse(data["partial"])
        self.assertIn(first["id"], [a["id"] for a in data["manuscripts"][0]["attachments"]])

    def test_damaged_old_recipe_does_not_hide_valid_figures(self):
        revision = self.run_analysis()["workflowRevision"]
        old = self.plot(intent="a")
        latest = self.plot(intent="b")
        with self.lib.selected(self.pid) as (project, lease, jobs):
            with project.transaction(write=True) as db:
                db.execute("UPDATE data_figures SET recipe=? WHERE id=?", ("[" * 4000 + "]" * 4000, old["id"]))
        data = self.check(revision)
        self.assertTrue(data["partial"])
        self.assertEqual([f["id"] for f in data["figures"]], [latest["id"]])

    def test_conflicting_definitions_and_receipts_never_describe_a_trusted_plot(self):
        from copy import deepcopy
        from workbench import dag_executor as dag
        self.run_analysis()
        image = self.plot()
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        for section, field, value in (
            ("tasks", "args", dict(code="print('different analysis')")),
            ("tasks", "outputs", ["other.csv"]),
            ("tasks", "inputs", []),
            ("retryActions", "inputs", ["other.csv"]),
            ("nodeReceipts", "outputDigests", {}),
            ("outputDigests", None, {}),
        ):
            with self.subTest(section=section, field=field):
                changed = deepcopy(state)
                if field is None:
                    changed[section] = value
                else:
                    changed[section]["means"][field] = value
                dag.save_workflow_state(self.root, changed)
                report = self.rpc(verifyFiles=True, includeImpact=True, resultsOnly=True,
                                  workflowRevision=dag.workflow_revision(changed))
                self.assertEqual(report["evidence"]["status"], "unverified")
                self.assertNotIn("impact", report)
                data = self.lib.science_version(self.pid, self.chat, image["id"], None)["sourceData"]
                self.assertEqual(data.get("upstream", {}).get("status"), "unverified")

    def test_rerun_verifies_the_committed_override_and_retains_original_declaration(self):
        from copy import deepcopy
        from workbench import dag_executor as dag
        self.simple_flow()
        other = self.root / "other.csv"
        other.write_bytes(b"x,y\n1,2\n")
        result = self.rpc("workflow-node", nodeOp="rerun_node", node="check", executeNow=True,
                          overrideArgs=dict(path="other.csv"))
        self.assertEqual(result["topology"]["status"], "complete")
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        self.assertEqual(state["tasks"]["check"]["args"], {"path": "series.csv"})
        self.assertEqual(state["retryActions"]["check"]["args"], {"path": "other.csv"})
        report = self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(report["status"], "verified")
        self.assertEqual(list(report["nodes"][-1]["inputs"]), ["other.csv"])
        self.rpc("workflow-node", nodeOp="rerun_node", node="check", executeNow=True,
                 overrideArgs=dict(path="other.csv", limit=3))
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        report = self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(report["status"], "verified")
        other.write_bytes(b"x,y\n1,9\n")
        self.assertEqual(self.check(report["workflowRevision"])["changedNodes"], ["check"])
        for section in ("tasks", "retryActions"):
            with self.subTest(section=section):
                changed = deepcopy(state)
                changed[section]["check"]["args"]["path"] = "unexecuted.csv"
                dag.save_workflow_state(self.root, changed)
                self.assertEqual(self.rpc(verifyFiles=True)["evidence"]["status"], "unverified")
        # An intermediate override cannot replace the original graph declaration.
        state["tasks"]["check"]["args"] = {"path": "other.csv"}
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.rpc(verifyFiles=True)["evidence"]["status"], "unverified")
        state["historicalSnapshots"].pop("check")
        state["tasks"]["check"]["requiresHumanApproval"] = True
        state["approvedGates"]["check"] = {"approvedAt": 1}
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.rpc(verifyFiles=True)["evidence"]["status"], "unverified")

    def test_approved_rerun_before_first_dispatch_has_no_earlier_result(self):
        (self.root / "other.csv").write_bytes(b"x,y\n1,2\n")
        self.rpc("workflow-create", nodes=[
            dict(id="check", tool="sciauto_read_file", requiresHumanApproval=True, args=dict(path="series.csv")),
            dict(id="after", tool="sciauto_read_file", after=["check"], args=dict(path="series.csv"))])
        held = self.rpc("workflow-node", nodeOp="rerun_node", node="check", executeNow=True,
                        overrideArgs=dict(path="other.csv"))
        self.assertEqual(held["topology"]["status"], "awaiting_human_gate")
        approved = self.rpc("workflow-node", nodeOp="approve_gate", node="check", executeNow=True)
        self.assertEqual(approved["topology"]["status"], "complete")
        report = self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(report["status"], "verified")
        self.assertEqual(list(report["nodes"][0]["inputs"]), ["other.csv"])

    def test_changed_input_cannot_hide_a_replaced_script_in_both_declarations(self):
        from workbench import dag_executor as dag
        self.run_analysis()
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        for section in ("tasks", "retryActions"):
            state[section]["means"]["args"]["code"] = "print('unexecuted')"
        dag.save_workflow_state(self.root, state)
        self.src.write_bytes(base.SOURCE + b"4,9\n")
        self.assertEqual(self.rpc(verifyFiles=True)["evidence"]["status"], "unverified")

    def test_unrecorded_output_added_to_a_read_step_cannot_inherit_its_receipt(self):
        from workbench import dag_executor as dag
        self.simple_flow()
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        state["tasks"]["check"]["outputs"] = ["missing.csv"]
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.rpc(verifyFiles=True)["evidence"]["status"], "unverified")

    def test_missing_output_indexes_cannot_erase_a_recorded_producer(self):
        from workbench import dag_executor as dag
        self.run_analysis()
        image = self.plot()
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        state.pop("outputDigests")
        state["nodeReceipts"]["means"].pop("outputDigests")
        dag.save_workflow_state(self.root, state)
        data = self.lib.science_version(self.pid, self.chat, image["id"], None)["sourceData"]
        self.assertEqual(data.get("upstream", {}).get("status"), "unverified")

    def test_undeclared_input_in_both_documents_cannot_be_treated_as_an_ordinary_edit(self):
        from workbench import dag_executor as dag
        self.run_analysis()
        state = dag.load_workflow_state(self.root, "series", include_relay=False)
        for section in ("tasks", "retryActions"):
            state[section]["means"]["inputs"] = []
        dag.save_workflow_state(self.root, state)
        self.src.write_bytes(base.SOURCE + b"4,9\n")
        self.assertEqual(self.rpc(verifyFiles=True)["evidence"]["status"], "unverified")

    def test_missing_input_restored_during_attachment_scan_invalidates_the_check(self):
        import local_research_impact as impact
        from sciauto.contracts import DomainError
        self.simple_flow()
        revision = self.rpc()["workflowRevision"]
        self.src.rename(self.root / "moved.csv")
        original = impact._manuscripts
        def restore(*args):
            report = original(*args)
            self.src.write_bytes(base.SOURCE)
            return report
        with patch.object(impact, "_manuscripts", side_effect=restore), self.assertRaises(DomainError):
            self.check(revision)

    def test_results_only_never_collects_editor_arguments_or_layout(self):
        from sciauto.contracts import DomainError
        revision = self.run_analysis()["workflowRevision"]
        args = dict(verifyFiles=True, includeImpact=True, workflowRevision=revision)
        original = self.rpc(**args)
        with patch("local_goal_graph.dag_topology_view",side_effect=AssertionError("editor is unnecessary")), \
             patch("local_workflow_recompute.latest",side_effect=AssertionError("no comparison needed")):
            summary = self.rpc(**args, resultsOnly=True)
        self.assertTrue(all(set(node)=={"id","tool"} for node in summary["nodes"]))
        self.assertEqual(summary["impact"]["steps"],original["impact"]["steps"])
        self.assertEqual(summary["evidence"]["status"],"verified")
        self.assertNotIn("private output",json.dumps(summary))
        self.assertNotIn("edges",summary)
        self.assertLess(len(json.dumps(summary)),len(json.dumps(original)))
        with self.assertRaises(DomainError):
            self.rpc(resultsOnly=True)

    def test_raw_edit_reaches_unchanged_plot_and_saved_manuscript(self):
        flow = self.run_analysis()
        revision = flow["workflowRevision"]
        self.assertNotIn("impact", flow)
        self.assertEqual(self.output.read_bytes(), b"x,y\n1,3\n2,5\n3,7\n")
        image = self.plot()
        self.lib.bib_save(self.pid, self.chat, 0, BIB)
        self.assertEqual(self.save(image)["rev"], 1)
        self.lib = Library(self.home / "projects", [])
        def source():
            return self.lib.science_version(self.pid, self.chat, image["id"], image["version"])["sourceData"]
        initial = self.check(revision)
        self.assertEqual(initial["changedNodes"], [])
        self.assertFalse(initial["partial"])
        self.assertFalse(initial["figures"][0]["affected"])
        self.assertEqual(source()["upstream"]["status"], "current")
        state = self.root / ".sciauto/workflows/series.json"
        before = state.read_bytes()
        self.src.write_bytes(base.SOURCE.replace(b"2,6", b"2,9"))
        self.lib.bib_save(self.pid, self.chat, 1, BIB.replace("2024", "2025"))
        data = self.check(revision)
        self.assertEqual(data["changes"], [dict(node="means", path="series.csv", role="input", status="changed")])
        self.assertEqual(data["changedNodes"], ["means", "verify"])
        self.assertEqual(data["pendingNodes"],data["changedNodes"])
        self.assertEqual(data["bindings"],[])
        self.assertEqual(data["steps"],[dict(node="means",inputs=["series.csv"],outputs=["means.csv"]),
                                       dict(node="verify",inputs=["means.csv"],outputs=[])])
        figure, = data["figures"]
        self.assertTrue(figure["affected"])
        self.assertEqual((figure["path"], figure["id"], figure["version"]), ("means.csv", image["id"], image["version"]))
        manuscript, = data["manuscripts"]
        self.assertEqual((manuscript["kind"], manuscript["rev"]), ("typ", 1))
        link, = manuscript["attachments"]
        self.assertEqual((link["name"], link["id"], link["version"]), ("chart.svg", image["id"], image["version"]))
        self.assertEqual(manuscript["bibliography"], [dict(name="references.bib", rev=1, latest=2)])
        info = source()
        self.assertEqual((info["status"], info["upstream"]["status"]), ("current", "changed"))
        for value in (BODY, "Local study", "<svg", "private output", str(self.root)):
            self.assertNotIn(value, json.dumps(data, ensure_ascii=False))
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(self.output.read_bytes(), b"x,y\n1,3\n2,5\n3,7\n")
        self.src.write_bytes(base.SOURCE)
        self.assertEqual(self.check(revision)["changes"], [])
        self.assertEqual(source()["upstream"]["status"], "current")

    def test_missing_source_and_isolated_branch(self):
        (self.root / "other.csv").write_bytes(b"x,y\n1,1\n2,3\n3,7\n")
        self.rpc("workflow-create", nodes=[dict(id=k, tool="sciauto_read_file", args=dict(path=k+".csv"))
                                          for k in ("series", "other")])
        flow = self.rpc("workflow-node", nodeOp="resume_workflow")["topology"]
        image = self.plot("other.csv")
        self.src.rename(self.root / "moved.csv")
        info = self.check(flow["workflowRevision"])
        self.assertEqual(info["changedNodes"], ["series"])
        self.assertEqual(info["changes"], [dict(node="series", path="series.csv", role="input", status="missing")])
        figure, = info["figures"]
        self.assertEqual(figure["id"], image["id"])
        self.assertFalse(figure["affected"])

    def test_retired_output_does_not_lose_its_warning_while_rerun_waits(self):
        self.run_analysis()
        image = self.plot()
        self.src.write_bytes(base.SOURCE.replace(b"2,6", b"2,9"))
        self.rpc("workflow-node", nodeOp="rerun_node", node="means", executeNow=False)
        archived = self.lib.science_version(self.pid, self.chat, image["id"], None)
        self.assertEqual(archived["sourceData"]["upstream"]["status"], "unverified")

    def test_explicit_attachment_check_can_exceed_auto_limits_and_rechecks_head(self):
        self.run_analysis()
        image = self.plot()
        args = self.pid, self.chat, image["id"], image["version"]
        with patch("local_research_impact.MAX_WORKFLOWS", 0):
            self.assertEqual(self.lib.science_version(*args)["sourceData"]["upstream"]["status"], "unverified")
            checked = self.lib.science_attachment(*args)
            self.assertEqual(checked["sourceData"]["upstream"]["status"], "current")
        with patch("workbench.file_evidence.AUTO_BYTES", 1):
            self.assertEqual(self.lib.science_version(*args)["sourceData"]["status"], "deferred")
            self.assertEqual(self.lib.science_attachment(*args)["svg"], image["svg"])
        self.lib.save_vector(self.pid, image["id"], image["version"], image["svg"].replace("#2563a5", "red"))
        with self.assertRaises(ValueError):
            self.lib.science_attachment(*args)

    def test_matching_historical_versions_no_longer_in_latest_draft_are_excluded(self):
        revision = self.run_analysis()["workflowRevision"]
        image = self.plot()
        self.save(image)
        saved = self.lib.save_vector(self.pid, image["id"], image["version"], image["svg"].replace("#2563a5", "red"))
        data = self.check(revision)
        self.assertNotEqual(saved["version"], image["version"])
        self.assertEqual(data["figures"][0]["version"], saved["version"])
        self.assertEqual(data["manuscripts"][0]["attachments"][0]["version"], image["version"])
        self.lib.save_draft(self.pid, self.chat, "typ", 1, dict(source="New", package=dict(folder="", entry="main.typ", files={})))
        self.assertEqual(self.check(revision)["manuscripts"], [])

    def test_scope_and_package_budget_prevent_unverified_links(self):
        revision = self.run_analysis()["workflowRevision"]
        image = self.plot()
        self.save(image)
        with patch("local_research_impact.MAX_BYTES", 4):
            data = self.check(revision)
            self.assertTrue(data["partial"])
            self.assertEqual(data["manuscripts"], [])
        other = self.lib.new_chat(self.pid)["id"]
        with self.assertRaises(PermissionError):
            self.lib.lab_resources(self.pid, "r18-front", dict(action="workflow-topology", chat=other,
                workflowId="series", verifyFiles=True, includeImpact=True, workflowRevision=revision))
        with self.lib.selected(self.pid) as (project, lease, jobs):
            with project.transaction(write=True) as db:
                db.execute("CREATE TABLE IF NOT EXISTS rewound_figures(chat TEXT,image TEXT,PRIMARY KEY(chat,image))")
                db.execute("INSERT INTO rewound_figures VALUES(?,?)", (self.chat, image["id"]))
        self.assertEqual(self.check(revision)["figures"], [])
        with self.assertRaises(KeyError):
            self.lib.science_version(self.pid, self.chat, image["id"], None)

    def test_input_edit_during_attachment_scan_invalidates_the_whole_check(self):
        import local_research_impact as impact
        from sciauto.contracts import DomainError
        self.simple_flow()
        revision = self.rpc()["workflowRevision"]
        original = impact._manuscripts
        def edit(*args):
            result = original(*args)
            self.src.write_bytes(base.SOURCE + b"4,12\n")
            return result
        with patch.object(impact, "_manuscripts", side_effect=edit), self.assertRaises(DomainError):
            self.check(revision)

    def test_legacy_aggregate_receipt_is_not_used_to_guess_a_changed_input(self):
        from workbench import dag_executor as dag
        finish = dag._finish_inputs
        def legacy(root, step, reads, result, outcome):
            actual = finish(root, step, reads, result, outcome)
            result.pop("inputDigests", None)
            return actual
        with patch.object(dag, "_finish_inputs", side_effect=legacy):
            self.simple_flow()
        before = self.rpc()
        self.assertEqual(before["evidence"]["status"], "verified")
        self.src.write_bytes(base.SOURCE + b"4,12\n")
        data = self.check(before["workflowRevision"])
        self.assertTrue(data["partial"])
        self.assertEqual(data["changes"], [])
        self.assertEqual(data["changedNodes"], ["input", "check"])

    def test_same_name_different_bytes_is_not_a_link(self):
        self.run_analysis()
        image = self.plot()
        self.save(dict(image, svg=image["svg"] + "\n"))
        self.assertEqual(self.check(self.rpc()["workflowRevision"])["manuscripts"], [])
        self.output.write_bytes(b"x,y\n1,3\n2,5\n3,8\n")
        self.plot(intent="a")
        figures = self.check(self.rpc()["workflowRevision"])["figures"]
        self.assertEqual([item["id"] for item in figures], [image["id"]])
        self.assertTrue(figures[0]["affected"])


class ResultsBatch(TestCase):
    setUp = base.Delivery.setUp

    def rpc(self, action="workflow-results-batch", **args):
        return self.lib.lab_resources(self.pid, "r18-front", {"action":action,"chat":self.chat,**args})

    def create(self, workflow, *, chat=None, other=False):
        scope = dict(chat=chat or self.chat,workflowId=workflow)
        nodes = [dict(id="source",tool="sciauto_read_file",args=dict(path="series.csv")),
                 dict(id="check",tool="sciauto_read_file",after=["source"],
                      args=dict(path="other.csv" if other else "series.csv"))]
        if other:
            (self.root/"other.csv").write_bytes(b"x,y\n1,0\n")
        self.rpc("workflow-create", nodes=nodes, **scope)
        graph = self.rpc("workflow-node",nodeOp="resume_workflow",**scope)["topology"]
        self.assertEqual(graph["status"],"complete")
        return dict(workflowId=workflow,workflowRevision=graph["workflowRevision"])

    def test_hash_each_shared_input_once_without_leaking_counts_or_reusing_across_requests(self):
        import hashlib
        self.assertEqual(self.rpc("workflows-list")["resultsBatchLimit"],5)
        flows = [self.create("pair",other=True),self.create("single")]
        count = hashlib.file_digest
        with patch.object(hashlib,"file_digest",wraps=count) as read, \
                patch.object(agent_tools,"execute_tool",side_effect=AssertionError("unexpected script")):
            first = self.rpc(flows=flows)["results"]
            self.assertEqual(read.call_count,2)
            self.assertEqual([g["evidence"]["fileCount"] for g in first],[2,1])
            self.assertEqual([g["workflowId"] for g in first],["pair","single"])
            self.assertTrue(all("edges" not in g and "impact" in g for g in first))
            self.src.write_bytes(base.SOURCE+b"4,12\n")
            second = self.rpc(flows=flows)["results"]
            self.assertEqual(read.call_count,4)
            self.assertTrue(all(g["impact"]["pendingNodes"]==["source","check"] for g in second))

    def test_unavailable_stale_and_foreign_entries_remain_isolated(self):
        from workbench import workflow_evidence
        foreign = self.create("foreign",chat=self.lib.new_chat(self.pid)["id"])
        stale = self.create("stale") | {"workflowRevision":"f"*64}
        missing = dict(workflowId="missing",workflowRevision="d"*64)
        current = self.create("current")
        with patch.object(workflow_evidence,"inspect_files",wraps=workflow_evidence.inspect_files) as inspect, \
                patch("workbench.dag_executor.load_workflow_state",side_effect=AssertionError("unchecked path")):
            rows = self.rpc(flows=[foreign,stale,current,missing])["results"]
        self.assertEqual([g and g["workflowId"] for g in rows],[None,None,"current",None])
        self.assertEqual(inspect.call_count,1)
        self.assertEqual(inspect.call_args.args[1]["id"],"current")

    def test_transient_file_identity_mismatch_aborts_whole_batch(self):
        from sciauto.contracts import DomainError
        from workbench import rule_files, file_evidence
        current = self.create("single")
        signature = rule_files.signature
        # Simulate a changed file on a single handle recheck, even if later signatures agree.
        altered = False
        def one_change(st):
            nonlocal altered
            original = signature(st)
            if not altered and st.st_size == len(base.SOURCE):
                altered = True
                return (*original[:-1],original[-1]+1)
            return original
        finish = file_evidence.FileCheck.finish
        def checked(check):
            with patch.object(rule_files,"signature",side_effect=one_change):
                finish(check)
        with patch.object(file_evidence.FileCheck,"finish",checked),self.assertRaises(DomainError) as exc:
            self.rpc(flows=[current])
        self.assertTrue(altered)
        self.assertEqual(exc.exception.code,"files_changed")

    def test_validate_whole_batch_before_reading_inputs(self):
        from sciauto.contracts import DomainError
        item = dict(workflowId="valid",workflowRevision="f"*64)
        too_many = [item|{"workflowId":f"wf{i}"} for i in range(6)]
        for bad in ([],[None],{},[item,item],too_many,[item|{"workflowId":"./foo"}],
                    [item|{"workflowRevision":"bad"}],[item|{"chat":"override"}]):
            with self.subTest(bad=bad),self.assertRaises(DomainError) as exc:
                self.rpc(flows=bad)
            self.assertEqual(exc.exception.http_status,422)
        with self.assertRaises(DomainError):
            self.rpc(chat="",flows=[item])

    def test_late_changes_abort_even_after_individual_results_have_passed(self):
        from frontend.rpc import workflows_rpc as rpc
        from sciauto.contracts import DomainError
        from workbench import hooks
        flows = [self.create("first",other=True),self.create("second")]
        topology = rpc._topology
        def delayed(*args,**kwargs):
            graph = topology(*args,**kwargs)
            if graph["workflowId"]=="second":
                change()
            return graph
        locks = hooks._list_blind_locks_readonly
        with patch.object(rpc,"_topology",side_effect=delayed),patch.object(
                hooks,"_list_blind_locks_readonly",side_effect=lambda *a,**kw:["blind"] if sealed else locks(*a,**kw)):
            def change():
                nonlocal sealed
                sealed = True
            sealed = False
            with self.assertRaises(DomainError) as exc:
                self.rpc(flows=flows)
            self.assertEqual(exc.exception.code,"files_changed")
            sealed = False
            path = self.root/"other.csv"
            change = lambda:path.write_bytes(b"changed")
            with self.assertRaises(DomainError) as exc:
                self.rpc(flows=flows)
            self.assertEqual(exc.exception.code,"files_changed")
            path.rename(self.root/"retained.csv")
            with self.assertRaises(DomainError):
                self.rpc(flows=flows)
            path = self.root/".sciauto/workflows/first.json"
            prior = json.loads(path.read_bytes())
            change = lambda:path.write_text(json.dumps(prior|{"objective":"changed"}),encoding="utf8")
            with self.assertRaises(DomainError) as exc:
                self.rpc(flows=flows)
            self.assertEqual(exc.exception.code,"checkpoint_changed")
