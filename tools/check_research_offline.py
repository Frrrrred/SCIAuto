"""Offline synthetic acceptance. --suite adds crash, upgrade and tool checks.
Use --suite --baseline previous.json to compare a prior suite run on the same machine.
Timings are individual observations, not pass/fail criteria.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from time import perf_counter
from unittest.mock import patch


def verify_text(original, edited, restored):
    first, supplement, end = original.split(b"\f")
    if not supplement.strip() or end.strip() or first.count(b"Slope = 2.") != 1:
        raise ValueError("Unexpected original regression report")
    if edited != original.replace(b"Slope = 2.", b"Slope = 3.", 1) or restored != original:
        raise ValueError("Unexpected correction, supplement or undo")


def _exports(case):
    records = case.call("versions")["versions"][0]["papers"]
    case.assertEqual([p["rev"] for p in records], [5, 4, 3])
    texts = []
    for record in reversed(records):
        review = {k:record[k] for k in ("kind", "rev", "sha256")}
        reply = case.call("backup", versionId=case.version, reviewed=review)
        pdf = base64.b64decode(reply["base64"], validate=True)
        case.assertEqual(hashlib.sha256(pdf).hexdigest(), record["sha256"])
        text = subprocess.check_output(["pdftotext", "-enc", "UTF-8", "-", "-"], input=pdf, timeout=30)
        texts.append(text.replace(b"\r\n", b"\n"))
    verify_text(*texts)
    return [hashlib.sha256(text).hexdigest() for text in texts]


def _elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


def _assets():
    import local_assets
    with tempfile.TemporaryDirectory() as cache, patch.dict(os.environ, SCIAUTO_UI_MODE="open",
                                                            SCIAUTO_BUILD_CACHE=cache):
        start = perf_counter()
        site = local_assets.build()
        cold = _elapsed(start)
        start = perf_counter()
        if local_assets.build() != site or not (site / "index.html").is_file():
            raise ValueError("Workbench cache mismatch")
        # The output directory is named for the verified contents of the complete bundle.
        return dict(coldBuildMs=cold, warmBuildMs=_elapsed(start), bundleSha256=site.name)


def measure_reopen(library, inspect):
    """Time only the local research overview, excluding the desktop process startup."""
    from workbench.jobs import Jobs
    dispatch = library.lab_resources
    actions = []
    stages = {}
    names = {"workflows-list":"listing", "workflow-topology":"impact", "workflow-recompute-result":"source"}

    def timed(instance, project, interface, args):
        if not actions:
            stages["beforeFirstRead"] = _elapsed(start)
        action = args["action"]
        actions.append(action)
        then = perf_counter()
        reply = dispatch(instance, project, interface, args)
        if action in names:
            stages[names[action]] = _elapsed(then)
        return reply

    with patch.object(library, "lab_resources", timed), \
         patch.object(Jobs, "_recover", side_effect=AssertionError("Research reads triggered chat recovery")):
        start = perf_counter()
        inspect()
        stages["total"] = _elapsed(start)
    if actions != list(names):
        raise AssertionError(f"Unexpected research read sequence: {actions}")
    return stages


def _publication(bench, replay):
    from frontend.tests.test_workflow_publication import Publication
    from local_backend import Library
    case = Publication()
    start = perf_counter()
    try:
        case.setUp()
        with bench.operation_counts(case) as counts:
            chart = replay.review(case, revisions=True)
            reopen = measure_reopen(Library, lambda: replay.inspect(case, chart))
            updated = replay.revision(case, 3, "correct")
            replay.render_pair(case, updated)
            undo = replay.revision(case, 4, "undo")
            case.assertEqual(updated["pdf"], undo["beforePdf"])
            case.lib = Library(case.home / "projects", [])
            texts = _exports(case)
            case.assertEqual(case.checkpoint.read_bytes(), case.original)
        return dict(operations=counts, totalMs=_elapsed(start),
                    reopenAndInspectMs=reopen["total"], reopenStagesMs=reopen,
                    revisions=[3,4,5], pdfTextSha256=texts)
    finally:
        case.doCleanups()


def _catalogs():
    from workbench import research_mcp_server, toolpack_router
    result = {}

    def record(label, tools):
        names = [tool["name"] for tool in tools]
        if not names or len(set(names)) != len(names):
            raise ValueError(f"Empty or duplicate tool names in {label}")
        raw = json.dumps(tools, ensure_ascii=False, separators=(",", ":")).encode()
        result[label] = dict(count=len(names), jsonBytes=len(raw), schemaSha256=hashlib.sha256(raw).hexdigest())

    with tempfile.TemporaryDirectory() as folder, patch.object(Path, "home", return_value=Path(folder)):
        for label, prompt, files in (("core", "", []), ("table", "compare observations by id", ["data.csv"]),
                                     ("plot", "ggplot2", ["plot.R"]), ("all", "", [])):
            opts = dict(workspacePath=folder)
            if label == "all":
                opts["toolpacks"] = "all"
            record(label, toolpack_router.offered_tools(prompt=prompt, files=files, options=opts))
        record("mcp", research_mcp_server.handle_jsonrpc_message({"method":"tools/list"})["result"]["tools"])
    return result


def _checks():
    task = "frontend.tests.test_semantic_progress.SemanticProgress."
    names = ["frontend.tests.test_research_upgrade", "frontend.tests.test_research_interruption",
             task + "test_history_clone_keeps_results_but_never_copies_local_pair_positions",
             task + "test_clone_requires_same_registered_identity",
             task + "test_clone_checks_unresolved_ledger_even_if_json_is_complete"]
    completed = []

    class Record(unittest.TestResult):
        def addSuccess(self, test):
            super().addSuccess(test)
            completed.append(test.id())

    result = unittest.defaultTestLoader.loadTestsFromNames(names).run(Record())
    if not result.wasSuccessful() or not completed or len(completed) != result.testsRun:
        raise RuntimeError(f"Incomplete acceptance: {result.errors + result.failures + result.skipped}")
    return sorted(completed)


def read_baseline(path):
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError("Duplicate keys in baseline")
        return data

    def invalid(value):
        raise ValueError(f"Invalid number in baseline: {value}")

    if not path.is_file():
        raise ValueError("Expected a local JSON file")
    with path.open("rb") as stream:
        raw = stream.read((1 << 20) + 1)
    if len(raw) > 1 << 20:
        raise ValueError("Baseline exceeds 1 MiB")
    # json.loads also handles UTF-16 redirected by Windows PowerShell.
    data = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
    if not isinstance(data, dict) or type(data.get("acceptance")) is not int or data["acceptance"] != 1:
        raise ValueError("Expected a --suite report")
    return data


def _timing_floor(path):
    if path.endswith(".seconds"):
        return 0.02
    if path.endswith("Ms") or ".stageMs." in path or ".reopenStagesMs." in path:
        return 20
    return None


def _split_report(report):
    """Keep scientific results and environment in the equality check."""
    metrics = {}
    groups = {"stageMs", "operations", "reopenStagesMs", "toolCatalogs", "workbench"}
    fields = {"seconds", "peakRssBytes", "peakBytes", "saveMs", "totalMs", "reopenAndInspectMs"}

    def visit(data, prefix="", measured=False):
        fixed = {}
        for key, value in data.items():
            path = prefix + key
            if path == "comparison":
                continue
            if prefix.startswith("toolCatalogs.") and key == "schemaSha256":
                continue  # Compared separately from numeric metrics, including pre-digest baselines.
            if path == "workbench.bundleSha256":
                if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
                    raise ValueError("Invalid workbench bundle digest")
                continue
            if isinstance(value, dict):
                fixed[key] = visit(value, path + ".", measured or key in groups)
            elif measured or key in fields:
                if value is None and key in ("peakRssBytes", "peakBytes") and report["table"].get("peakSource") == "unsupported":
                    fixed[key] = None
                    continue
                if type(value) not in (int, float) or not 0 <= value < 2**63:
                    raise ValueError("Invalid or nonnumeric measurement")
                if _timing_floor(path) is None and type(value) is not int:
                    raise ValueError("Expected an integer count")
                if path in metrics or (key in ("seconds", "peakRssBytes", "peakBytes", "count", "jsonBytes") and value == 0):
                    raise ValueError("Invalid or duplicate measurement")
                metrics[path] = value
            else:
                fixed[key] = value
        return fixed

    return json.dumps(visit(report), sort_keys=True, allow_nan=False), metrics


def _check_resume_counts(restart):
    if "savedRows" in restart:
        saved = restart["savedRows"]
        if (any(type(restart.get(k)) is not int for k in ("savedRows","matched","firstLookup","lookups"))
                or not 0 < saved < restart["matched"] or restart["firstLookup"] != saved + 1
                or restart["lookups"] != restart["matched"] - saved):
            raise ValueError("Recovery row counts or first resumed lookup do not match")


def _check_restart(report):
    from tools.check_semantic_restart import STAGES
    restart = report["restart"]
    _check_resume_counts(restart)
    if "stageMs" not in restart:
        return False
    times = restart["stageMs"]
    if (type(restart.get("seconds")) not in (int,float) or not isinstance(times,dict) or set(times) != set(STAGES)
            or any(type(ms) not in (int,float) or not 0 <= ms < 2**63 for ms in times.values())
            or abs(sum(times.values()) - restart["seconds"]*1000) > 0.51):
        raise ValueError("Invalid or incomplete recovery timings")
    return True


_SCIENCE_FIELDS = (
    "before", "after", "script", "originalInputSha256", "updatedInputSha256", "rows", "originalRows",
    "recomputed", "kept", "keys", "matched", "moved", "added", "removed", "changedRows", "changedCells", "changes")


def _check_science(table):
    # Recompute the benchmark's scientific identity independently of its timing envelope.
    if not table.keys() >= set(_SCIENCE_FIELDS):
        raise ValueError("Incomplete scientific result")
    values = {key:table[key] for key in _SCIENCE_FIELDS}
    raw = json.dumps(values, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if hashlib.sha256(raw).hexdigest() != table.get("scienceSha256"):
        raise ValueError("Scientific result does not match its digest")


def _check_undo(publication):
    hashes = publication.get("pdfTextSha256")
    if (not isinstance(hashes,list) or len(hashes) != 3 or
            not all(isinstance(h,str) and re.fullmatch("[a-f0-9]{64}",h) for h in hashes)
            or hashes[0] != hashes[2] or hashes[0] == hashes[1]):
        raise ValueError("Publication correction or undo not confirmed")


def _check_requests(section, required):
    operations = section.get("operations")
    requests = operations.get("requests") if isinstance(operations, dict) else None
    if not isinstance(requests,dict) or any(type(requests.get(k)) is not int or requests[k] < 1 for k in required):
        raise ValueError("Missing a required research operation")


def _catalog_hashes(report):
    catalogs = report.get("toolCatalogs", {})
    if not isinstance(catalogs, dict) or not all(isinstance(item, dict) for item in catalogs.values()):
        raise ValueError("Invalid tool catalog measurements")
    hashes = {name:item["schemaSha256"] for name,item in catalogs.items() if "schemaSha256" in item}
    if hashes and (len(hashes) != len(catalogs) or
                   not all(isinstance(h,str) and re.fullmatch("[a-f0-9]{64}", h) for h in hashes.values())):
        raise ValueError("Missing or invalid tool catalog digest")
    return hashes


def _check_results(report, *, suite=False):
    # compare_reports also accepts focused measurements from earlier benchmark callers.
    table, publication = report.get("table", {}), report.get("publication", {})
    if suite or "changes" in table:
        _check_science(table)
    if suite or "pdfTextSha256" in publication:
        _check_undo(publication)
    if suite or "operations" in table:
        _check_requests(table, ("workflow-recompute", "workflow-recompute-semantic", "workflow-recompute-result"))
    if suite or "operations" in publication:
        _check_requests(publication, ("workflow-recompute-paper-apply", "workflow-recompute-revision-apply",
                                      "render-pdf-pages", "workflow-recompute-backup"))
    return _catalog_hashes(report)


def _recheck(path, diff, prior):
    floor = _timing_floor(path)
    if floor is not None:
        return diff > max(floor, 0.2 * prior)
    if ".operations.requests." in path or path.endswith(".count"):
        return diff != 0
    return diff > 0 and path.endswith((".jsonBytes", ".evidenceHashes", ".evidenceBytes"))


def _sparse_requests(old, new):
    # Counter omits unused operations. Report vanished names only as a group:
    # a baseline supplied on the command line is not a trusted source of labels.
    removed = set()
    for key in old.keys() ^ new.keys():
        section, _, suffix = key.partition(".operations.requests.")
        if section not in ("table", "publication") or not suffix:
            raise ValueError("Different measurement set. Cannot compare.")
        if key in old:
            removed.add(section + ".operations.requests")
        else:
            old[key] = 0
    return removed


def compare_reports(previous, current):
    prior_catalogs = _check_results(previous)
    catalogs = _check_results(current)
    if prior_catalogs and not catalogs:
        raise ValueError("Current tool catalog digests missing")
    # Older reports had only the total. Never invent per-stage deltas for them.
    previous_stages = _check_restart(previous)
    if _check_restart(current) and not previous_stages:
        current = dict(current, restart={k:v for k,v in current["restart"].items() if k != "stageMs"})
    before, old = _split_report(previous)
    after, new = _split_report(current)
    if before != after:
        raise ValueError("Different results, checks or environment. Cannot compare.")
    removed = _sparse_requests(old, new)
    delta = {key:round(value - old[key], 4) for key, value in new.items()}
    # Avoid flagging tiny timing fluctuations. All measurements remain available.
    recheck = {key for key, diff in delta.items() if _recheck(key, diff, old[key])}
    previous_bundle = previous.get("workbench", {}).get("bundleSha256")
    if previous_bundle:
        bundle = current["workbench"].get("bundleSha256")
        if not bundle:
            raise ValueError("Current workbench bundle digest missing")
        if previous_bundle != bundle:
            recheck.add("workbench.bundleSha256")
    if prior_catalogs:
        recheck.update(f"toolCatalogs.{name}.schemaSha256" for name, digest in catalogs.items()
                       if prior_catalogs.get(name) != digest)
    return dict(delta=delta, recheck=sorted(recheck | removed))


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", action="store_true", help="also check restart, old schemas and tool catalogs")
    parser.add_argument("--baseline", type=Path, help="previous --suite JSON on the same machine")
    args = parser.parse_args()
    if args.baseline and not args.suite:
        parser.error("--baseline requires --suite")
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root/"frontend"), str(root/"frontend/tests")]
    from tools import check_research_browser as replay, check_research_workflow as bench
    sys.addaudithook(bench.offline)
    previous = None
    if args.baseline:
        try:
            previous = read_baseline(args.baseline)
            bench.sample_metrics(dict(previous["table"]), "baseline")
            _check_results(previous, suite=True)
            _check_restart(previous)
            _split_report(previous)
        except (OSError, KeyError, TypeError, AttributeError, RuntimeError, ValueError, OverflowError, RecursionError):
            parser.error("Invalid baseline. Check the scientific digest, correction and undo, operations and timings.")
    with patch("workbench.runtime_paths._inspect_local_image_id", return_value=None):
        assets = _assets()
        table = bench.run(1000, 1000, False)
        report = dict(workbench=assets, table=table, publication=_publication(bench, replay))
        if args.suite:
            from tools import check_semantic_restart
            report.update(acceptance=1, restart=check_semantic_restart.run(4096),
                          checks=_checks(), toolCatalogs=_catalogs())
            _check_results(report, suite=True)
            if previous is not None:
                report["comparison"] = compare_reports(previous, report)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
