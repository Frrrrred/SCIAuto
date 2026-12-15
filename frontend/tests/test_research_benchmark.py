"""Offline CLI regressions with synthetic data only."""
import json
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from tools import check_research_workflow as benchmark


class ResearchBenchmark(TestCase):
    def test_built_workbench_identity_is_compared_separately_from_timings(self):
        from tools.check_research_offline import compare_reports
        legacy = dict(restart={},workbench=dict(warmBuildMs=2))
        def report(key):
            return dict(restart={},workbench=dict(warmBuildMs=2,bundleSha256=key))
        current=report("a"*64)
        self.assertEqual(compare_reports(legacy,current)["recheck"],[])
        self.assertEqual(compare_reports(current,current)["recheck"],[])
        self.assertEqual(compare_reports(current,report("b"*64))["recheck"],["workbench.bundleSha256"])
        for bad in (legacy, report(None),report("x"*64)):
            with self.assertRaises(ValueError):
                compare_reports(current,bad)

    def test_tool_reuse_counts_only_unambiguous_unchanged_successes(self):
        from tools.check_context_reuse import measure
        messages = []
        def pair(key, name, value, error=False, **args):
            call = dict(type="tool_use",id=key,name=name,input=args)
            reply = dict(type="tool_result",tool_use_id=key,content=value,is_error=error)
            messages.extend([dict(role="assistant",content=[call]),dict(role="user",content=[reply])])

        for tool in ("sciauto_read_file","sciauto_activate_skill","mcp__project__read"):
            pair(tool+"1",tool,"文",path="hidden",n=1)
            pair(tool+"2",tool,"文",n=1,path="hidden")
            pair(tool+"3",tool,"changed",n=1,path="hidden")
            pair(tool+"4",tool,"文",n=1,path="hidden")
            pair(tool+"5",tool,"文",True,n=1,path="hidden")
            pair(tool+"6",tool,"文",n=2,path="hidden")
        pair("collision","sciauto_read_file","hidden")
        pair("collision","mcp__other__secret","hidden")
        pair("missing","other","hidden")
        messages.pop()
        before = json.dumps(messages)
        report = measure(messages)
        self.assertEqual(before,json.dumps(messages))
        self.assertEqual(set(report["groups"]),{"agent","skill","mcp"})
        for group in report["groups"].values():
            self.assertEqual(group,dict(successes=5,changed=2,repeats=1,repeatedBytes=3))
        self.assertEqual(report["excluded"],6)
        for private in ("hidden","secret","sciauto","文","collision"):
            self.assertNotIn(private,json.dumps(report,ensure_ascii=False))

    def test_duplicate_or_out_of_order_tool_replies_do_not_count(self):
        from tools.check_context_reuse import measure
        call = dict(role="assistant",content=[dict(type="tool_use",name="other",id="x",input={})])
        reply = dict(role="user",content=[dict(type="tool_result",tool_use_id="x",content="ret")])
        for messages in ([reply,call],[call,reply,reply]):
            self.assertEqual(measure(messages),dict(groups={},excluded=1))

    def test_recovery_timings_extend_old_reports_without_masking_partial_measurements(self):
        from tools.check_research_offline import compare_reports
        old = dict(restart=dict(seconds=0.14, firstLookup=2049))
        stages = {name:20 for name in ("archiveAndHeaders","restoreMap","indexing","replay",
                                      "matching","finishing","confirm")}
        new = dict(restart=dict(old["restart"],stageMs=stages))
        self.assertEqual(compare_reports(old,new)["delta"], {"restart.seconds":0})
        self.assertEqual(compare_reports(new,new)["delta"]["restart.stageMs.indexing"],0)
        for timings in (dict(indexing=140),dict(stages,matching=40),dict(stages,confirm=-1)):
            with self.assertRaises(ValueError):
                compare_reports(old,dict(restart=dict(old["restart"],stageMs=timings)))
        with self.assertRaises(ValueError):
            compare_reports(new,old)

    def test_offline_baseline_compares_only_equivalent_replays(self):
        from copy import deepcopy
        from tools.check_research_offline import compare_reports
        original = dict(acceptance=1, table=dict(rows=1000, matched=1000, scienceSha256="a"*64),
                        publication=dict(pdfTextSha256=["b"*64,"c"*64,"b"*64]),
                        restart=dict(firstLookup=1025), checks=["reopen"],
                        workbench=dict(coldBuildMs=230, warmBuildMs=1),
                        toolCatalogs=dict(core=dict(count=20,jsonBytes=13824)))
        current = deepcopy(original)
        current["workbench"].update(coldBuildMs=300, warmBuildMs=2)
        current["toolCatalogs"]["core"]["jsonBytes"] -= 128
        out = compare_reports(original, current)
        self.assertEqual(out["recheck"], ["workbench.coldBuildMs"])
        self.assertEqual(out["delta"]["toolCatalogs.core.jsonBytes"], -128)
        for part,key,value in (("table","matched",0), ("table","scienceSha256","f"*64),
                               ("restart","firstLookup",1), ("publication","pdfTextSha256",[]),
                               ("workbench","coldBuildMs",float("nan")), ("workbench","warmBuildMs",True),
                               ("toolCatalogs","core",dict(count=20,jsonBytes=-1))):
            bad = deepcopy(original)
            bad[part][key] = value
            with self.assertRaises(ValueError):
                compare_reports(bad, current)
        self.assertEqual(original["workbench"]["coldBuildMs"], 230)
        original["restart"]["seconds"] = 0.2
        current["restart"]["seconds"] = 0.35
        self.assertIn("restart.seconds", compare_reports(original, current)["recheck"])
        current["toolCatalogs"]["core"]["count"] = 20.5
        with self.assertRaises(ValueError):
            compare_reports(original, current)

    def test_offline_baseline_rejects_ambiguous_or_oversize_file(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from tools.check_research_offline import read_baseline
        with TemporaryDirectory() as folder:
            target = Path(folder)/"report.json"
            for encoding in ("utf-8", "utf-8-sig", "utf-16"):
                target.write_text('{"acceptance":1}', encoding=encoding)
                self.assertEqual(read_baseline(target), {"acceptance":1})
            for raw in (b'{"tag":1,"tag":2}', b'{}'+b' '*(1<<20), b'{"bad":NaN}', b'[]'):
                target.write_bytes(raw)
                with self.assertRaises(ValueError):
                    read_baseline(target)

    def test_count_drift_and_extra_work_are_reviewable_even_with_old_timing_layout(self):
        from copy import deepcopy
        from tools.check_research_offline import compare_reports
        old = dict(restart=dict(seconds=0.14, firstLookup=2049),
                   toolCatalogs=dict(core=dict(count=20,jsonBytes=13824),all=dict(count=70,jsonBytes=52802)),
                   table=dict(operations=dict(requests={"workflow-node":2, "workflow-recompute":1,
                                              "workflow-recompute-semantic":2, "workflow-recompute-result":1},
                                              evidenceHashes=9, evidenceBytes=40430)))
        self.assertEqual(compare_reports(old, deepcopy(old))["recheck"], [])
        new = deepcopy(old)
        new["restart"]["stageMs"] = {name:20 for name in (
            "archiveAndHeaders","restoreMap","indexing","replay","matching","finishing","confirm")}
        new["toolCatalogs"]["core"].update(count=19, jsonBytes=13000)
        new["toolCatalogs"]["all"].update(count=71, jsonBytes=53000)
        new["table"]["operations"]["requests"]["workflow-node"] = 1
        new["table"]["operations"].update(evidenceHashes=10, evidenceBytes=39000)
        comparison = compare_reports(old, new)
        self.assertEqual(comparison["recheck"], ["table.operations.evidenceHashes",
            "table.operations.requests.workflow-node", "toolCatalogs.all.count",
            "toolCatalogs.all.jsonBytes", "toolCatalogs.core.count"])
        self.assertEqual(comparison["delta"]["toolCatalogs.core.jsonBytes"], -824)
        self.assertNotIn("restart.stageMs.matching", comparison["delta"])

    def test_identically_damaged_evidence_never_certifies_itself(self):
        from tools.check_research_offline import compare_reports
        for report in (
            dict(publication=dict(pdfTextSha256=["a"*64,"b"*64,"c"*64])),
            dict(publication=dict(pdfTextSha256=["a"*64]*3)),
            dict(publication=dict(operations=dict(requests={"workflow-recompute-revision-apply":0}))),
            dict(table=dict(operations=dict(requests={"workflow-recompute":0}))),
            dict(table=dict(rows=1000,changes=[],scienceSha256="a"*64)),
            dict(restart=dict(savedRows=2048, firstLookup=2048, lookups=2048, matched=4096)),
        ):
            report.setdefault("restart", {})
            with self.subTest(fields=list(report)), self.assertRaises(ValueError):
                compare_reports(report, report)

    def test_failure_messages_do_not_echo_untrusted_baseline_fields(self):
        from tools.check_research_offline import compare_reports
        bad = dict(restart={}, workbench={"sensitive-name":-4})
        with self.assertRaises(ValueError) as exc:
            compare_reports(bad, dict(restart={}, workbench={}))
        self.assertNotIn("sensitive-name", str(exc.exception))

    def test_sparse_optional_rpc_counts_can_appear_or_disappear_without_exposing_old_names(self):
        from tools.check_research_offline import compare_reports
        def report(**extra):
            requests = {"workflow-recompute":1, "workflow-recompute-semantic":2,
                        "workflow-recompute-result":1, **extra}
            return dict(table=dict(operations=dict(requests=requests)), restart={})
        old = report(**{"sensitive-old-action":2})
        now = report(**{"extra-read":1})
        review = compare_reports(old, now)
        self.assertEqual(review["delta"]["table.operations.requests.extra-read"], 1)
        self.assertIn("table.operations.requests.extra-read", review["recheck"])
        self.assertNotIn("sensitive-old-action", json.dumps(review))
        self.assertIn("table.operations.requests", compare_reports(old,report())["recheck"])
        now["table"]["operations"]["requests"].pop("workflow-recompute-result")
        with self.assertRaises(ValueError):
            compare_reports(old, now)

    def test_full_scientific_identity_is_recomputed_before_accepting_an_equal_report(self):
        import hashlib
        from tools.check_research_offline import compare_reports
        science = dict(before="a"*64, after="b"*64, script="c"*64,
                       originalInputSha256="d"*64, updatedInputSha256="e"*64, rows=1, originalRows=1,
                       recomputed=["main"], kept=[], keys={"id":"id"}, matched=1, moved=0, added=0,
                       removed=0, changedRows=0, changedCells=0, changes=[])
        science["scienceSha256"] = hashlib.sha256(json.dumps(science, sort_keys=True, separators=(",",":")).encode()).hexdigest()
        report = dict(table=science, restart={})
        self.assertEqual(compare_reports(report,report), dict(delta={},recheck=[]))
        science["matched"] = 0
        with self.assertRaisesRegex(ValueError, "digest"):
            compare_reports(report,report)

    def test_browser_replay_records_each_permitted_pair_and_index_from_the_fixture(self):
        from types import SimpleNamespace
        from tools.check_research_browser import sample_tables
        seen = []
        def query(op, **args):
            self.assertEqual((op,args["resultId"],args["path"]), ("semantic","source","means.csv"))
            if not args["keys"]:
                return dict(table=dict(columns=["x","y"],canTrack=True,status="fields"))
            choice = tuple(args["keys"].items())
            seen.append((choice,args["temporaryIndex"]))
            return dict(table=dict(keys=dict(choice),status="compared"))
        tables = sample_tables(SimpleNamespace(call=query,result={"id":"source"}))
        self.assertFalse(tables["header"]["canTrack"])
        self.assertEqual(len(set(seen)),12)
        self.assertEqual(tables["temporary"]["x||y"]["keys"],dict(id="x",time="y"))
        self.assertEqual(tables["memory"]["y|x|"]["keys"],dict(id="y",group="x"))
        self.assertNotIn("x|x|", tables["memory"])

    def cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", benchmark.__file__, *args],
                              capture_output=True, encoding="utf-8", timeout=90)

    def test_repeat_bounds(self):
        for value in ("0", "6"):
            reply = self.cli("--repeat", value)
            self.assertEqual(reply.returncode, 2)
            self.assertIn("invalid choice", reply.stderr)

    def test_publication_counts_include_real_lab_calls_outside_the_workflow_convenience_method(self):
        from types import SimpleNamespace
        class Lab:
            def lab_resources(self, project, interface, args):
                return args["action"]
        case = SimpleNamespace(lib=Lab(), rpc=lambda: None)
        with benchmark.operation_counts(case) as counts:
            self.assertEqual(case.lib.lab_resources("p", "r18-front", {"action":"render-pdf-pages"}),
                             "render-pdf-pages")
        self.assertEqual(counts["requests"], {"render-pdf-pages":1})

    def test_offline_review_rejects_changed_supplement_and_inexact_undo(self):
        from tools.check_research_offline import verify_text
        original = b"Slope = 2.\fSupplement 2\f"
        updated = original.replace(b"2", b"3", 1)
        verify_text(original, updated, original)
        for bad in ((original, original, original),
                    (original, updated.replace(b"Supplement 2", b"Supplement 3"), original),
                    (original, updated, updated)):
            with self.assertRaises(ValueError):
                verify_text(*bad)

    def test_reopen_breakdown_requires_the_real_read_sequence_without_job_recovery(self):
        from tools.check_research_offline import measure_reopen
        from workbench.jobs import Jobs
        class Lab:
            def lab_resources(self, project, interface, args):
                return {"ok":True}
        def read():
            for action in ("workflows-list","workflow-topology","workflow-recompute-result"):
                Lab().lab_resources("test","r18-front",dict(action=action))
        stages = measure_reopen(Lab, read)
        self.assertEqual(set(stages), {"beforeFirstRead","listing","impact","source","total"})
        self.assertGreaterEqual(stages["total"], sum(stages[k] for k in ("listing","impact","source"))-0.01)
        for bad in (lambda:None,lambda:(read(),read()),lambda:Jobs._recover(None,None,deliver=False)):
            with self.assertRaises(AssertionError):
                measure_reopen(Lab,bad)

    def test_synthetic_repeat_matches_single_across_indexes(self):
        single = self.cli()
        self.assertEqual(single.returncode, 0, single.stderr)
        baseline = json.loads(single.stdout)
        self.assertGreater(baseline["seconds"], 0)
        stages = baseline["stageMs"]
        self.assertEqual(set(stages), {"archiveAndVerify", "headersAndHashes", "indexing", "matching",
                                       "finishing", "confirm", "comparisonTotal", "exportVerify"})
        self.assertGreater(min(stages.values()), 0)
        self.assertAlmostEqual(sum(stages.values()) - stages["exportVerify"], 2 * stages["comparisonTotal"], delta=0.01)
        self.assertLess(stages["comparisonTotal"] + stages["exportVerify"], baseline["seconds"] * 1000)
        counts = baseline["operations"]
        self.assertEqual(counts["requests"]["workflow-recompute-semantic"], 2)
        self.assertEqual(counts["requests"]["workflow-recompute"], 1)
        self.assertEqual(counts["requests"]["workflow-recompute-result"], 1)
        self.assertGreater(counts["evidenceHashes"], 0)
        self.assertGreater(counts["evidenceBytes"], 1000)
        repeated = self.cli("--repeat", "2", "--temporary-index", "--rows", "1000")
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        result = json.loads(repeated.stdout)
        self.assertEqual(result["index"], "temporary")
        self.assertEqual(result["scienceSha256"], baseline["scienceSha256"])
        self.assertEqual(result["operations"], counts)
        self.assertEqual(result["matched"], 1000)
        self.assertEqual(result["changes"][0]["key"], ["000009", "B", "1"])
        self.assertEqual(len(result["samples"]), 2)
        seconds = [s["seconds"] for s in result["samples"]]
        self.assertEqual(result["medianSeconds"], sum(seconds) / 2)
        for name in stages:
            a, b = (s["stageMs"][name] for s in result["samples"])
            self.assertEqual(result["stageStatsMs"][name], dict(min=min(a, b), median=(a+b)/2, max=max(a, b)))
        if sys.platform in ("linux", "darwin", "win32"):
            peaks = [s["peakRssBytes"] for s in result["samples"]]
            self.assertGreater(min(peaks), 0)
            self.assertEqual(result["maxPeakRssBytes"], max(peaks))

    def test_stages_start_at_first_batch_and_exclude_blocked_request(self):
        import local_semantic_compare as scanner
        seen = []
        def send(data):
            return scanner.inspect(data, data, "demo.csv", {"id":"id"},
                                   progress=lambda stage, rows: seen.append((stage, rows)))

        stages = {}
        blocked = benchmark._time_comparison(stages, send, b"id,value\na,1\na,2\n")
        self.assertEqual((blocked["status"], stages), ("blocked", {}))
        seen.clear()
        with patch.object(benchmark, "perf_counter", side_effect=[1, 2, 4, 7, 11, 16, 22]):
            result = benchmark._time_comparison(stages, send, b"id,value\na,1\nb,2\n")
        self.assertEqual(result["matchedRows"], 2)
        self.assertIn(("indexing", 2), seen)
        self.assertIn(("finishing", 2), seen)
        self.assertEqual(stages, dict(archiveAndVerify=1000, headersAndHashes=2000, indexing=3000,
                                      matching=4000, finishing=5000, confirm=6000, comparisonTotal=21000))

    def test_incomplete_samples_and_child_failure_do_not_produce_a_summary(self):
        incomplete = subprocess.CompletedProcess([], 0, '{"seconds":1,"peakRssBytes":100}')
        with patch.object(subprocess, "run", return_value=incomplete):
            with self.assertRaisesRegex(RuntimeError, "digest"):
                benchmark.repeat(2, [])
        with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, [])):
            with self.assertRaises(subprocess.CalledProcessError):
                benchmark.repeat(2, [])

    def test_drift_rejects_report_even_with_same_claimed_digest(self):
        def sample(value):
            return subprocess.CompletedProcess([], 0, json.dumps(dict(
                seconds=1.0, peakRssBytes=100, scienceSha256="a"*64, after=value,
                stageMs=dict(archiveAndVerify=1, headersAndHashes=1, indexing=1, matching=1,
                             finishing=1, confirm=1, comparisonTotal=6, exportVerify=2))))
        with patch.object(subprocess, "run", side_effect=[sample("a"*64), sample("b"*64)]):
            with self.assertRaisesRegex(RuntimeError, "drift"):
                benchmark.repeat(2, ["--rows", "1000"])

    def test_invalid_stage_measurements_stop_repeated_benchmark(self):
        valid = dict(archiveAndVerify=1, headersAndHashes=1, indexing=1, matching=1,
                     finishing=1, confirm=1, comparisonTotal=6, exportVerify=2)
        empty = dict.fromkeys(valid, 0)
        for bad in (None, {}, empty, valid | {"confirm": -1, "indexing": 3}, valid | {"matching": True},
                    valid | {"finishing": float("nan")}, valid | {"exportVerify": float("inf")},
                    valid | {"comparisonTotal": 3}, valid | {"exportVerify": 1500}):
            report = dict(seconds=1.0, peakRssBytes=200, scienceSha256="a"*64, stageMs=bad)
            with self.assertRaisesRegex(RuntimeError, "stage"):
                benchmark.sample_metrics(report, 1)
        # Stage timings have 1 µs resolution, the full elapsed time is rounded to 1 ms.
        tiny = empty | {"comparisonTotal": 0.501, "matching": 0.501, "exportVerify": 1000}
        benchmark.sample_metrics(dict(seconds=1.0, peakRssBytes=200, scienceSha256="a"*64, stageMs=tiny), 1)
