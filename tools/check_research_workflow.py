"""Offline synthetic regression. Run with python -B tools/check_research_workflow.py --rows 1000000."""
import argparse
import base64
from collections import Counter
from contextlib import contextmanager
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parents[1]
COMPARISON_STAGES = ("archiveAndVerify", "headersAndHashes", "indexing", "matching", "finishing", "confirm")


def _time_comparison(stages, dispatch, *request):
    """Measure the successful comparison RPC only. The intentionally ambiguous ID fails earlier."""
    import local_semantic_compare as scanner
    inspect = scanner.inspect
    marks = {}

    def measured(*args, progress=None, **options):
        def advance(stage, rows):
            if stage not in marks:
                marks[stage] = perf_counter()
            if progress is not None:
                progress(stage, rows)

        marks["headersAndHashes"] = perf_counter()
        result = inspect(*args, progress=advance, **options)
        if result["status"] == "compared":
            marks["confirm"] = perf_counter()
        return result

    with patch.object(scanner, "inspect", measured):
        marks["archiveAndVerify"] = perf_counter()
        reply = dispatch(*request)
        end = perf_counter()
    if "confirm" in marks:
        starts = [marks[name] for name in COMPARISON_STAGES]
        for name, start, stop in zip(COMPARISON_STAGES, starts, starts[1:] + [end], strict=True):
            stages[name] = round(1000 * (stop - start), 3)
        stages["comparisonTotal"] = round(1000 * (end - starts[0]), 3)
    return reply


def verify_export(case, result, comparison):
    reply = case.call("result", resultId=result["id"], download=True)
    payload = base64.b64decode(reply["base64"],validate=True)
    case.assertEqual(hashlib.sha256(payload).hexdigest(),result["archiveSha256"])
    with zipfile.ZipFile(io.BytesIO(payload)) as files:
        manifest = json.loads(files.read("manifest.json"))
        case.assertEqual(manifest["id"],result["id"])
        case.assertEqual(manifest["kept"],["keep"])
        case.assertEqual(manifest["inputs"]["series.csv"],hashlib.sha256(case.src.read_bytes()).hexdigest())
        case.assertEqual([step["id"] for step in manifest["steps"]],result["nodes"])
        case.assertEqual([run["node"] for run in manifest["executions"]],["means"])
        case.assertEqual(manifest["executions"][0]["transport"],"host")
        for side in ("before","after"):
            name = side+"/means.csv"
            actual = hashlib.sha256(files.read(name)).hexdigest()
            case.assertEqual(actual,comparison[side+"Sha256"])
            case.assertEqual(actual,manifest["files"][name])
    return manifest


def verified_engine(case, manifest):
    """Only attribute a separate offline probe to the launcher recorded for this job."""
    from workbench import capability_matrix, runtime_paths
    stamp = manifest["steps"][0]["launcherStamp"]
    case.assertEqual(runtime_paths.python_launcher_stamp(),stamp)
    report = capability_matrix.python_report()
    case.assertTrue(report["ok"])
    case.assertEqual(runtime_paths.python_launcher_stamp(report["path"]),stamp)
    path = os.path.normcase(os.path.abspath(report["path"]))
    receipt = manifest["executions"][0]
    case.assertEqual(hashlib.sha256(os.fsencode(path)).hexdigest(),receipt["launcherPathSha256"])
    case.assertEqual(receipt.get("version"),report["version"],"Missing or mismatched Python startup receipt")
    return receipt["version"]


def peak_rss():
    """Current benchmark process only. Do not sum concurrent process high-water marks."""
    if sys.platform == "win32":
        from frontend.tests.win_metrics import _Memory, kernel, c, w
        counters = _Memory(size=c.sizeof(_Memory))
        kernel.GetCurrentProcess.restype = w.HANDLE
        handle = w.HANDLE(kernel.GetCurrentProcess())
        if not kernel.K32GetProcessMemoryInfo(handle, c.byref(counters), counters.size):
            raise c.WinError(c.get_last_error())
        return counters.peak, "PeakWorkingSetSize"
    if sys.platform in ("linux", "darwin"):
        import resource
        scale = 1024 if sys.platform == "linux" else 1
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale, "ru_maxrss"
    return None, "unsupported"


@contextmanager
def operation_counts(case, stages=None):
    """Count lab RPCs and full FileCheck digests, not clicks or physical disk I/O."""
    from workbench import file_evidence
    counts = dict(requests=Counter(), evidenceHashes=0, evidenceBytes=0)
    library = type(case.lib)
    dispatch = library.lab_resources

    def request(instance, project, interface, args):
        counts["requests"][args["action"]] += 1
        if stages is not None and args["action"] == "workflow-recompute-semantic":
            return _time_comparison(stages, dispatch, instance, project, interface, args)
        return dispatch(instance, project, interface, args)

    def measure(stream, algorithm):
        size = os.fstat(stream.fileno()).st_size
        digest = hashlib.file_digest(stream, algorithm)
        counts["evidenceHashes"] += 1
        counts["evidenceBytes"] += size
        return digest

    with patch.object(library, "lab_resources", request), patch.object(file_evidence, "hashlib", SimpleNamespace(file_digest=measure)):
        yield counts


def run(rows, initial, temporary):
    from frontend.tests.test_workflow_publication import Publication
    case = Publication()
    started = perf_counter()
    try:
        case.setUp()
        original = hashlib.sha256(case.src.read_bytes()).hexdigest()
        stages = {}
        with operation_counts(case, stages) as counts:
            result, view = case.check_series(rows,initial,temporary=temporary)
            exporting = perf_counter()
            manifest = verify_export(case,result,view)
            stages["exportVerify"] = round(1000 * (perf_counter() - exporting), 3)
        case.assertEqual(result["nodes"],["means","verify"])
        elapsed = round(perf_counter()-started,3)
        _validate_stages(stages, elapsed)
        peak, source = peak_rss()
        engine = verified_engine(case,manifest)
        science = dict(before=view["beforeSha256"],after=view["afterSha256"],script=manifest["steps"][0]["codeSha256"],
                    originalInputSha256=original,updatedInputSha256=manifest["inputs"]["series.csv"],
                    rows=rows,originalRows=initial,
                    recomputed=result["nodes"],kept=manifest["kept"],keys=view["keys"],
                    matched=view["matchedRows"],moved=view["movedRows"],added=view["addedRows"],
                    removed=view["removedRows"],changedRows=view["changedRows"],changedCells=view["changedCells"],
                    changes=view["changes"])
        digest = hashlib.sha256(json.dumps(science,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        return dict(**science,scienceSha256=digest,operations=counts,engine=engine,runner=sys.version.split()[0],
                    transport=manifest["executions"][0]["transport"],engineSource="startup-receipt-and-matched-probe",
                    index=view.get("indexMode","memory"),platform=sys.platform,
                    seconds=elapsed,timingScope="fixture setup through export verification, excluding probe and cleanup",
                    stageMs=stages,stageScope="successful semantic RPC, including authorization, archive read and final "
                    "verification; indexing and matching include CSV parsing. Export verification timed separately.",
                    peakRssBytes=peak,peakSource=source,
                    peakScope="benchmark process from startup through export verification, excluding child processes")
    finally:
        case.doCleanups()


def offline(event,args):
    if event in {"socket.connect","socket.getaddrinfo","socket.bind"}:
        raise RuntimeError("Network activity is outside this offline benchmark")


def _validate_stages(stages, seconds):
    if not isinstance(stages, dict) or set(stages) != {*COMPARISON_STAGES, "comparisonTotal", "exportVerify"}:
        raise RuntimeError("Missing stage timings")
    if any(type(ms) not in (float, int) or not math.isfinite(ms) or ms < 0 for ms in stages.values()):
        raise RuntimeError("Invalid stage timing")
    total = stages["comparisonTotal"]
    if not math.isclose(sum(stages[name] for name in COMPARISON_STAGES), total, abs_tol=0.005):
        raise RuntimeError("Inconsistent stage timings")
    # Elapsed is rounded to 1 ms, both component times to 1 µs.
    if total <= 0 or total + stages["exportVerify"] > seconds * 1000 + 0.501:
        raise RuntimeError("Inconsistent stage total")


def sample_metrics(report, number):
    if not re.fullmatch(r"[0-9a-f]{64}", report.get("scienceSha256", "")):
        raise RuntimeError(f"Missing or invalid science digest in run {number}")
    seconds, peak = report.pop("seconds"), report.pop("peakRssBytes")
    valid_peak = peak is None if report.get("peakSource") == "unsupported" else type(peak) is int and peak > 0
    if not math.isfinite(seconds) or seconds <= 0 or not valid_peak:
        raise RuntimeError(f"Invalid benchmark metrics in run {number}")
    stages = report.pop("stageMs", None)
    _validate_stages(stages, seconds)
    return dict(seconds=seconds, peakRssBytes=peak, stageMs=stages)


def _stage_stats(samples):
    stats = {}
    for name in samples[0]["stageMs"]:
        times = [s["stageMs"][name] for s in samples]
        stats[name] = dict(min=min(times), median=median(times), max=max(times))
    return stats


def repeat(count, args):
    command = [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), *args]
    samples = []
    baseline = None
    for number in range(1, count + 1):
        reply = subprocess.run(command, check=True, stdout=subprocess.PIPE, encoding="utf-8", timeout=900)
        report = json.loads(reply.stdout)
        samples.append(sample_metrics(report, number))
        if baseline is None:
            baseline = report
        elif report != baseline:
            fields = sorted(k for k in baseline.keys() | report.keys() if baseline.get(k) != report.get(k))
            raise RuntimeError(f"Benchmark result drift in run {number}: {fields}")
    times = [s["seconds"] for s in samples]
    peaks = [s["peakRssBytes"] for s in samples]
    return dict(**baseline, repeat=count, samples=samples, medianSeconds=median(times), stageStatsMs=_stage_stats(samples),
                minSeconds=min(times), maxSeconds=max(times), maxPeakRssBytes=None if None in peaks else max(peaks))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows",type=int,choices=(1000,100000,1000000),default=1000)
    parser.add_argument("--growth",action="store_true",help="Compare 100,000 original rows with 1,000,000 rows")
    parser.add_argument("--temporary-index",action="store_true",
                        help="Use a temporary SQLite index containing keyed hashes and positions")
    parser.add_argument("--repeat",type=int,choices=range(1,6),default=1,
                        help="Repeat in fresh processes and require identical scientific results")
    options = parser.parse_args()
    sys.path[:0] = [str(ROOT),str(ROOT/"frontend"),str(ROOT/"frontend/tests")]
    sys.addaudithook(offline)
    rows = 1000000 if options.growth else options.rows
    initial = 100000 if options.growth else rows
    if options.repeat > 1:
        args = ["--growth"] if options.growth else ["--rows", str(rows)]
        if options.temporary_index:
            args.append("--temporary-index")
        report = repeat(options.repeat, args)
    else:
        with patch("workbench.runtime_paths._inspect_local_image_id",return_value=None):
            report = run(rows,initial,options.temporary_index)
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=="__main__":
    main()
