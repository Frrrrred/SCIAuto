"""Drafts from local, isolated DAG results must never inherit an execution."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_workflow_delivery as base
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag, experiment_snapshot


class ExperimentFork(TestCase):
    setUp = base.Delivery.setUp
    rpc = base.Delivery.rpc
    run_analysis = base.Delivery.run_analysis

    def file_only_snapshot(self):
        # The RPC currently accepts only experiments with a Python runtime.
        # Isolate the graph and authorization checks for these file-only unit cases.
        self.enterContext(patch.object(experiment_snapshot, "capture",
            return_value=dict(status="verified",reusable=True)))
        # The file-only stand-in has no Python verification trace. Real publication
        # checks are exercised with the compute workflows here and through HTTP.
        self.enterContext(patch.object(experiment_snapshot, "check_publication", return_value=None))

    def simple_flow(self):
        base.Delivery.simple_flow(self)
        self.file_only_snapshot()

    def source(self):
        return self.source_for("series")

    def fork(self, state, intent="a"*32, revision=None):
        from local_experiment_fork import create
        with self.lib.lane_reader(self.pid) as (project, lease, _):
            rev = revision or dag.workflow_revision(state)
            snapshot = experiment_snapshot.capture(project,state,rev)
            return create(project, lease, state, rev, intent, snapshot=snapshot)

    def test_gated_output_stays_gated_and_no_execution_or_receipts_are_copied(self):
        nodes = [
            dict(id="read",tool="sciauto_read_file",args=dict(path="series.csv")),
            dict(id="save",title="输出",tool="sciauto_write_file",after=["read"],
                 args=dict(path="out.txt",content="synthetic"),outputs=["out.txt"],
                 writeScope=["out.txt"],requiresHumanApproval=True)]
        self.rpc("workflow-create",nodes=nodes,objective="原定义")
        self.rpc("workflow-node",nodeOp="resume_workflow")
        self.rpc("workflow-node",nodeOp="approve_gate",node="save",executeNow=True)
        state = self.source()
        self.assertEqual(state["status"],"complete")
        self.assertIn("save",state["approvedGates"])
        self.file_only_snapshot()
        with patch.object(dag,"_run_waves",side_effect=AssertionError("unexpected dispatch")), \
             patch.object(agent_tools,"execute_tool",side_effect=AssertionError("unexpected tool")):
            result = self.fork(state)
            self.assertFalse(result["replayed"])
            draft = dag.load_workflow_state(self.root,result["workflowId"],include_relay=False)
            self.assertEqual(result,dict(workflowId="wf_"+"a"*32,status="ready",replayed=False,
                                         workflowRevision=dag.workflow_revision(draft)))
            self.assertEqual(draft["chatId"],self.chat)
            self.assertEqual(draft["objective"],"原定义")
            self.assertEqual(draft["tasks"]["save"],state["tasks"]["save"])
            self.assertEqual(draft["retryActions"]["save"],state["retryActions"]["save"])
            self.assertEqual([node["id"] for node in draft["pending"]],["read","save"])
            for field in ("done","events","nodeStates","approvedGates","nodeReceipts","nodeOutputs",
                          "historicalSnapshots","outputDigests","programApproval","pilotAssessments"):
                self.assertFalse(draft.get(field),field)
            self.assertEqual(self.fork(state),dict(result,replayed=True))
        self.assertEqual(self.source(),state)
        self.assertEqual((self.root/"out.txt").read_text("utf-8"),"synthetic")

    def test_forked_local_python_has_a_new_checkpoint_and_still_requires_review(self):
        self.run_analysis()
        state = self.source()
        result = self.fork(state)
        draft = dag.load_workflow_state(self.root,result["workflowId"],include_relay=False)
        step = draft["retryActions"]["means"]
        self.assertTrue(step["requiresHumanApproval"])
        self.assertNotEqual(step["args"]["checkpoint_id"],"average")
        self.assertEqual(dict(step["args"],checkpoint_id="average"),state["tasks"]["means"]["args"])
        self.assertEqual(step["outputs"],["means.csv"])
        self.assertEqual(step["inputs"],["series.csv"])
        self.assertEqual(draft["tasks"]["verify"]["after"],["means"])
        def action(**fields):
            return self.lib.lab_resources(self.pid,"r18-front",dict(
                chat=self.chat,action="workflow-node",workflowId=result["workflowId"],**fields))
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("review bypass")):
            held = action(nodeOp="resume_workflow")
            self.assertEqual(held["topology"]["status"],"awaiting_human_gate")
            action(nodeOp="approve_gate",node="means",executeNow=False)
            review = action(nodeOp="resume_workflow")["programReview"]
            self.assertEqual(review["nodes"][0]["checkpointId"],step["args"]["checkpoint_id"])
        with self.assertRaises(DomainError):
            self.fork(state)

    def test_simultaneous_calls_share_one_fresh_draft(self):
        self.simple_flow()
        state = self.source()
        start = Barrier(2,timeout=15)
        def create():
            start.wait()
            return self.fork(state)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(create) for _ in range(2)]
            replies = [r.result(timeout=25) for r in results]
        self.assertEqual({r["replayed"] for r in replies},{False,True})
        self.assertEqual(len({r["workflowRevision"] for r in replies}),1)
        draft = dag.load_workflow_state(self.root,replies[0]["workflowId"])
        self.assertTrue(draft["tasks"]["input"]["requiresHumanApproval"])

    def test_snapshot_fixture_is_supported_without_copying_private_results(self):
        import json
        import sys
        from workbench import runtime_paths
        from workbench.tests.test_experiment_snapshot import seed_workflow
        self.enterContext(patch.object(runtime_paths,"execution_python",return_value=sys.executable))
        with self.lib.lane_reader(self.pid) as (project,lease,_):
            state = seed_workflow(project,lease,chat=self.chat)
            dag.save_workflow_state(self.root,state)
        result = self.fork(state)
        draft = dag.load_workflow_state(self.root,result["workflowId"])
        self.assertEqual(draft["tasks"]["calculate"]["after"],["read"])
        self.assertEqual(draft["tasks"]["calculate"]["writeScope"],["metrics.json"])
        self.assertNotIn("private stdout",json.dumps(draft))
        self.assertNotIn("private input",json.dumps(draft))
        self.assertFalse(set(draft) & {"nodeReceipts","submissionGeneration","pilotAssessments"})
        self.assertEqual(self.source_for(state["id"]),state)

    def source_for(self, workflow):
        return dag.load_workflow_state(self.root,workflow,include_relay=False)

    def test_python_draft_rejects_unsafe_or_incomplete_program_declarations(self):
        import sys
        from local_experiment_fork import create
        from workbench import runtime_paths
        from workbench.tests.test_experiment_snapshot import seed_workflow
        self.enterContext(patch.object(runtime_paths,"execution_python",return_value=sys.executable))
        with self.lib.lane_reader(self.pid) as (project,lease,_):
            source = seed_workflow(project,lease,chat=self.chat)
            snapshot = experiment_snapshot.capture(project,source,dag.workflow_revision(source))
            self.assertTrue(snapshot["reusable"])
            for field, value in (("use_docker",True), ("use_docker",None), ("checkpoint_retries",1),
                                 ("code",None), ("outputs",[])):
                state = deepcopy(source)
                for section in ("tasks","retryActions"):
                    step = state[section]["calculate"]
                    if field == "outputs":
                        step["outputs"] = value
                    else:
                        step["args"][field] = value
                dag.save_workflow_state(self.root,state)
                with self.subTest(field=field,value=value):
                    with self.assertRaises(DomainError) as caught:
                        create(project,lease,state,dag.workflow_revision(state),"a"*32,snapshot=snapshot)
                    self.assertEqual(caught.exception.code,"experiment_fork_unsupported")
                    self.assertFalse(dag._workflow_file(self.root,"wf_"+"a"*32).exists())
                    self.assertEqual(self.source_for(state["id"]),state)

    def test_output_change_during_build_invalidates_the_verified_snapshot(self):
        import sys
        from workbench import runtime_paths
        from workbench.tests.test_experiment_snapshot import seed_workflow
        from local_experiment_fork import create
        self.enterContext(patch.object(runtime_paths,"execution_python",return_value=sys.executable))
        with self.lib.lane_reader(self.pid) as (project,lease,_):
            state = seed_workflow(project,lease,chat=self.chat)
            dag.save_workflow_state(self.root,state)
            revision = dag.workflow_revision(state)
            expected = experiment_snapshot.capture(project,state,revision)
            self.assertTrue(expected["reusable"])
            build = dag._build_or_merge_workflow_state
            def alter(*args,**kwargs):
                data = build(*args,**kwargs)
                (self.root/"metrics.json").write_bytes(b"{}")
                return data
            with patch.object(dag,"_build_or_merge_workflow_state",side_effect=alter),self.assertRaises(DomainError):
                create(project,lease,state,revision,"a"*32,snapshot=expected)
        self.assertFalse(dag._workflow_file(self.root,"wf_"+"a"*32).exists())

    def test_stale_revision_malformed_intent_and_revoked_lease_cannot_create(self):
        self.simple_flow()
        state = self.source()
        for intent in (True,None,"","b"*31,"../target","F"*32):
            with self.subTest(intent=intent), self.assertRaises(DomainError):
                self.fork(state,intent)
        with self.assertRaises(DomainError):
            self.fork(state,revision="1"*64)
        from local_experiment_fork import create
        with self.lib.lane_reader(self.pid) as (project,lease,_):
            project.leave(lease)
            with self.assertRaises(PermissionError):
                create(project,lease,state,dag.workflow_revision(state),"a"*32,snapshot={})
        dag.save_workflow_state(self.root,dict(state,objective="new source"))
        with self.assertRaises(DomainError):
            self.fork(state)
        self.assertEqual(len(self.rpc("workflows-list")["workflows"]),1)

    def test_revocation_or_source_edit_during_preparation_prevents_publication(self):
        from local_experiment_fork import create
        self.simple_flow()
        state = self.source()
        build = dag._build_or_merge_workflow_state
        with self.lib.lane_reader(self.pid) as (project,lease,_):
            def revoke(*args,**kwargs):
                draft = build(*args,**kwargs)
                project.leave(lease)
                return draft
            with patch.object(dag,"_build_or_merge_workflow_state",side_effect=revoke), self.assertRaises(PermissionError):
                create(project,lease,state,dag.workflow_revision(state),"a"*32,snapshot=experiment_snapshot.capture.return_value)
        def edit(*args,**kwargs):
            draft = build(*args,**kwargs)
            dag.save_workflow_state(self.root,dict(state,objective="edited"))
            return draft
        with patch.object(dag,"_build_or_merge_workflow_state",side_effect=edit), self.assertRaises(DomainError):
            self.fork(state)
        self.assertFalse(dag._workflow_file(self.root,"wf_"+"a"*32).exists())

    def test_blind_lock_entering_before_save_blocks_creation_and_replay(self):
        self.simple_flow()
        state = self.source()
        draft = self.fork(state)
        with patch("workbench.experiment_snapshot.require_access", create=True,
                   side_effect=PermissionError("blind")) as check:
            for intent in ("a"*32, "b"*32):
                with self.subTest(intent=intent),self.assertRaises(PermissionError):
                    self.fork(state,intent)
            self.assertEqual(check.call_count,2)
        self.assertFalse(dag._workflow_file(self.root,"wf_"+"b"*32).exists())
        self.assertEqual(dag.workflow_revision(self.source_for(draft["workflowId"])),draft["workflowRevision"])

    def test_same_intent_never_merges_a_changed_draft_or_a_different_source(self):
        self.simple_flow()
        state = self.source()
        result = self.fork(state)
        target = result["workflowId"]
        original = self.source_for(target)
        modified = dict(original,objective="user edited")
        dag.save_workflow_state(self.root,modified)
        with self.assertRaises(DomainError):
            self.fork(state)
        self.assertEqual(self.source_for(target),modified)
        dag.save_workflow_state(self.root,original)
        changed = dict(state,objective="new version")
        dag.save_workflow_state(self.root,changed)
        with self.assertRaises(DomainError):
            self.fork(changed)
        self.assertEqual(self.source_for(target),original)
        with patch.object(dag,"workflow_lock",side_effect=AssertionError("recursive lock")):
            with self.assertRaises(DomainError):
                self.fork(original)

    def test_target_with_orphaned_receipts_cannot_be_recreated(self):
        self.simple_flow()
        state = self.source()
        with self.lib.lane_reader(self.pid) as (project,lease,_), project.transaction(write=True) as db:
            db.execute("INSERT INTO dag_operations(op,wf,node,epoch,state) VALUES(?,?,'input',0,'done')",
                       ("unrelated","wf_"+"a"*32))
        with self.assertRaises(DomainError):
            self.fork(state)
        self.assertFalse(dag._workflow_file(self.root,"wf_"+"a"*32).exists())

    def test_checkpoint_distinguishes_missing_from_malformed_or_mismatched(self):
        from local_experiment_fork import checkpoint
        with self.lib.lane_reader(self.pid) as (project,lease,_):
            self.assertIsNone(checkpoint(project,"missing"))
            for name in ("../series","nested/series",None):
                with self.subTest(name=name),self.assertRaises(DomainError):
                    checkpoint(project,name)
            path=dag._workflow_file(self.root,"series")
            for payload in (b'{"id":"other"}', b'[]', b'{"id":null,"id":"series"}', b'broken'):
                path.write_bytes(payload)
                with self.subTest(payload=payload),self.assertRaises(DomainError):
                    checkpoint(project,"series")
            with patch("workbench.rule_files.read",return_value=("unavailable",None)):
                with self.assertRaises(DomainError):
                    checkpoint(project,"series")

    def test_no_checkpoint_is_inherited_even_if_destination_has_an_old_slot(self):
        from hashlib import sha256
        from workbench import dag_receipts
        self.run_analysis()
        target = "wf_"+"a"*32
        name = dag_receipts.digest([target,"means","average"])
        slot = self.root/".sciauto-progress"/(sha256(name.encode()).hexdigest()+".bin")
        slot.parent.mkdir(exist_ok=True)
        slot.write_bytes(b"old state")
        with self.assertRaises(DomainError):
            self.fork(self.source())
        self.assertEqual(slot.read_bytes(),b"old state")
        self.assertFalse(dag._workflow_file(self.root,target).exists())

    def test_unknown_tools_gates_overrides_and_ambiguous_results_rejected(self):
        self.simple_flow()
        baseline = self.source()
        def replace_tool(state,tool):
            for field in ("tasks","retryActions"):
                state[field]["input"]["tool"]=tool
        def unbounded_write(state):
            for field in ("tasks","retryActions"):
                state[field]["input"]["writeScope"]=["*"]
        for mutation in (
            lambda s: replace_tool(s,"sciauto_run_command"),
            lambda s: replace_tool(s,"sciauto_run_python"),
            lambda s: s.update(pilotGates={"check":{"node":"input"}}),
            lambda s: s.update(status="ready"),
            lambda s: s.update(skippedNodes=["check"]),
            lambda s: s.update(nodeStates={"check":"effect_unknown"}),
            lambda s: s.update(pending=[s["retryActions"]["check"]]),
            lambda s: s["nodeReceipts"].pop("check"),
            lambda s: s["retryActions"]["input"].update(args={"path":"other.txt"}),
            lambda s: s["tasks"]["input"]["args"].update(secret="unsafe"),
            lambda s: s["tasks"]["input"].update(writeScope=["*"]),
            unbounded_write,
        ):
            state=deepcopy(baseline)
            mutation(state)
            dag.save_workflow_state(self.root,state)
            with self.subTest(mutation=mutation),self.assertRaises(DomainError):
                self.fork(state)
        self.assertFalse(dag._workflow_file(self.root,"wf_"+"a"*32).exists())
