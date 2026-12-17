"""Duplicate detection through the real desktop boundary on disposable projects."""
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_experiments
from workbench import dag_executor as dag, experiment_snapshot


class Reuse(TestCase):
    setUp = test_experiments.History.setUp
    call = test_experiments.History.call
    request = test_experiments.History.request
    seed = test_experiments.History.seed

    def prepare(self, **options):
        self.original = self.seed(**options)
        self.version = self.call("record", **self.original)["item"]["id"]
        fork = self.call("fork", versionId=self.version, intent="a"*32)
        self.draft = {k: fork[k] for k in self.original}
        self.query = dict(self.draft, versionId=self.version)

    def topology(self):
        return self.lib.lab_resources(self.pid, "r18-front", dict(self.draft, chat=self.chat, action="workflow-topology"))

    def facts(self):
        with self.lib.lane_reader(self.pid) as (project, _, _), project.transaction() as db:
            files = [self.root/name for name in ("data.json","metrics.json")]
            files.extend((self.root/".sciauto"/"workflows").glob("*.json"))
            return ([(file.name, file.read_bytes(), file.stat().st_mtime_ns) for file in sorted(files)],
                    list(map(tuple, db.execute("SELECT * FROM dag_operations ORDER BY op"))),
                    list(map(tuple, db.execute("SELECT * FROM experiment_versions ORDER BY id"))))

    def test_automatic_preview_scans_snapshots_only_and_reference_never_executes(self):
        self.prepare()
        before = self.facts()
        self.assertIs(self.topology()["hasExperimentHistory"], True)
        with patch.object(experiment_snapshot, "capture", side_effect=AssertionError("no background hashing")):
            found = self.call("candidates", **self.draft)
        self.assertEqual((found["offset"], found["limit"], found["total"], found["scanned"]), (0,20,1,1))
        candidate, = found["items"]
        self.assertEqual((candidate["workflowId"],candidate["match"],candidate["versionId"]),
                         ("example","candidate",self.version))
        with patch("workbench.program_checkpoint.prepare", side_effect=AssertionError("no preparation")), \
             patch("subprocess.Popen", side_effect=AssertionError("no execution")):
            checked = self.call("assess", **self.query)
            self.assertEqual(checked["status"],"eligible",checked)
            self.assertEqual(checked["reasons"],[])
            self.assertEqual(checked["cost"],dict(computations=1,historicalMs=12))
            self.assertNotIn("reference", checked)
            self.assertRegex(checked["reviewId"],"^[a-f0-9]{64}$")
            ref = self.call("cite", **self.query, reviewId=checked["reviewId"], purpose="reference")
        self.assertEqual({k: ref[k] for k in checked}, checked)
        metric, = checked["metrics"]
        self.assertEqual(checked["sourceWorkflowRevision"], self.original["workflowRevision"])
        output, = checked["outputs"]
        self.assertEqual((output["node"],output["role"],output["sha256"]),("calculate","compute",metric["sourceSha256"]))
        self.assertIn("  来源 "+metric["sourceSha256"],ref["reference"])
        self.assertEqual((metric["node"],metric["metric"],metric["unit"]),("calculate","accuracy","%"))
        for key, value in (("split","test"),("sample","fixed")):
            self.assertEqual(metric[key+"Sha256"],sha256(json.dumps(value).encode()).hexdigest())
        self.assertEqual(metric["datasetSha256"],sha256((self.root/"data.json").read_bytes()).hexdigest())
        for token in [*self.query.values(),self.original["workflowRevision"],"未独立复现","metrics.json",
                      ref["outputs"][0]["sha256"],*(metric[k+"Sha256"] for k in ("dataset","split","sample"))]:
            self.assertIn(token,ref["reference"])
        for secret in ("private input","private stdout","json.dump","fixed cohort",str(self.root)):
            self.assertNotIn(secret,json.dumps([found,checked,ref],ensure_ascii=False))
        self.assertEqual(self.facts(),before)

    def test_incompatible_scope_intent_revision_and_review_fail_closed(self):
        self.prepare()
        token = self.call("assess", **self.query)["reviewId"]
        request = dict(self.query,reviewId=token,purpose="reference")
        for change, status in ((dict(reviewId="0"*64),409),(dict(purpose="replicate"),422),
                               (dict(executeNow=True),422),(dict(workflowRevision="f"*64),409),
                               (dict(versionId="1"*64),404),(dict(chat=self.lib.new_chat(self.pid)["id"]),409)):
            with self.subTest(change=change):
                self.call("cite", **(request|change),status=status)
        self.call("candidates", **self.draft, offset=True,status=422)
        self.call("assess", **self.query, sample="all",status=422)
        self.call("cite", **self.query,status=422)
        self.call("candidates", **self.original,status=409)
        second = self.call("fork", versionId=self.version,intent="b"*32)
        self.call("cite", **(request|{k:second[k] for k in self.draft}),status=409)
        with patch.object(experiment_snapshot,"_locked",return_value=True):
            self.assertFalse(self.topology().get("hasExperimentHistory"))
            for op, args in (("candidates",self.draft),("assess",self.query),("cite",request)):
                self.call(op, **args,status=403)

    def test_changed_inputs_outputs_and_launcher_invalidate_even_after_review(self):
        self.prepare()
        request = dict(self.query,reviewId=self.call("assess", **self.query)["reviewId"],purpose="reference")
        for name in ("data.json","metrics.json"):
            path = self.root/name
            original = path.read_bytes()
            path.write_bytes(b"different")
            self.denied("changed","upstream",request)
            path.write_bytes(original)
        with patch("workbench.runtime_paths.python_launcher_stamp",return_value="a"*64):
            self.denied("changed","runtime",request)
        (self.root/".sciauto"/"workflows"/"example.json").write_bytes(b"{}")
        self.denied("unverified","evidence",request)

    def denied(self, status, reason, request):
        reply = self.call("assess", **self.query)
        self.assertEqual((reply["status"],reply["reasons"]),(status,[reason]),reply)
        self.assertIsNone(reply["reviewId"])
        self.assertEqual([reply["metrics"],reply["outputs"]],[[],[]])
        self.assertEqual(reply["cost"],dict(computations=0,historicalMs=None))
        self.assertNotIn("reference",self.call("cite", **request,status=409))

    def test_missing_measurement_does_not_authorize_inferred_sample(self):
        self.prepare(output_bytes=b'{"value": 5, "metric": "precision"}')
        self.denied("unverified","coverage",dict(self.query,purpose="reference",reviewId="0"*64))

    def test_corrupt_ledger_or_dispatched_draft_never_produces_reference(self):
        self.prepare()
        request = dict(self.query,reviewId=self.call("assess", **self.query)["reviewId"],purpose="reference")
        with self.lib.lane_reader(self.pid) as (project, _, _), project.transaction(write=True) as db:
            db.execute("INSERT INTO dag_operations(op,wf,state) VALUES(?,?,?)",("foreign", self.draft["workflowId"], "done"))
        for op, args in (("candidates",self.draft),("assess",self.query),("cite",request)):
            self.call(op, **args,status=409)

    def test_page_is_bounded_and_near_match_requires_full_review(self):
        self.prepare()
        other = self.call("record", **self.seed("different",seed=9))["item"]
        page = self.call("candidates", **self.draft)
        self.assertEqual([(row["versionId"],row["match"]) for row in page["items"]],
                         [(other["id"],"similar"),(self.version,"candidate")])
        self.query["versionId"] = other["id"]
        self.denied("different","code",dict(self.query,purpose="reference",reviewId="0"*64))
        page = self.call("candidates", **self.draft,offset=1)
        self.assertEqual((page["scanned"],page["total"],page["items"][0]["versionId"]),(1,2,self.version))
        self.assertEqual(self.call("candidates", **self.draft,offset=2)["items"],[])

    def test_review_detects_concurrent_edit_to_draft_during_source_verification(self):
        self.prepare()
        capture = experiment_snapshot.capture

        def edit(*args, **kwargs):
            result = capture(*args, **kwargs)
            state = dag.load_workflow_state(self.root,self.draft["workflowId"],include_relay=False)
            state["objective"] = "changed while verifying"
            dag.save_workflow_state(self.root,state)
            return result

        with patch.object(experiment_snapshot,"capture",side_effect=edit):
            self.call("assess", **self.query,status=409)

    def test_late_edit_during_publication_invalidates_the_review(self):
        self.prepare()
        args = dict(self.query, reviewId=self.call("assess", **self.query)["reviewId"], purpose="reference")
        publication = experiment_snapshot.check_publication
        calls = []

        def edit(*a, **kw):
            publication(*a, **kw)
            calls.append(1)
            if len(calls)==2:
                state = dag.load_workflow_state(self.root, self.draft["workflowId"], include_relay=False)
                state["objective"] = "late edit"
                dag.save_workflow_state(self.root, state)

        with patch.object(experiment_snapshot, "check_publication", side_effect=edit):
            self.call("cite", **args,status=409)
        self.assertEqual(len(calls),2)

    def test_changed_history_during_capture_is_rejected(self):
        self.prepare()
        import local_experiment_store as store
        get = store.get
        with patch.object(store,"get",side_effect=lambda *a:dict(get(*a),label=str(mock.call_count))) as mock:
            self.call("assess", **self.query,status=409)

    def test_unsupported_topology_does_not_offer_automatic_check(self):
        self.prepare()
        from frontend.rpc.workflows_rpc import _preview_history
        with self.lib.lane_reader(self.pid) as (project, lease, jobs):
            state = dag.load_workflow_state(self.root,self.draft["workflowId"],include_relay=False)
            for change in (dict(actor="unrelated"),dict(chatId="unrelated"),dict(status="complete"),
                           dict(done=["read"]),dict(tasks={})):
                self.assertFalse(_preview_history(project,lease,jobs,state|change,self.chat))
            state["pilotGates"] = {"calculate":{}}
            dag.save_workflow_state(self.root,state)
            self.draft["workflowRevision"] = dag.workflow_revision(state)
        self.assertIs(self.topology()["reuseSupported"], False)

    def test_page_of_unusable_records_and_foreign_chat_are_not_candidates(self):
        import local_experiment_store as store
        import local_experiments as history
        self.prepare()
        other = self.lib.new_chat(self.pid)["id"]
        with self.lib.lane_reader(self.pid) as (project, lease, jobs):
            self.assertFalse(history.has_history(project,lease,jobs,other))
            scope = store.scope_key(lease,self.chat)
            with project.transaction(write=True) as db:
                for i in range(store.PAGE):
                    observation = experiment_snapshot.capture(project,dict(id="unfinished"+str(i)),None)
                    store.append(db,scope,"",observation)
        page = self.call("candidates",**self.draft)
        self.assertEqual((page["scanned"],page["total"],page["items"]),(20,21,[]))
        found = self.call("candidates",**self.draft,offset=20)
        self.assertEqual((found["scanned"],found["items"][0]["versionId"]),(1,self.version))

    def test_real_ledger_missing_execution_digest_does_not_support_citation(self):
        import sys
        runtime = dict(language="python",version=".".join(map(str,sys.version_info[:3])),timeoutSec=30,
                       elapsedMs=8, **experiment_snapshot._launcher())
        self.prepare(runtime=runtime)
        self.denied("unverified","runtime",dict(self.query,purpose="reference",reviewId="0"*64))

    def test_implicit_read_of_prior_output_without_order_is_not_a_proven_repeat(self):
        from workbench.tests.test_experiment_snapshot import seed_workflow, _commit
        with self.lib.lane_reader(self.pid) as (project,lease,_):
            state = seed_workflow(project,lease,chat=self.chat)
            checks = [dict(id=key,tool="sciauto_read_file",args=dict(path="metrics.json"),after=parents)
                      for key, parents in (("verify", []), ("explicit", ["calculate"]))]
            dag._merge_tasks(state,checks)
            for step in checks:
                _commit(project,lease,state,step["id"],dict(ok=True,path="metrics.json",content="original"))
            dag.save_workflow_state(project.path,state)
        version = self.call("record",workflowId=state["id"],workflowRevision=dag.workflow_revision(state))["item"]["id"]
        fork = self.call("fork",versionId=version,intent="7"*32)
        self.query = {k:fork[k] for k in ("workflowId","workflowRevision","versionId")}
        self.denied("unverified","dependencies",dict(self.query,purpose="reference",reviewId="0"*64))


class EvidenceBoundaries(TestCase):
    def test_missing_elapsed_is_not_zero_and_multiple_durations_are_additive(self):
        from local_experiment_reuse import _cost
        def time(value):
            return dict(tool="sciauto_run_python",runtime=dict(elapsedMs=value))
        for value in (True,None,-1,0.1,2**53-1):
            self.assertEqual(_cost([time(1),time(value)]),dict(computations=2,historicalMs=None))
        self.assertEqual(_cost([time(0),time(49),time(5),dict(tool="read")]),dict(computations=3,historicalMs=54))

    def test_measures_keep_their_own_source_even_in_opposite_file_order(self):
        from local_experiment_reuse import _coverage, _metric
        compute = [dict(id="x",outputs={"z.json":"z"*64,"a.json":"a"*64})]
        def observation(value):
            return dict(node="x",metric="accuracy",unit="%",sourceSha256=value*64,
                        bindings=dict(datasetSha256="d"*64,split=value*64,sample="1"*64))
        measures = [observation("a"),observation("z")]
        self.assertTrue(_coverage(compute,measures))
        self.assertFalse(_coverage(compute,measures[:1]*2))
        self.assertEqual([_metric(m)["sourceSha256"] for m in measures],["a"*64,"z"*64])

    def test_implicit_files_require_a_declared_direct_or_transitive_order(self):
        from local_experiment_reuse import _ordered
        draft = dict(tasks={"calculate":dict(after=[]),"review":dict(after=["calculate"]),"read":dict(after=[])})
        trace = dict(incoming={"read":[dict(node="calculate",files=["result.json"],after=False)]})
        self.assertFalse(_ordered(draft, trace))
        for key in ("review","calculate"):
            draft["tasks"]["read"]["after"] = [key]
            self.assertTrue(_ordered(draft, trace))

    def test_incomplete_receipts_are_ineligible(self):
        from local_experiment_reuse import _runtime_complete
        env = dict(launcherStamp="1",launcherPathSha256="2",timeoutSec=5,version="3",environmentSha256="4")
        row = dict(tool="sciauto_run_python",runtime={"inputSha256":"1"*64})
        self.assertTrue(_runtime_complete([dict(runtime=env)], [row]))
        for key in env:
            self.assertFalse(_runtime_complete([dict(runtime={k:v for k,v in env.items() if k!=key})], [row]))
        self.assertFalse(_runtime_complete([dict(runtime=env)], [row|dict(runtime={})]))
