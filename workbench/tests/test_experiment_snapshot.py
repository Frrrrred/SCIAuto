"""Synthetic, non-executing DAG receipts on disposable local projects."""
from copy import deepcopy
from contextlib import closing
from hashlib import sha256
import json
import sqlite3
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import dag_executor as dag, dag_receipts, program_checkpoint, runtime_paths, workflow_evidence
from workbench.project import Project
from workbench.tools_pkg.execution_receipt import launcher_path_digest


def _commit(project, lease, state, key, result):
    step = dag._resolved_step(state["retryActions"][key], state)
    version, inputs = dag._input_identity(project.path, step, state, with_hashes=True)
    scope = dag._step_access(step, state)
    with project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        for statement in dag_receipts.TABLES:
            db.execute(statement)
        claim = dag_receipts.claim(db, state["id"], key, 0, version, scope["write"], list(inputs))
        if claim["mode"] != "dispatch":
            raise ValueError("A fresh test workflow ID is required")
        stored = dag_receipts.record(db, claim, dict(result, inputSha=version, inputDigests=inputs), "done")
    dag._project_node(state, None, step, stored, None)


def seed_workflow(project, lease, *, workflow="wf_result", chat="", code=None, source="data.json",
                  output="metrics.json", seed=7, output_bytes=None, runtime=None):
    """Populate real operation tables and the checkpoint view; never run the example program."""
    if not (project.path / source).is_file():
        (project.path / source).write_bytes(b'{"score": 80.2}')
    if output_bytes is None:
        output_bytes = json.dumps(dict(metric="accuracy", unit="%", value=80.2, split="test", datasetPath=source,
                                       sample="fixed", independentUnit="subject", uncertaintyRule="fixed cohort",
                                       baseline="reference")).encode()
    (project.path / output).write_bytes(output_bytes)
    if code is None:
        code = (f"import json\nseed = {seed}\ndata = json.load(open({source!r}))\n"
                f"json.dump({json.loads(output_bytes)!r}, open({output!r}, 'w'))")
    read = dict(id="read", tool="sciauto_read_file", title="Read", args=dict(path=source), after=[])
    args = dict(code=code, checkpoint_id="evaluate", checkpoint_inputs=[source], timeout_sec=30, use_docker=False)
    run = dict(id="calculate", tool="sciauto_run_python", title="Evaluate", args=args, after=["read"],
               inputs=[source], outputs=[output], writeScope=[output])
    state = dict(id=workflow, actor=lease.sid, chatId=chat, ledgerVersion=1, spec={"workflow":"agent"},
                 status="complete", objective="Synthetic comparison", done=[], events=[], pending=[], nodeEpochs={},
                 nodeReceipts={}, nodeStates={}, historicalSnapshots={}, outputDigests={}, nodeOutputs={})
    dag._merge_tasks(state, [read, run])
    _commit(project, lease, state, "read", dict(ok=True, path=source, content="private input",
                                              sourceSha256=sha256((project.path / source).read_bytes()).hexdigest()))
    program = program_checkpoint.prepare(project.path, "python", args)
    exe = runtime_paths.execution_python()
    facts = dict(language="python", version=".".join(map(str, sys.version_info[:3])), timeoutSec=30,
                 inputSha256=sha256(program.code.encode()).hexdigest(), elapsedMs=12,
                 launcherPathSha256=launcher_path_digest(exe), launcherStamp=runtime_paths.python_launcher_stamp(exe))
    result = dict(ok=True, exitCode=0, stdout="private stdout", stderr="", transport="host", executor="local",
                  runtime=facts if runtime is None else runtime, outputDigests={output:sha256(output_bytes).hexdigest()},
                  checkpoint=dict(id="evaluate", sequence=0, resumeAttempted=False, resumed=False,
                                  saved=False, retryCount=0, retries=[], retryLimit=0))
    _commit(project, lease, state, "calculate", result)
    return state


class ExperimentSnapshot(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.project = self.enterContext(Project.create(base / "合成 实验"))
        self.lease = self.project.enter()
        self.addCleanup(self.project.leave, self.lease)
        self.enterContext(patch.object(runtime_paths, "execution_python", return_value=sys.executable))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no scripts or package probes")))

    def capture(self, state):
        from workbench import experiment_snapshot
        return experiment_snapshot.capture(self.project, state, dag.workflow_revision(state))

    def test_current_receipts_are_verified_without_dispatch(self):
        state = seed_workflow(self.project, self.lease)
        before = deepcopy(state)
        evidence = workflow_evidence.report(self.project, state, dag.workflow_revision(state), full=True)
        self.assertEqual(evidence["status"], "verified", evidence)
        manifest = self.capture(state)
        self.assertEqual(manifest["status"], "verified", manifest)
        self.assertTrue(manifest["reusable"])
        self.assertRegex(manifest["fingerprint"], "^[a-f0-9]{64}$")
        self.assertEqual(manifest["nodes"][1]["parameters"], {"seed":7})
        metric, = manifest["metrics"]
        self.assertEqual((metric["metric"], metric["value"]), ("accuracy", "80.2"))
        serialized = json.dumps(manifest, ensure_ascii=False)
        for secret in ("private stdout", "private input", "json.dump", str(self.project.path), sys.executable):
            self.assertNotIn(secret, serialized)
        self.assertEqual(state, before)

    def test_inputs_outputs_and_downstream_are_rechecked(self):
        state = seed_workflow(self.project, self.lease)
        path = self.project.path / "data.json"
        original = path.read_bytes()
        path.write_bytes(b"changed")
        changed = self.capture(state)
        self.assertEqual(changed["status"], "changed")
        self.assertEqual(changed["changedNodes"], ["read", "calculate"])
        self.assertFalse(changed["reusable"])
        self.assertEqual(changed["metrics"], [])
        path.write_bytes(original)
        (self.project.path / "metrics.json").unlink()
        missing = self.capture(state)
        self.assertEqual(missing["changedNodes"], ["calculate"])
        self.assertIn(dict(node="calculate", role="output", path="metrics.json", status="missing"), missing["changes"])

    def test_failed_partial_old_or_unconfirmed_records_do_not_give_reuse_credit(self):
        state = seed_workflow(self.project, self.lease)
        for extra, expected in ((dict(status="failed"), "failed"), (dict(status="blocked", nodeStates={"read":"failed"}), "failed"),
                                (dict(status="ready"), "incomplete"), (dict(ledgerVersion=0), "unverified"),
                                (dict(nodeReceipts={}), "unverified"), (dict(done=["read"]), "unverified")):
            with self.subTest(extra=extra):
                result = self.capture({**state, **extra})
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["reusable"])
                self.assertIsNone(result["fingerprint"])
        with self.project.transaction(write=True) as db:
            db.execute("UPDATE dag_operations SET state='failed' WHERE node='calculate'")
        self.assertFalse(self.capture(state)["reusable"])

    def test_launcher_drift_and_unrecorded_package_scope(self):
        state = seed_workflow(self.project, self.lease)
        with patch.object(runtime_paths, "python_launcher_stamp", return_value="1"*64):
            result = self.capture(state)
        self.assertEqual(result["status"], "changed")
        self.assertFalse(result["reusable"])
        self.assertIn("calculate",result["changedNodes"])
        missing = seed_workflow(self.project, self.lease, workflow="other", runtime={"language":"python"})
        ref = self.capture(missing)
        self.assertTrue(ref["reusable"], ref)
        self.assertIn("环境", ref["reason"])

    def test_identical_specs_have_same_candidate_key_but_seed_or_code_changes_do_not(self):
        def fingerprint(key, seed):
            result = self.capture(seed_workflow(self.project,self.lease,workflow=key,seed=seed))
            self.assertTrue(result["reusable"], result)
            return result["fingerprint"]
        first = fingerprint("wf_one",7)
        self.assertEqual(first, fingerprint("wf_two",7))
        self.assertNotEqual(first, fingerprint("wf_three",8))

    def test_only_unambiguous_safe_constants_are_projected(self):
        code = ("seed = 123\nseed = 5\nlr: float = 0.002\nthreshold = -1\nshuffle = False\n"
                "epochs = 2**3\nalpha = -threshold\nbeta = 1e400\nsteps = 99999999999999999999\n"
                "api_key = 'never expose me'\nx = open('data.json').read()\nopen('metrics.json','w').write(x)")
        manifest = self.capture(seed_workflow(self.project, self.lease, code=code))
        self.assertTrue(manifest["reusable"], manifest)
        self.assertNotIn("never expose", json.dumps(manifest))
        self.assertEqual(manifest["nodes"][1]["parameters"], {"lr":0.002, "threshold":-1, "shuffle":False})

    def test_revision_and_declaration_boundaries(self):
        from workbench import experiment_snapshot
        state = seed_workflow(self.project, self.lease)
        bad = experiment_snapshot.capture(self.project, state, "0"*64)
        self.assertEqual(bad["status"], "unverified")
        for extra in (dict(id="../escape"), dict(pending=["calculate"]), dict(ledgerVersion=True),
                      dict(id=None), dict(runningNodes=["read"])):
            with self.subTest(extra=extra):
                self.assertFalse(self.capture({**state, **extra})["reusable"])
        state["tasks"]["calculate"]["args"]["code"] = "pass"
        self.assertFalse(self.capture(state)["reusable"])

    def test_malformed_runtime_or_secret_path_never_disclosed(self):
        for i, fact in enumerate((dict(launcherStamp="private"), dict(inputSha256="0"*64),
                                  dict(timeoutSec=True), dict(packageRevision="private"),
                                  dict(version="C:/private/path"))):
            with self.subTest(fact=fact):
                state = seed_workflow(self.project, self.lease, workflow=f"bad{i}", runtime=dict(fact, language="python"))
                manifest = self.capture(state)
                self.assertFalse(manifest["reusable"])
                self.assertNotIn("private", json.dumps(manifest))
        hidden = self.capture(seed_workflow(self.project, self.lease, workflow="hidden", output="credentials.json"))
        self.assertFalse(hidden["reusable"])
        self.assertNotIn("credentials", json.dumps(hidden))

    def test_receipt_cannot_change_while_projecting_metrics(self):
        state = seed_workflow(self.project, self.lease)

        def invalidate(project, nodes):
            with project.transaction(write=True) as db:
                db.execute("UPDATE dag_operations SET state='failed' WHERE node='calculate'")
            return []

        with patch("workbench.experiment_comparison.collect_metrics", side_effect=invalidate):
            self.assertFalse(self.capture(state)["reusable"])

    def test_unsettled_write_blocks_reference(self):
        state = seed_workflow(self.project, self.lease)
        with self.project.transaction(write=True) as db:
            pending = dag_receipts.claim(db, "other", "writer", 0, "a"*64, ["metrics.json"], [])
        self.assertEqual(pending["mode"], "dispatch")
        self.assertFalse(self.capture(state)["reusable"])

    def test_disagreeing_file_read_and_dag_receipt_are_not_reusable(self):
        record = dag_receipts.record

        def replace_source_digest(db, claim, result, status):
            if "sourceSha256" in result:
                result["sourceSha256"] = "e"*64
            return record(db, claim, result, status)

        with patch.object(dag_receipts, "record", side_effect=replace_source_digest):
            state = seed_workflow(self.project, self.lease)
        self.assertFalse(self.capture(state)["reusable"])

    def test_auxiliary_write_must_match_declared_content_and_be_unique(self):
        for i, (name, content, expected) in enumerate((("extra.txt", "notes", True),
                                                       ("extra.txt", "replacement", False),
                                                       ("metrics.json", None, False))):
            with self.subTest(name=name, content=content):
                state = seed_workflow(self.project, self.lease, workflow=f"extra{i}")
                path = self.project.path / name
                if content is None:
                    content = expected_text = path.read_text(encoding="utf8")
                else:
                    expected_text = "notes"
                    path.write_bytes(content.encode())
                write = dict(id="notes", tool="sciauto_write_file", title="Notes", after=["calculate"],
                             args=dict(path=name, content=expected_text), outputs=[name], writeScope=[name])
                dag._merge_tasks(state, [state["retryActions"]["calculate"], write])
                _commit(self.project, self.lease, state, "notes", dict(ok=True, path=name,
                        outputDigests={name:sha256(path.read_bytes()).hexdigest()}))
                result = self.capture(state)
                self.assertEqual(result["reusable"], expected, result)
                if expected:
                    self.assertNotIn(expected_text, json.dumps(result["nodes"][-1]["outputs"]))

    def test_secret_like_identifiers_are_never_projected(self):
        fake = "ghp_" + "Z"*30
        state = seed_workflow(self.project, self.lease, workflow=fake)
        result = self.capture(state)
        self.assertNotIn(fake, json.dumps(result))
        self.assertFalse(result["reusable"])

    def test_runtime_facts_are_whitelisted_and_change_candidate_identity(self):
        keys = []
        for i, revision in enumerate(("a"*64, "b"*64, "0"*64)):
            runtime = dict(language="python", packageRevision=revision, env=dict(TOKEN="hidden"), callId="hidden")
            state = seed_workflow(self.project, self.lease, workflow=f"env{i}", runtime=runtime)
            manifest = self.capture(state)
            self.assertTrue(manifest["reusable"], manifest)
            self.assertNotIn("hidden", json.dumps(manifest))
            keys.append(manifest["fingerprint"])
        self.assertEqual(len(set(keys)), 3)
        drift = self.capture(seed_workflow(self.project, self.lease, workflow="deadline",
                                           runtime=dict(language="python", timeoutSec=15)))
        self.assertEqual(drift["status"], "changed")
        self.assertEqual(drift["changedNodes"], ["calculate"])

    def test_output_cannot_change_while_projecting_metrics(self):
        state = seed_workflow(self.project, self.lease)

        def change(project, nodes):
            (project.path / "metrics.json").write_bytes(b"{}")
            return [{"metric":"outdated"}]

        with patch("workbench.experiment_comparison.collect_metrics", side_effect=change):
            result = self.capture(state)
        self.assertFalse(result["reusable"])
        self.assertFalse(result["metrics"])

    def test_partial_or_contradictory_compute_receipts_fail_closed(self):
        record = dag_receipts.record

        def amend(db, claim, result, status):
            if "runtime" in result:
                if replacement:
                    result.update(replacement)
                else:
                    result.pop("inputDigests")
            return record(db, claim, result, status)

        for i, replacement in enumerate(({}, dict(exitCode=False), dict(ok=1), dict(effectUnknown=True),
                                         dict(transport="project_rpc"), dict(outputDigests={}), dict(executor="docker"))):
            with self.subTest(replacement=replacement), patch.object(dag_receipts, "record", side_effect=amend):
                state = seed_workflow(self.project, self.lease, workflow=f"bad{i}")
                self.assertFalse(self.capture(state)["reusable"])

    def test_require_access_rejects_blind_or_damaged_ledgers_without_creating_one(self):
        from workbench import experiment_snapshot, provenance
        ledger = self.project.path / ".sciauto" / "provenance.sqlite3"
        experiment_snapshot.require_access(self.project)
        self.assertFalse(ledger.exists())
        with patch.dict(provenance._INPROC_BLIND_LOCKS, {provenance._ctrl_key(ledger): {"holdout": ()}}):
            with self.assertRaisesRegex(PermissionError, "盲"):
                experiment_snapshot.require_access(self.project)
        with patch("workbench.memory_sources.ledger_expected", return_value=True):
            with self.assertRaisesRegex(PermissionError, "盲"):
                experiment_snapshot.require_access(self.project)
        self.assertFalse(ledger.exists())
        with closing(sqlite3.connect(ledger)) as db:
            with self.assertRaisesRegex(PermissionError, "盲"):
                experiment_snapshot.require_access(self.project)
            db.execute("CREATE TABLE blind_locks(path TEXT, locked INTEGER)")
            experiment_snapshot.require_access(self.project)
            db.execute("INSERT INTO blind_locks VALUES ('masked.json',1)")
            db.commit()
            with self.assertRaisesRegex(PermissionError, "盲"):
                experiment_snapshot.require_access(self.project)
