"""Offline Windows release check. Set SCIAUTO_TEST_CANDIDATE to a trusted quick ZIP
and SCIAUTO_TEST_CANDIDATE_SHA256 to its independently verified release digest.
Review the retained receipt and screenshots under artifacts/candidate-experiments.
"""
from pathlib import Path
from io import BytesIO
import json
import os
import sys
import tempfile
import unittest
from zipfile import ZipFile


class CandidateExperiments(unittest.TestCase):
    def test_snapshot_keeps_existing_stages_and_requests_the_strict_archive_check(self):
        from release.tests import candidate_experiments as runner
        from unittest.mock import patch
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(runner,"extract",return_value={}), patch.object(runner,"_phase",return_value={}) as phase, \
                patch.object(runner,"validate"), patch.object(runner,"read_variant",return_value={}) as read:
            runner.run(folder, folder/"app", "fixture", Path(__file__), inspect_snapshot=True)
        self.assertEqual([call.args[1] for call in phase.call_args_list],
                         ["record","reopen","blocked","restored","variant"])
        self.assertEqual(phase.call_args.args[-1], dict(viewport=None,inspectDigests=True,inspectLineage=True,
                                                       inspectReuse=True,inspectSnapshot=True))
        self.assertIs(read.call_args.kwargs["inspect_snapshot"],True)

    def test_guarded_copy_digest_matches_both_packaged_protocols(self):
        from hashlib import sha256
        from unittest.mock import patch
        from release.tests.candidate_session import INPUT, guarded_script_digest
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder/"cases.json").write_bytes(INPUT)
        def current(code,origin,*,inputs,outputs,checkpoint_id):
            self.assertEqual(origin,folder)
            self.assertEqual((inputs,outputs,checkpoint_id),(["cases.json"],["variant_run.json"],"variant_run"))
            return "protected"
        for guard,expected in [(lambda code,origin:"legacy","legacy"),(current,"protected")]:
            with self.subTest(protocol=expected),patch("workbench.program_runtime.guarded_copy",guard):
                self.assertEqual(guarded_script_digest(folder),sha256(expected.encode()).hexdigest())

    def test_variant_requires_protection_explicit_approval_and_reopening(self):
        from release.tests.candidate_variant import validate_variant
        proof = dict(draft="pending",historicalMs=12,recordsSha256="f"*64)
        clicks = ["variant-open","variant-preview","variant-run","variant-close","variant-reopen","variant-recent"]
        result = dict(id="9"*32,versionId="v",beforeSha256="a"*64,afterSha256="b"*64,archiveSha256="c"*64,
                      costText="原实验 12 毫秒 · 副本 140 毫秒")
        row = dict(stage="variant",draft="pending",ids=["v","old"],reuseProof=dict(before=proof,after=proof),
                   outputs={"variant_run":"a"*64}, status="verified", variantProof=result,
                   captures={p+".png":"hash" for p in ("protection","preview","result","recent")},
                   ui=dict(variant=result,steps=clicks))
        validate_variant(row)
        evidence = dict(result, snapshot={"inputBytes":9})
        recorded = clicks[:2]+["snapshot-preview","variant-run","snapshot-result"]+clicks[3:]+["snapshot-recent"]
        captures = {**row["captures"], **{"snapshot-"+s+".png":"hash" for s in ("preview","result","recent")}}
        full = dict(row, variantProof=evidence, captures=captures, ui=dict(variant=evidence,steps=recorded))
        validate_variant(full)
        for missing in (dict(captures=row["captures"]), dict(ui=dict(variant=result,steps=recorded)),
                        dict(ui=dict(variant=evidence,steps=recorded[:-1])),
                        dict(ui=dict(variant=evidence,steps=clicks+["snapshot-preview","snapshot-result","snapshot-recent"]))):
            with self.subTest(missing=missing),self.assertRaises(AssertionError):
                validate_variant(dict(full,**missing))
        for changes in ({"variantProof":dict(result,id="8"*32)},{"captures":{}},{"status":"changed"},
                        {"reuseProof":dict(before=proof,after=dict(proof,recordsSha256="0"*64))},
                        {"ui":dict(row["ui"],steps=clicks[1:])},{"ui":dict(row["ui"],steps=clicks+["variant-run"])},
                        {"ui":dict(row["ui"],steps=clicks+["approve-draft"])}):
            with self.subTest(changes=changes),self.assertRaises(AssertionError):
                validate_variant(dict(row,**changes))

    def test_variant_bundle_requires_actual_paired_output_and_execution(self):
        from hashlib import sha256
        from release.tests.candidate_variant import check_bundle
        from release.tests.candidate_session import INPUT,program
        from copy import deepcopy
        def checksum(raw):
            return sha256(raw).hexdigest()
        before = json.dumps({"metric":"accuracy","unit":"%","value":75.0}).encode()
        after = before.replace(b"75.0",b"100.0")
        files = {"before/variant_run.json":before,"after/variant_run.json":after}
        changes = [dict(node="evaluate",name="threshold",before="3",after="2")]
        identity = dict(workflowId="draft",workflowRevision="b"*64,versionId="c"*64,
                        sourceWorkflowId="variant_run",sourceWorkflowRevision="d"*64)
        result = dict(id="a"*32, changes=changes, createdAt="2026-12-17T00:00:00Z",cost=dict(originalMs=12,variantMs=140),
                      outputs=[dict(path="variant_run.json",beforeSha256=checksum(before),afterSha256=checksum(after))],
                      metrics=[dict(node="evaluate",path="variant_run.json",metric="accuracy",unit="%",before="75.0",after="100",delta="25.0")])
        files["comparison.json"] = json.dumps(result).encode()
        code = program("variant_run",2)["args"]["code"]
        manifest = dict(format="sciauto.experiment-variant.v1", changes=changes, id=result["id"], **identity,
                        inputs={"cases.json":checksum(INPUT)},
                        files={key:checksum(data) for key,data in files.items()},
                        comparisonSha256=checksum(json.dumps(result,sort_keys=True,separators=(",",":")).encode()),
                        steps=[dict(id="evaluate",tool="sciauto_run_python",inputs=["cases.json"],
                                    outputs=["variant_run.json"],codeSha256=checksum(code.encode()),checkpointId="variant_run"),
                               dict(id="verify",tool="sciauto_read_file",inputs=["variant_run.json"],outputs=[])],
                        executions=[dict(node="evaluate",transport="host",inputSha256="e"*64,elapsedMs=140)])
        def check(data,summary,payload,strict=False):
            raw = BytesIO()
            with ZipFile(raw,"w") as z:
                z.writestr("manifest.json",json.dumps(data))
                for key,value in payload.items():
                    z.writestr(key,value)
            summary = dict(summary,archiveSha256=checksum(raw.getvalue()))
            return check_bundle(raw.getvalue(),summary,identity,"e"*64,before,after,inspect_snapshot=strict)
        self.assertEqual(check(manifest,result,files)["afterSha256"],checksum(after))
        self.assertEqual(check(manifest,result,files)["costText"],"原实验 12 毫秒 · 副本 140 毫秒")
        with self.assertRaisesRegex(AssertionError,"snapshot"):
            check(manifest,result,files,True)
        bad_time = deepcopy(manifest)
        bad_time["executions"][0]["elapsedMs"] = 999
        with self.assertRaises(AssertionError):
            check(bad_time,result,files)
        for field,value in [("changes",[]),("executions",[]),("inputs",{}),("versionId","0"*64),("steps",[]),
                            ("comparisonSha256","0"*64),("files",{})]:
            with self.subTest(field=field),self.assertRaises(AssertionError):
                check(dict(manifest,**{field:value}),result,files)
        for field in ("codeSha256","checkpointId","inputSha256"):
            data = deepcopy(manifest)
            data["executions" if field=="inputSha256" else "steps"][0][field]="wrong"
            with self.subTest(field=field),self.assertRaises(AssertionError):
                check(data,result,files)
        swapped = files|{"before/variant_run.json":after,"after/variant_run.json":before}
        with self.assertRaises(AssertionError):
            check(dict(manifest,files={p:checksum(b) for p,b in swapped.items()}),result,swapped)

    def test_snapshot_rejects_consistent_but_inaccurate_bytes_policy_and_environment(self):
        from hashlib import sha256
        from unittest.mock import patch
        from release.tests.candidate_variant import snapshot_fields
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        exe = folder/"python.exe"
        exe.write_bytes(b"test interpreter")
        path = os.path.normcase(str(exe.resolve()))
        stat = exe.stat()
        def digest(value):
            return sha256(json.dumps(value,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        stamp = sha256(json.dumps([path,stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns]).encode()).hexdigest()
        names = ("CUDA_VISIBLE_DEVICES","NVIDIA_VISIBLE_DEVICES","CUDA_DEVICE_ORDER","CUDA_PATH","CUDA_HOME")
        env = dict(schemaVersion=1,platform=sys.platform,pythonVersion=sys.version.split()[0],
                   launcherPathSha256=sha256(os.fsencode(path)).hexdigest(),launcherStamp=stamp,
                   executableSha256=sha256(exe.read_bytes()).hexdigest(),cudaVisibility="unset",
                   cudaConfigSha256=digest(dict.fromkeys(names)),condaStatus="absent",condaSha256=None,condaCount=0)
        isolation = dict(inputBytes=9,originalBytes=202,schemaVersion=1,chunkBytes=1048576,
                         digest="sha256",policy="declared-local-v1")
        record = dict(isolation=isolation,environment=dict(env,environmentSha256=digest(env)))
        with patch.object(sys,"executable",str(exe)):
            shown = snapshot_fields(record,record,202)
            self.assertEqual(shown,dict({k:v for k,v in record["environment"].items() if k!="schemaVersion"},
                                        inputBytes=9,originalBytes=202,chunkBytes=1048576))
            for key in isolation:
                bad = dict(record,isolation=dict(isolation,**{key:True if key=="schemaVersion" else "wrong"}))
                with self.subTest(field=key),self.assertRaises(AssertionError):
                    snapshot_fields(bad,bad,202)
            for key in env:
                altered = dict(env, **{key:"0"*64})
                bad = dict(record,environment=dict(altered,environmentSha256=digest(altered)))
                with self.subTest(field=key),self.assertRaises(AssertionError):
                    snapshot_fields(bad,bad,202)
            for field in ("isolation","environment"):
                bad = dict(record, **{field:{}})
                with self.subTest(missing=field),self.assertRaises(AssertionError):
                    snapshot_fields(record,bad,202)
            exe.write_bytes(b"changed")
            with self.assertRaises(AssertionError):
                snapshot_fields(record,record,202)

    def test_failed_conda_review_cannot_justify_a_completed_copy(self):
        from release.tests.candidate_variant import _conda
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder/"conda-meta").mkdir()
        bound = dict(condaStatus="present",condaCount=1,condaSha256="c"*64)
        self.assertEqual(_conda(folder/"Scripts",bound),bound)
        for change in (dict(condaStatus="unverified"),dict(condaCount=0),dict(condaCount=True),
                       dict(condaSha256="short"),dict(condaSha256=0)):
            with self.subTest(change=change),self.assertRaises(AssertionError):
                _conda(folder,dict(bound,**change))

    def test_variant_adds_a_separate_session_after_read_only_citation(self):
        from release.tests import candidate_experiments as runner
        from unittest.mock import patch
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(runner,"extract",return_value={}), patch.object(runner,"_phase",return_value={}) as phase, \
                patch.object(runner,"validate") as validate, patch.object(runner,"read_variant",return_value={}):
            runner.run(folder, folder/"app", "fixture", Path(__file__), inspect_variant=True)
        self.assertEqual([call.args[1] for call in phase.call_args_list],
                         ["record","reopen","blocked","restored","variant"])
        self.assertTrue(all(phase.call_args.args[-1][k] for k in ["inspectDigests","inspectLineage","inspectReuse"]))
        self.assertEqual(validate.call_args.kwargs,dict(inspect_digests=True,inspect_lineage=True,
                                                      inspect_reuse=True,inspect_variant=True))

    def test_programmatic_reuse_includes_all_earlier_evidence_checks(self):
        from release.tests import candidate_experiments as runner
        from unittest.mock import patch
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch.object(runner,"extract",return_value={}), patch.object(runner,"_phase",return_value={}) as phase, \
                patch.object(runner,"validate") as validate:
            runner.run(folder, folder/"app", "fixture", Path(__file__), inspect_reuse=True)
        self.assertEqual(phase.call_args.args[-1],dict(viewport=None,inspectDigests=True,inspectLineage=True,
                                                      inspectReuse=True,inspectSnapshot=False))
        self.assertEqual(validate.call_args.kwargs, dict(inspect_digests=True,inspect_lineage=True,inspect_reuse=True,
                                                        inspect_variant=False))

    def test_changed_candidate_cannot_be_cited_or_dispatched(self):
        from release.tests.candidate_experiments import _validate_reuse
        saved = dict(draft="pending",historicalMs=12)
        phase = dict(stage="blocked",draft="pending",ids=["variant","base"],reuseProof=dict(before=saved,after=saved))
        ui = dict(steps=["reuse-assess"],reuse=dict(draft="pending",versionId="variant",status="changed"))
        _validate_reuse(dict(phase,ui=ui))
        for change in ({"reuse":dict(ui["reuse"],status="eligible")}, {"reuse":dict(ui["reuse"],versionId="base")},
                       {"steps":["reuse-assess","reuse-cite"]}, {"steps":["reuse-assess","run-draft"]}):
            with self.subTest(change=change), self.assertRaises(AssertionError):
                _validate_reuse(dict(phase,ui=dict(ui,**change)))

    def test_reuse_requires_original_metric_scope_source_and_unexecuted_draft(self):
        from release.tests.candidate_experiments import _validate_reuse
        hashes = dict(sourceSha256="a"*64, datasetSha256="b"*64, sample="c"*64, split="d"*64)
        binding = dict(draft="draft", versionId="variant", outputSha256="a"*64, citationSha256="a"*64,
                       sourceWorkflowRevision="e"*64, sourceSha256="a"*64,
                       citationVersion="variant", datasetSha256="b"*64, sampleSha256="c"*64, splitSha256="d"*64)
        steps = ["reuse-assess","reuse-output","reuse-scope","reuse-cite"]
        before = dict(draft="draft", files={"cases.json": ["b"*64, 7]}, operations=4, attempts=4, historicalMs=120,
                      revisions={"variant":"e"*64})
        phase = dict(stage="restored", draft="draft", ids=["variant","base"], outputs={"variant_run":"a"*64},
                     reuseProof=dict(before=before,after=before),
                     ui=dict(lineage={"hashes":hashes}, steps=steps,
                             reuse=dict(binding, historicalCost="历史计算 1 次 · Python 节点回执合计 120 毫秒 · 墙钟耗时未知，未估算节省时间")))
        _validate_reuse(phase)
        other = dict(before,draft="other")
        for proof in ({}, dict(before=before,after=dict(before,operations=5)), dict(before=other,after=other)):
            with self.subTest(proof=proof), self.assertRaises(AssertionError):
                _validate_reuse(dict(phase, reuseProof=proof))
        for key in binding:
            with self.subTest(field=key), self.assertRaises(AssertionError):
                ui = phase["ui"]
                _validate_reuse(dict(phase, ui=dict(ui, reuse=dict(ui["reuse"], **{key:"wrong"}))))
        phase["ui"]["reuse"]["historicalCost"] = "历史计算 1 次 · Python 节点回执合计 耗时未记录 · 墙钟耗时未知，未估算节省时间"
        with self.assertRaises(AssertionError):
            _validate_reuse(phase)
        before["historicalMs"] = None
        _validate_reuse(phase)
        for cost in ("", "本次预计节省 10 毫秒", "历史计算 10 毫秒，已节省 10 毫秒", "历史计算 1 次 · 19 毫秒 · 未估算节省时间"):
            with self.subTest(cost=cost), self.assertRaises(AssertionError):
                ui = phase["ui"]
                _validate_reuse(dict(phase, ui=dict(ui, reuse=dict(binding, historicalCost=cost))))
        for broken in (steps[:-1], steps+["run-draft"], steps+["approve-draft"]):
            with self.subTest(steps=broken), self.assertRaises(AssertionError):
                _validate_reuse(dict(phase, ui=dict(phase["ui"], steps=broken)))

    def test_reuse_guard_detects_rewrites_and_execution(self):
        from release.tests.candidate_session import reuse_snapshot
        from contextlib import closing
        import sqlite3
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = folder/".sciauto"
        (data/"workflows").mkdir(parents=True)
        for name in ("cases.json","base_run.json","variant_run.json"):
            (folder/name).write_text("{}", encoding="utf8")
        draft = data/"workflows"/"wf_test.json"
        draft.write_text('{"status":"ready"}', encoding="utf8")
        with closing(sqlite3.connect(data/"project.sqlite3")) as db:
            db.execute("CREATE TABLE dag_operations(op TEXT, wf TEXT, state TEXT, node TEXT, result TEXT)")
            db.execute("INSERT INTO dag_operations VALUES('original','variant_run','done','evaluate',?)",
                       (json.dumps({"runtime":{"elapsedMs":120}}),))
            db.execute("CREATE TABLE dag_attempts(seq INTEGER, op TEXT)")
            db.execute("CREATE TABLE experiment_versions(id TEXT, body TEXT)")
            db.execute("INSERT INTO experiment_versions VALUES('variant',?)",
                       (json.dumps({"snapshot":{"workflowRevision":"e"*64}}),))
            db.commit()
            before = reuse_snapshot(folder)
            self.assertEqual(before["historicalMs"],120)
            self.assertEqual(before["revisions"],{"variant":"e"*64})
            self.assertEqual(before,reuse_snapshot(folder))
            artifact = folder/"variant_run.json"
            stamp = artifact.stat().st_mtime_ns
            os.utime(artifact,ns=(stamp,stamp+1_000_000_000))
            self.assertNotEqual(before,reuse_snapshot(folder))
            before = reuse_snapshot(folder)
            db.execute("INSERT INTO dag_attempts VALUES(1,'attempt')")
            db.commit()
            self.assertNotEqual(before,reuse_snapshot(folder))
            before = reuse_snapshot(folder)
            db.execute("INSERT INTO dag_operations(op,wf,state) VALUES('old','variant_run','done')")
            db.commit()
            self.assertNotEqual(before,reuse_snapshot(folder))
            db.execute("INSERT INTO dag_operations(op,wf,state) VALUES('new','wf_test','dispatched')")
            db.commit()
            with self.assertRaisesRegex(AssertionError,"operations"):
                reuse_snapshot(folder)

    def test_lineage_keeps_the_original_evidence_when_an_input_changes(self):
        from hashlib import sha256
        from release.tests import candidate_experiments as runner
        hashes = dict(sample=sha256(b'"fixed"').hexdigest(), split=sha256(b'"test"').hexdigest(),
                      datasetSha256=sha256(b"[0,1,2,3]").hexdigest(), sourceSha256="1"*64)
        steps = ["lineage-open", "focus-evaluate", "links", "metric-open", "lineage-close"]
        phases = []
        for stage in ("record", "reopen", "blocked", "restored"):
            blocked = stage == "blocked"
            status = "changed" if blocked else "verified"
            states = ["direct", "downstream"] if blocked else ["unchanged", "unchanged"]
            verified = dict(versionId="a", status=status, states=states)
            lineage = dict(verified, hashes=hashes, links="complete", afterLinks=verified)
            approvals = ["approve-base_run", "approve-variant_run"] if stage == "record" else []
            labels = runner.STAGES[stage] | {"lineage"} | (set() if blocked else {"digests","impact"})
            actions = approvals + ([] if blocked else ["impact-open","impact-close"]) + steps
            phases.append(dict(stage=stage, ids=["a","b"], draft="new", status=status, outputs={"variant_run":"1"*64},
                               captures={label+".png":"checksum" for label in labels},
                               ui=dict(steps=actions, digests=[["before","1"*64]], lineage=lineage)))
        runner.validate(phases, inspect_digests=True, inspect_lineage=True)
        verified = phases[1]["ui"]["lineage"]["afterLinks"]
        mutations = [
            (0, {"links":"partial"}), (1, {"versionId":"b"}), (2, {"status":"verified"}),
            (2, {"states":["direct","unchanged"]}), (3, {"states":["direct","downstream"]}),
            (2, {"hashes":dict(hashes, datasetSha256=sha256(b"[0,1,2,9]").hexdigest())}),
            (1, {"hashes":dict(hashes, sourceSha256="2"*64)}), (3, {"hashes":{}}),
            (1, {"afterLinks":dict(verified, versionId="b")}), (2, {"afterLinks":verified}),
            (3, {"afterLinks":dict(verified, states=["direct","downstream"])}),
        ]
        for index, changes in mutations:
            ui = phases[index]["ui"]
            broken = phases.copy()
            broken[index] = dict(phases[index], ui=dict(ui, lineage=dict(ui["lineage"], **changes)))
            with self.subTest(stage=index, changes=changes), self.assertRaises(AssertionError):
                runner.validate(broken, inspect_digests=True, inspect_lineage=True)
        recorded = phases[1]["ui"]["steps"]
        for action in ("links","impact-close"):
            phases[1]["ui"]["steps"] = [s for s in recorded if s != action]
            with self.subTest(action=action), self.assertRaises(AssertionError):
                runner.validate(phases, inspect_digests=True, inspect_lineage=True)
        phases[1]["ui"]["steps"] = recorded
        del phases[3]["captures"]["lineage.png"]
        with self.assertRaises(AssertionError):
            runner.validate(phases, inspect_digests=True, inspect_lineage=True)

    def test_legacy_package_cannot_request_lineage(self):
        from release.tests import candidate_displays as displays
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for option in ("lineage","reuse","variant","snapshot"):
            with self.subTest(option=option), self.assertRaisesRegex(ValueError, "legacy"):
                displays.run(root/"out", root/"bad.zip", "0"*64, legacy=True, **{option:True})
        self.assertFalse((root/"out").exists())

    @unittest.skipUnless(os.name == "nt", "Windows process wait")
    def test_browser_release_requires_real_process_exit(self):
        from release.tests.candidate_session import wait_for_browser
        import subprocess
        with self.assertRaisesRegex(RuntimeError, "browser identity"):
            wait_for_browser(0)
        with self.assertRaisesRegex(RuntimeError, "profile release timeout"):
            wait_for_browser(os.getpid(), timeout_ms=0)
        with subprocess.Popen([sys.executable, "-I", "-B", "-c", "pass"]) as child:
            wait_for_browser(child.pid)
            self.assertEqual(child.poll(),0)
        wait_for_browser(child.pid)

    def test_failed_child_keeps_the_native_reason_without_raw_session_text(self):
        from release.tests import candidate_experiments as runner
        from unittest.mock import patch
        import subprocess
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        output = b"http://127.0.0.1:9911/#SyntheticSecret\nRuntimeError: Candidate window: profile release timeout\n"
        child = subprocess.CompletedProcess(["ignored"],1,stderr=output)
        with patch.object(subprocess,"CREATE_NO_WINDOW",0,create=True), patch.object(subprocess,"run",return_value=child):
            with self.assertRaisesRegex(RuntimeError, "profile release timeout"):
                runner._phase(root, "reopen", root/"probe", {})
        record = (root/"reopen"/"failure.json").read_text(encoding="utf8")
        self.assertNotIn("Secret",record)
        self.assertNotIn("http",record)
        self.assertIn("profile release timeout",record)

    def test_emulated_viewport_checks_controls_geometry_and_png_identity(self):
        from release.tests import candidate_displays as displays
        from release.tests import candidate_experiments as runner
        from struct import pack
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        shot = root/"compare.png"
        viewport = [1536, 864, 1.25]
        header = b"\x89PNG\r\n\x1a\n"+pack(">I", 13)+b"IHDR"
        shot.write_bytes(header+pack(">II", 1920, 1080))
        expected = runner.checksum(shot)
        ui = dict(rail=252, viewport=viewport, hitChecks=["lab","compare"], steps=["lab","compare"])
        phase = dict(ui=ui, captures={shot.name:expected})
        displays.validate_display(root, phase, viewport)
        for bad in ({"viewport":[1536,864,1]}, {"hitChecks":["lab"]}, {"rail":0}):
            with self.subTest(data=bad), self.assertRaises(AssertionError):
                displays.validate_display(root, dict(phase, ui=dict(ui, **bad)), viewport)
        shot.write_bytes(header+pack(">II", 1536, 864))
        with self.assertRaisesRegex(AssertionError, "dimensions"):
            displays.validate_display(root, phase, viewport)
        shot.write_bytes(header+pack(">II", 1920, 1080)+b"altered")
        with self.assertRaisesRegex(AssertionError, "digest"):
            displays.validate_display(root, phase, viewport)

    def test_expanded_comparison_requires_the_reported_sides_and_full_digests(self):
        from release.tests.candidate_session import check_displayed_digests
        row = dict(node="evaluate", field="codeSha256", before="1"*64, after="2"*64)
        pair = {"differences":[row,dict(node="evaluate",field="parameters.seed",before=1,after=2)]}
        shown = [["before","1"*64], ["after","2"*64]]
        check_displayed_digests(pair,shown)
        for broken in ([], shown[1:], [shown[0],shown[0]], [["before","1"*12],shown[1]],
                       [["after","1"*64],["before","2"*64]]):
            with self.subTest(broken=broken), self.assertRaises(AssertionError):
                check_displayed_digests(pair,broken)
        with self.assertRaises(AssertionError):
            check_displayed_digests({"differences":[]}, [])

    def test_receipt_requires_approval_evidence_and_stable_outputs(self):
        from release.tests import candidate_experiments as runner
        timeline = []
        for stage, shots in (("record", ["base_run", "variant_run", "compare", "reference", "draft"]),
                             ("reopen", ["compare", "reference"]), ("blocked", ["blocked"]),
                             ("restored", ["compare", "reference"])):
            timeline.append(dict(stage=stage, ui={"steps":["approve-base_run","approve-variant_run"]
                                                  if stage=="record" else []},
                                 status="changed" if stage=="blocked" else "verified",
                                 ids=["a","b"], draft="new", outputs={"result":"same"},
                                 captures={s+".png":"checksum" for s in shots}))
        runner.validate(timeline)
        with self.assertRaisesRegex(AssertionError, "expanded comparison"):
            runner.validate(timeline, inspect_digests=True)
        expanded = [dict(item, captures=dict(item["captures"], **{"digests.png":"checksum"}),
                         ui=dict(item["ui"], digests=[["before","1"*64]]))
                    if item["stage"] != "blocked" else item for item in timeline]
        runner.validate(expanded, inspect_digests=True)
        del expanded[1]["captures"]["digests.png"]
        with self.assertRaisesRegex(AssertionError, "screenshots"):
            runner.validate(expanded, inspect_digests=True)
        for index, field, value in ((0,"captures",{}), (1,"outputs",{}), (2,"status","verified"),
                                    (3,"ids",["a","d"]), (3,"draft","changed"), (0,"ui",{"steps":[]})):
            with self.subTest(index=index, field=field), self.assertRaises(AssertionError):
                changed = timeline.copy()
                changed[index] = dict(timeline[index], **{field:value})
                runner.validate(changed)
        with self.assertRaises(AssertionError):
            runner.validate(timeline[:-1])

    def test_rejected_matrix_inputs_never_replace_old_release_records(self):
        from release.tests import candidate_displays as displays
        from release.tests import candidate_experiments as runner
        from unittest.mock import patch
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        marker = root/"receipt.json"
        marker.write_bytes(b"unchanged")
        with patch.object(displays.os,"name","nt"):
            with self.assertRaises(ValueError):
                displays.run(root/"missing", marker, "0"*64)
            for options in ({}, {"lineage":True}, {"legacy":True}, {"reuse":True}, {"variant":True}, {"snapshot":True}):
                with self.subTest(options=options), self.assertRaises(FileExistsError):
                    displays.run(root, marker, runner.checksum(marker), **options)
        self.assertFalse((root/"missing").exists())
        self.assertEqual(marker.read_bytes(),b"unchanged")

    def test_wrong_archive_is_rejected_before_startup(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        archive = root / "package.zip"
        with ZipFile(archive, "w") as bundle:
            bundle.writestr("SCIAuto.exe", b"not an application")
        with self.assertRaises(ValueError):
            runner.extract(archive, "0"*64, root/"payload")
        self.assertFalse((root/"payload").exists())

    def test_extracts_only_the_pinned_nested_distribution(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        archive = root / "candidate.zip"
        wheel = BytesIO()
        with ZipFile(wheel, "w") as bundle:
            bundle.writestr("frontend/ui/module.js", b"// fixture")
        with ZipFile(archive, "w") as bundle:
            bundle.writestr("SCIAuto/SCIAuto.exe", b"test only")
            bundle.writestr("SCIAuto/test.whl", wheel.getvalue())
        result = runner.extract(archive, runner.checksum(archive), root/"payload")
        self.assertEqual((root/"app/frontend/ui/module.js").read_bytes(), b"// fixture")
        self.assertEqual(result["desktop"], runner.checksum(root/"payload/SCIAuto/SCIAuto.exe"))

    def test_windows_ambiguous_or_out_of_root_members_are_never_written(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # Windows ZipFile.writestr normalizes this separator before storing the entry.
        with self.assertRaises(ValueError):
            runner._member_key("SCIAuto\\other")
        for n, suffix in enumerate(("../outside", "C:device", "SCIAuto/../same",
                                    "SCIAuto/run.", "SCIAuto/aux", "SCIAuto/TEST.exe")):
            archive = root / f"package-{n}.zip"
            with ZipFile(archive, "w") as bundle:
                bundle.writestr("SCIAuto/test.exe", b"first")
                bundle.writestr(suffix, b"ambiguous")
            dest = root / f"destination-{n}"
            with self.subTest(name=suffix):
                with self.assertRaises(ValueError):
                    runner.extract(archive, runner.checksum(archive), dest)
                self.assertFalse(any(dest.iterdir()))
                self.assertFalse((root/"outside").exists())

    def test_rejects_nonempty_run_directory_without_changing_it(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        receipt = root/"receipt.json"
        receipt.write_bytes(b"previous")
        with self.assertRaises(ValueError):
            runner.run(root, root/"missing.zip", "0"*64, root/"host")
        self.assertEqual(receipt.read_bytes(), b"previous")

    def test_only_the_test_profile_and_expected_interpreter_are_inherited(self):
        from release.tests import candidate_experiments as runner
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = runner.profile(root, dict(SCIAUTO_MODEL_URL="dummy", HTTPS_PROXY="sentinel",
                                        GITHUB_TOKEN="sentinel", SystemRoot="C:/Windows"))
        self.assertNotIn("sentinel", env.values())
        self.assertNotIn("SCIAUTO_MODEL_URL", env)
        self.assertEqual(env["SCIAUTO_BIND_HOST"], "127.0.0.1")
        self.assertEqual(env["SCIAUTO_PYTHON"], sys.executable)
        for name in ("SCIAUTO_DESKTOP_STATE", "SCIAUTO_BLIND_VAULT_DIR", "LOCALAPPDATA", "USERPROFILE"):
            self.assertTrue(Path(env[name]).is_relative_to(root))
        marker = Path(env["SCIAUTO_HOME"]) / "previous-session"
        marker.write_bytes(b"retained")
        again = runner.profile(root, {})
        self.assertEqual(again["SCIAUTO_HOME"], env["SCIAUTO_HOME"])
        self.assertEqual(marker.read_bytes(), b"retained")

    @unittest.skipUnless(os.name=="nt" and os.environ.get("SCIAUTO_TEST_CANDIDATE"),
                         "Explicit local release ZIP and SHA-256 required")
    def test_packaged_restart_and_invalidation(self):
        from release.tests import candidate_experiments as runner
        from release.tests.webview_probe import ROOT, compile_probe
        # Windows input services may keep logs open inside the disposable profile.
        # Retain each release run separately with its evidence, even on failure.
        parent = ROOT / "artifacts" / "candidate-experiments"
        parent.mkdir(parents=True, exist_ok=True)
        output = Path(tempfile.mkdtemp(dir=parent, prefix="run-"))
        print("Candidate evidence:", output, flush=True)
        host = compile_probe(output, "CandidateWindow")
        root = output / "case"
        root.mkdir()
        runner.run(root, Path(os.environ["SCIAUTO_TEST_CANDIDATE"]),
                   os.environ["SCIAUTO_TEST_CANDIDATE_SHA256"], host)
        receipt = json.loads((root/"receipt.json").read_text(encoding="utf8"))
        self.assertEqual([r["stage"] for r in receipt["stages"]], list(runner.STAGES))
        self.assertEqual(receipt["stages"][-1]["versions"], 2)
        self.assertIn("approve-variant_run", receipt["stages"][0]["ui"]["steps"])
        self.assertTrue(all(r["closed"] for r in receipt["stages"]))
