"""Offline restart acceptance using a fresh synthetic project and two short-lived workers."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
STAGES = ("archiveAndHeaders", "restoreMap", "indexing", "replay", "matching", "finishing", "confirm")


def _save(case, target, keys, boundary):
    import local_semantic_compare as engine
    params = dict(target,requestId=uuid4().hex)
    match = engine._match

    def pause(db, raw, pos, index):
        if pos==boundary+1:
            live = case.call("semantic-control",**params)["progress"]
            case.assertTrue(live["canPause"])
            reply = case.call("semantic-control",**params,pauseId=live["cancelId"])
            case.assertTrue(reply["progress"]["pausing"])
        return match(db,raw,pos,index)

    with patch.object(engine,"_match",pause):
        table = case.call("semantic",**params,keys=keys,temporaryIndex=True)["table"]
    case.assertEqual(table["status"],"paused")
    case.assertNotIn("matchedRows",table)
    point = table["checkpoint"]
    case.assertTrue(point["savable"])
    started = perf_counter()
    receipt = case.call("semantic-checkpoint",**target,intent="save",confirmed=True,
                        checkpointId=point["id"],expectedId=None)
    return dict(savedRows=point["rows"],token=receipt["savedId"],saveMs=round((perf_counter()-started)*1000,2))


def _restore(case, target, keys, token):
    import local_semantic_compare as engine
    from tools.check_research_workflow import peak_rss
    header = case.call("semantic",**target,keys=None)["table"]
    case.assertNotIn("checkpoint",header)
    case.assertEqual(header["recovery"]["id"],token)
    case.assertEqual(header["recovery"]["keys"],keys)
    match = engine._match
    counts = dict(lookups=0)
    marks = {}
    inspect = engine.inspect

    def timed(before, after, path, keys, *, progress=None, **options):
        def observe(stage, rows):
            if stage == "matching" and not rows:
                marks["replay"] = perf_counter()
            if stage == "finishing":
                marks["finishing"] = perf_counter()
            return progress(stage, rows) if progress else None

        if keys is not None:
            marks["indexing"] = perf_counter()
        result = inspect(before, after, path, keys, progress=observe, **options)
        marks["restoreMap" if keys is None else "confirm"] = perf_counter()
        return result

    def trace(db, raw, pos, index):
        if not counts["lookups"]:
            marks["matching"] = perf_counter()
            counts["firstLookup"] = pos
        counts["lookups"] += 1
        return match(db,raw,pos,index)

    with patch.object(engine,"_match",trace), patch.object(engine,"inspect",timed):
        marks["archiveAndHeaders"] = perf_counter()
        table = case.call("semantic",**target,keys=keys,temporaryIndex=True,
                          requestId=uuid4().hex,restartId=token)["table"]
        end = perf_counter()
    case.assertEqual(table["status"],"compared")
    starts = [marks[key] for key in STAGES]
    stages = {key:round((stop-start)*1000,3) for key,start,stop in zip(STAGES, starts, starts[1:]+[end])}
    case.assertGreaterEqual(min(stages.values()), 0)
    return dict(table=table,seconds=round(end-starts[0],3),stageMs=stages,peakBytes=peak_rss()[0],**counts)


def _worker():
    from tools.check_research_workflow import offline
    sys.addaudithook(offline)
    from frontend.tests.test_workflow_publication import Publication
    from local_backend import Library
    spec = json.load(sys.stdin)
    case = Publication()
    with patch("workbench.runtime_paths._inspect_local_image_id",return_value=None):
        case.lib = Library(Path(spec["home"])/"projects",[])
        case.pid,case.chat,case.revision = spec["pid"],spec["chat"],spec["revision"]
        op = _save if spec["mode"]=="save" else _restore
        report = op(case,spec["target"],spec["keys"],spec["arg"])
    print(json.dumps(report,allow_nan=False),flush=True)


def _launch(case, target, keys, mode, arg):
    # The dedicated save process exits without running Python's shutdown handlers.
    code = ("import sys, os; sys.path[:0]=sys.argv[1:4]; "
            "from tools.check_semantic_restart import _worker; _worker()")
    if mode=="save":
        code += "; os._exit(73)"
    spec = dict(home=str(case.home),pid=case.pid,chat=case.chat,revision=case.revision,
                target=target,keys=keys,mode=mode,arg=arg)
    reply = subprocess.run([sys.executable,"-I","-B","-X","utf8","-c",code,ROOT,ROOT/"frontend",
                            ROOT/"frontend/tests"],input=json.dumps(spec),capture_output=True,
                           cwd=case.home,timeout=420,encoding="utf8")
    case.assertEqual(reply.returncode,73 if mode=="save" else 0,reply.stderr[-1200:])
    return json.loads(reply.stdout)


def exercise(case, result_id, reference, boundary):
    target = dict(resultId=result_id,path="means.csv")
    def originals():
        return [hashlib.sha256(p.read_bytes()).hexdigest() for p in (case.src,case.output,case.checkpoint)]
    before = originals()
    keys = reference["keys"]
    saved = _launch(case,target,keys,"save",boundary)
    result = _launch(case,target,keys,"restore",saved.pop("token"))
    table = result.pop("table")
    case.assertEqual(table,dict(reference,indexMode="temporary"))
    case.assertEqual(result["firstLookup"],saved["savedRows"]+1)
    case.assertEqual(result["lookups"],table["afterRows"]-saved["savedRows"])
    case.assertEqual(before,originals())
    return dict(**saved,**result,matched=table["matchedRows"],changes=table["changes"],
                before=table["beforeSha256"],after=table["afterSha256"])


def run(rows):
    from tools.check_research_workflow import verify_export
    from frontend.tests.test_workflow_publication import Publication
    case = Publication()
    try:
        with patch("workbench.runtime_paths._inspect_local_image_id",return_value=None):
            case.setUp()
            result,reference = case.check_series(rows)
            manifest = verify_export(case,result,reference)
            receipt = exercise(case,result["id"],reference,rows//2-1024)
            case.assertEqual(verify_export(case,result,reference),manifest)
        return receipt
    finally:
        case.doCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows",type=int,choices=(4096,100000,1000000),default=4096)
    rows = parser.parse_args().rows
    sys.path[:0] = [str(ROOT),str(ROOT/"frontend"),str(ROOT/"frontend/tests")]
    from tools.check_research_workflow import offline
    sys.addaudithook(offline)
    print(json.dumps(run(rows),ensure_ascii=False,allow_nan=False,indent=2))


if __name__=="__main__":
    main()
