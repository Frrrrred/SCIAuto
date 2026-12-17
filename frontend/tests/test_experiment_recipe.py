"""Offline recipe decisions over synthetic operation receipts. Never dispatch."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from release.tests import candidate_session
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag, dag_receipts, experiment_snapshot, program_checkpoint, runtime_paths
from workbench.project import Project
from workbench.tests.test_experiment_snapshot import seed_workflow
import local_experiment_fork as fork
import local_experiment_recipe as recipe


class Recipe(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = self.enterContext(Project.create(base / "临时 实验"))
        self.lease = self.project.enter()
        self.addCleanup(self.project.leave, self.lease)
        self.enterContext(patch.object(runtime_paths, "execution_python", return_value=sys.executable))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no probes")))
        self.enterContext(patch.object(agent_tools, "execute_tool", side_effect=AssertionError("no dispatch")))
        self.source = seed_workflow(self.project, self.lease, chat="b"*32)
        self.snapshot, self.draft = self.fork(self.source)
        self.prepare = program_checkpoint.prepare
        self.enterContext(patch.object(program_checkpoint, "prepare", side_effect=AssertionError("no preparation")))

    def fork(self, source):
        revision = dag.workflow_revision(source)
        snapshot = experiment_snapshot.capture(self.project, source, revision)
        self.assertEqual(snapshot["status"], "verified", snapshot)
        draft = fork._fresh(self.project, self.lease, source, revision, "wf_"+"a"*32)
        return snapshot, draft

    def edit(self, key="calculate", *, args=None, **fields):
        nodes = [fork._declaration(self.draft, node) for node in self.draft["tasks"]]
        node = next(node for node in nodes if node["id"] == key)
        node.update(fields)
        node["args"].update(args or {})
        draft = {k: v for k, v in self.draft.items() if k not in ("tasks", "retryActions", "pending")}
        dag._merge_tasks(draft, nodes)
        dag._rebuild_topological_pending(draft)
        return draft

    def compare(self, draft):
        return recipe.differences(draft, self.source, self.snapshot)

    def reject(self, draft):
        before = deepcopy(draft)
        with self.assertRaises(DomainError) as caught:
            recipe.require_draft(self.project, draft)
        self.assertEqual(caught.exception.code, "experiment_draft_invalid")
        self.assertEqual(caught.exception.http_status, 409)
        self.assertEqual(draft, before)

    def test_pristine_fork_and_manual_draft_do_not_change_project_or_evidence(self):
        self.assertNotEqual(self.draft["tasks"]["calculate"]["args"]["checkpoint_id"], "evaluate")
        states = deepcopy((self.draft, self.source, self.snapshot))
        before = set(self.project.path.rglob("*"))
        self.assertIsNone(recipe.require_draft(self.project, self.draft))
        self.assertEqual(recipe.match(self.draft, self.snapshot), "candidate")
        self.assertEqual(self.compare(self.draft), [])
        self.assertEqual((self.draft, self.source, self.snapshot), states)
        self.assertEqual(set(self.project.path.rglob("*")), before)
        titled = self.edit(title="another title", requiresHumanApproval=False)
        titled.pop("creationDigest")
        titled.update(id="manual", objective="description")
        self.assertIsNone(recipe.require_draft(self.project, titled))
        self.assertEqual(self.compare(titled), [])

    def test_ready_alone_never_proves_pristine(self):
        cases = dict(status="complete", ledgerVersion=True, spec={"workflow":"other"}, actor="", chatId="",
                     approvedGates={"read": {}}, done=["read"], events=[{}], historicalSnapshots={"read": []},
                     nodeOutputs={"read": {}}, nodeStates={"read": "ready"}, outputDigests={"calculate": {}},
                     nodeEpochs={"read": 1}, nodeReceipts={"read": {}}, programApproval={}, runningNodes=["read"],
                     skippedNodes=["read"], pilotGates={}, unknown="secret", pending=[], creationDigest="private")
        for field, value in cases.items():
            with self.subTest(field=field):
                self.reject(self.draft | {field:value})
        for field in ("events", "tasks", "retryActions", "nodeOutputs", "done", "pending"):
            with self.subTest(missing=field):
                self.reject({key:value for key,value in self.draft.items() if key!=field})

    def test_disagreement_between_any_of_three_declarations_blocks(self):
        for view in ("tasks", "retryActions", "pending"):
            draft = deepcopy(self.draft)
            node = draft[view][1] if view=="pending" else draft[view]["calculate"]
            node["args"]["timeout_sec"] = True
            self.reject(draft)
        self.reject(self.draft | dict(pending=self.draft["pending"][::-1]))
        self.reject(self.draft | dict(pending=self.draft["pending"]*2))
        self.reject(self.draft | dict(retryActions=self.draft["retryActions"] | dict(extra={})))
        for changes in (dict(after=["calculate"]), dict(after=["missing"]), dict(extra="payload"),
                        dict(outputs=["other.json"]), dict(requiresHumanApproval=1)):
            draft = deepcopy(self.draft)
            draft["tasks"]["calculate"].update(changes)
            self.reject(draft)

    def test_old_and_new_checkpoint_slots_cannot_be_reused(self):
        name = self.draft["tasks"]["calculate"]["args"]["checkpoint_id"]
        key = sha256(name.encode()).hexdigest()+".bin"
        for prefix in (".sciauto-progress/", ".sciauto-progress-"):
            path = self.project.path/(prefix+key)
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"private checkpoint")
            self.reject(self.draft)
            self.assertEqual(path.read_bytes(), b"private checkpoint")
            path.unlink()

    def test_malformed_arguments_or_unbounded_output_rejected(self):
        for args in (dict(checkpoint_id="../x"), dict(use_docker=True), dict(checkpoint_retries=1),
                     dict(timeout_sec=True), dict(code=""), dict(checkpoint_inputs=["../secret"]), dict(opaque=True)):
            with self.subTest(field=tuple(args)):
                self.reject(self.edit(args=args))
        self.reject(self.edit(writeScope=["*"]))
        self.reject(self.edit(outputs=[]))
        self.reject(self.edit("read", args=dict(path=".sciauto/project.sqlite3")))
        for invalid in (dict(page=False), dict(start_line=2, end_line=1), dict(display_decimals=16)):
            self.reject(self.edit("read", args=invalid))
        self.assertTrue(recipe.supported(self.edit("read", args=dict(start_line=1, end_line=2))))

    def test_shortlist_is_not_approval_of_parameters_or_scope(self):
        cases = [
            (self.edit(args=dict(code="print('new')")), "similar", "code"),
            (self.edit(inputs=["other.csv"]), "similar", "inputs"),
            (self.edit(outputs=["another.json"]), "similar", "outputs"),
            (self.edit("read", args=dict(path="new.csv")), "similar", "inputs"),
            (self.edit(args=dict(timeout_sec=30.0)), "candidate", "parameters"),
            (self.edit(args=dict(checkpoint_retries=0)), "candidate", "parameters"),
            (self.edit(writeScope=["new.json"]), "candidate", "scope"),
            (self.edit(after=[]), "candidate", "dependencies"),
        ]
        for draft, approximation, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(recipe.match(draft,self.snapshot), approximation)
                self.assertIn(reason, self.compare(draft))
        changed = deepcopy(self.snapshot)
        changed["nodes"][0]["tool"] = "sciauto_write_file"
        self.assertIsNone(recipe.match(self.draft, changed))
        self.assertIn("structure", recipe.differences(self.draft, self.source, changed))
        for change in (dict(status="changed"), dict(reusable=False), dict(nodes=[]), dict(nodes=changed["nodes"]*2)):
            self.assertIsNone(recipe.match(self.draft, self.snapshot | change))

    def test_dynamic_or_inconsistent_evidence_is_never_identical(self):
        dynamic = self.edit(args=dict(code="print('{{nodes.read.output.content}}')"))
        self.assertIn("template", self.compare(dynamic))
        for key, value in (("workflowId","other"),("workflowRevision","0"*64),("status","changed")):
            self.assertTrue(recipe.differences(self.draft,self.source,self.snapshot | {key:value}))
        changed = deepcopy(self.snapshot)
        changed["nodes"][1]["argsSha256"] = "0"*64
        self.assertTrue(recipe.differences(self.draft,self.source,changed))
        for field in ("retryActions", "tasks"):
            broken = deepcopy(self.source)
            broken[field]["calculate"]["args"]["code"] = "private"
            self.assertTrue(recipe.differences(self.draft,broken,self.snapshot))

    def test_independent_source_and_draft_invariants_not_masked_by_revision_mismatch(self):
        for change in (dict(pending=[{}]), dict(pilotGates={"calculate": {}}), dict(status="ready")):
            history = self.source | change
            evidence = self.snapshot | dict(workflowRevision=dag.workflow_revision(history))
            self.assertIn("unsupported", recipe.differences(self.draft,history,evidence))
        for field in ("actor", "chatId"):
            self.assertIn("scope", self.compare(self.draft | {field:"other"}))
        self.assertTrue(self.compare(self.draft | dict(pending=[])))

    def test_raw_dynamic_whitespace_and_file_write_contracts(self):
        write = dict(tool="sciauto_write_file", outputs=["note.txt"])
        draft = self.edit("read", args=dict(path="note.txt",content="original"), **write)
        self.assertIsNone(recipe.require_draft(self.project, draft))
        self.reject(self.edit("read", args=dict(path="other.txt",content="wrong"), **write))
        for whitespace in ("\t", "\n", " \n\t"):
            template = "{{" + whitespace + "nodes.read.output.content" + whitespace + "}}"
            self.assertIn("template", self.compare(self.edit(args=dict(code=template))))
            write_step = dict(id="write",args=dict(content=template),**write)
            self.assertTrue(recipe._dynamic(write_step))

    def test_supported_is_only_a_preview_and_never_inspects_slots(self):
        with patch.object(fork, "_check_slots", side_effect=AssertionError("unexpected slot read")):
            self.assertIs(recipe.supported(self.draft), True)
            self.assertIs(recipe.supported(self.source), False)
            self.assertIs(recipe.supported({}), False)
            for tool in ("sciauto_run_r", "sciauto_read_file"):
                state = self.edit(tool=tool)
                self.assertIs(recipe.supported(state), False)
            one = deepcopy(self.draft)
            for field in ("tasks", "retryActions"):
                del one[field]["read"]
            one["pending"].pop(0)
            self.assertFalse(recipe.supported(one))

    def test_resumed_or_retried_history_cannot_certify_a_clean_run(self):
        for change in (dict(resumed=True), dict(resumeAttempted=True), dict(resumedAfterInterruption=True),
                       dict(retryCount=1), dict(retries=[{}]), dict(retryCount=False), dict(id="other")):
            history = deepcopy(self.source)
            result = dag._current_result(history, "calculate")
            result["checkpoint"].update(change)
            history["nodeReceipts"]["calculate"]["resultSha"] = dag_receipts.digest(result)
            snapshot = self.snapshot | dict(workflowRevision=dag.workflow_revision(history))
            with self.subTest(field=tuple(change)):
                self.assertTrue(recipe.differences(self.draft, history, snapshot))

    def test_variant_declarations_with_real_candidate_script_but_synthetic_receipt(self):
        program = candidate_session.program("variant_run", 3)
        source, output = program["inputs"][0], program["outputs"][0]
        (self.project.path/source).write_bytes(candidate_session.INPUT)
        with patch.object(program_checkpoint, "prepare", self.prepare):
            history = seed_workflow(self.project, self.lease, workflow="variant_run", chat="b"*32,
                                    source=source, output=output, code=program["args"]["code"])
        snapshot, draft = self.fork(history)
        self.assertIsNone(recipe.require_draft(self.project, draft))
        self.assertEqual(recipe.match(draft, snapshot), "candidate")
        self.assertEqual(recipe.differences(draft, history, snapshot), [])
