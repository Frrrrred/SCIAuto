"""One bounded Windows session. The parent provides only a disposable, unpacked application."""
from contextlib import contextmanager
import hashlib
import inspect
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import time
from threading import Thread
from unittest.mock import patch


ROOT = Path.cwd()
APP = ROOT/"app"
INPUT = b"[0,1,2,3]"
PROJECT = "C4 实验验收 - 合成分类"
FLOWS = {"base_run": (2, 100), "variant_run": (3, 75)}


def sandbox(event, args):
    if event in {"socket.connect", "socket.bind"} and args[1][0] != "127.0.0.1":
        raise PermissionError("Only the test loopback interface is available")
    if event == "socket.getaddrinfo" and args[0] not in ("localhost", "127.0.0.1", None):
        raise PermissionError("External discovery disabled")


def runtime():
    if not sys.flags.isolated or Path(os.environ["SCIAUTO_HOME"]).parent != ROOT/"sandbox":
        raise RuntimeError("Use the isolated candidate runner")
    sys.addaudithook(sandbox)
    sys.path[:0] = [str(APP/"frontend"), str(APP)]
    from local_backend import Library
    from workbench.models import Manager, Preferences
    library = Library(ROOT/"projects", [])
    library.manager = Manager(Preferences(ROOT/"preferences"))
    return library


def program(flow, threshold):
    # A small threshold classifier with a known answer. No scientific dataset or model.
    code = f"""import json
from pathlib import Path
threshold = {threshold}
with open('cases.json') as src:
    xs = json.load(src)
labels = [0, 0, 1, 1]
accuracy = 100 * sum(int(x >= threshold) == y for x, y in zip(xs, labels)) / len(labels)
metric = dict(metric='accuracy', unit='%', value=accuracy, split='test', datasetPath='cases.json',
              sample='fixed', independentUnit='case', uncertaintyRule='fixed cohort', baseline='reference')
Path('{flow}.json').write_text(json.dumps(metric), encoding='utf8')
"""
    args = dict(code=code, checkpoint_id=flow, checkpoint_inputs=["cases.json"], use_docker=False, timeout_sec=30)
    return dict(id="evaluate", tool="sciauto_run_python", title="计算合成样本准确率",
                args=args, inputs=["cases.json"], outputs=[flow+".json"])


def prepare(lib):
    project = lib.create(PROJECT)
    chat = lib.new_chat(project["id"])["id"]
    folder = Path(project["workdir"])
    (folder/"cases.json").write_bytes(INPUT)
    for flow, (threshold, _) in FLOWS.items():
        read = dict(id="verify", after=["evaluate"], tool="sciauto_read_file", args=dict(path=flow+".json"))
        args = dict(action="workflow-create", chat=chat, workflowId=flow, nodes=[program(flow, threshold), read])
        lib.lab_resources(project["id"], "r18-front", args)
        if (folder/(flow+".json")).exists():
            raise AssertionError("Calculation ran before review")
    return project["id"], chat, folder


def resume(lib, stage):
    project, = [p for p in lib.projects() if Path(p["workdir"]) == ROOT/"projects"/PROJECT]
    details = lib.open(project["id"])
    chat, = details["chats"]
    folder = Path(details["workdir"])
    path = folder/"cases.json"
    if stage in ("blocked", "restored"):
        before = INPUT if stage == "blocked" else b"[0,1,2,9]"
        if path.read_bytes() != before:
            raise AssertionError("Unexpected test input")
        path.write_bytes(b"[0,1,2,9]" if stage=="blocked" else INPUT)
    return project["id"], chat["id"], folder


@contextmanager
def serve(lib, dest):
    from local_assets import open_shell_files
    from local_server import server_for
    from workbench import automations
    site = dest/"site"
    for key, data in open_shell_files().items():
        file = site/key
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(data)
    # No scheduled work is part of this test. Keep the original HTTP routes and UI.
    with patch.object(automations, "start_scheduler", return_value=None):
        server, url = server_for(site, lib, port=0)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval":0.05}, daemon=True)
    try:
        with server:
            thread.start()
            try:
                yield url
            finally:
                server.shutdown()
                thread.join(10)
    finally:
        lib.wait_for_exit()
        with socket.socket() as probe:
            probe.settimeout(1)
            if thread.is_alive() or probe.connect_ex(server.server_address)==0:
                raise RuntimeError("Listener remained open")


def wait_for_browser(pid, timeout_ms=15000):
    # A WebView2 environment can retain its browser until the host exits. Wait in
    # its parent, with synchronization access only. Never stop a delayed process.
    import _winapi
    if type(pid) is not int or not 0 < pid <= 0xffffffff:
        raise RuntimeError("Candidate window: missing browser identity")
    try:
        handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
    except OSError as exc:
        if exc.winerror == 87:  # ERROR_INVALID_PARAMETER, PID already gone
            return
        raise
    try:
        if _winapi.WaitForSingleObject(handle, timeout_ms) != _winapi.WAIT_OBJECT_0:
            raise RuntimeError("Candidate window: profile release timeout")
    finally:
        _winapi.CloseHandle(handle)


def window(host, dest, url, values):
    script = Path(__file__).with_name("candidate_workflow.js").read_text(encoding="utf8")
    scenario = dest/"scenario.js"
    scenario.write_text(script.replace("/*INPUT*/null", json.dumps(values)), encoding="utf8")
    exe = ROOT/"payload/SCIAuto/SCIAuto.exe"
    command = [host, exe, dest/"state", scenario, dest/"captures"]
    if values.get("viewport"):
        command.append(json.dumps(values["viewport"]))
    result = subprocess.run(command, input=(url+"\n").encode(), cwd=exe.parent, capture_output=True,
                            creationflags=subprocess.CREATE_NO_WINDOW, timeout=185)
    reply = json.loads(result.stdout)
    start = time.monotonic()
    if reply.get("ok") or reply.get("browserPid"):
        wait_for_browser(reply.get("browserPid"))
    if result.returncode or not reply["ok"]:
        raise RuntimeError("Candidate window: "+str(reply["error"]))
    reply["result"]["releaseMs"] = round((time.monotonic()-start)*1000)
    return reply["result"]


def confirm_calculations(folder, ui):
    for flow, (_, expected) in FLOWS.items():
        if json.loads((folder/(flow+".json")).read_bytes())["value"] != expected:
            raise AssertionError("Computed metric does not match the independent expectation")
    if ui["stage"] != "blocked" and digest(folder/"variant_run.json") != ui["sha"]:
        raise AssertionError("Reference in WebView2 differs from the file on disk")


def check_displayed_digests(pair, shown):
    expected = [[side, row[side]] for row in pair["differences"] for side in ("before", "after")
                if isinstance(row[side], str) and re.fullmatch("[a-f0-9]{64}", row[side])]
    if not expected or sorted(shown) != sorted(expected):
        raise AssertionError("Comparison digests or sides disagree with the original evidence")


def verify(lib, pid, chat, folder, stage, shown=None):
    def call(action, **kwargs):
        return lib.lab_resources(pid, "r18-front", dict(action="workflow-experiment-"+action, chat=chat, **kwargs))

    rows = call("list")["items"]
    if [r["workflowId"] for r in rows] != ["variant_run","base_run"]:
        raise AssertionError("Unexpected record count or order")
    ids = [r["id"] for r in rows]
    pair = call("compare", leftId=ids[0], rightId=ids[1])
    if shown is not None:
        check_displayed_digests(pair, shown)
    if pair["metrics"][0]["delta"] not in ("25","25.0") or pair["duplicate"]:
        raise AssertionError("Comparison does not match the computed inputs")
    if pair["left"]["reusable"] != (stage != "blocked"):
        raise AssertionError("Incorrect reference eligibility")
    if stage == "blocked":
        rejected(call, ids[0])
    else:
        reference = call("reuse", versionId=ids[0])["reference"]
        if ids[0] not in reference or digest(folder/"variant_run.json") not in reference:
            raise AssertionError("Unbound experiment reference")
    return dict(ids=ids, versions=len(rows), draft=check_database(folder), delta=pair["metrics"][0]["delta"],
                status=pair["left"]["status"], outputs={name:digest(folder/(name+".json")) for name in FLOWS})


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rejected(call, identity):
    from sciauto.contracts import DomainError
    for action, fields in [("reuse", {}), ("fork", {"intent":"b"*32})]:
        try:
            call(action, versionId=identity, **fields)
        except DomainError as exc:
            if exc.code == "experiment_unverified":
                continue
            raise
        raise AssertionError("Changed evidence was accepted")


def check_database(folder):
    from contextlib import closing
    control = folder/".sciauto"
    draft, = (control/"workflows").glob("wf_*.json")
    state = json.loads(draft.read_bytes())
    if state["status"] != "ready" or state.get("done") or state.get("approvedGates"):
        raise AssertionError("Draft already dispatched or approved")
    with closing(sqlite3.connect((control/"project.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchall():
            raise AssertionError("Project integrity failed")
        if db.execute("SELECT COUNT(*) FROM dag_operations WHERE wf=?", (draft.stem,)).fetchone()[0]:
            raise AssertionError("Draft inherited operations")
    return draft.stem


def reuse_snapshot(folder):
    """Detect re-execution, inherited dispatch, and even byte-identical rewrites."""
    from contextlib import closing
    draft = check_database(folder)
    control = folder/".sciauto"
    files = [folder/"cases.json", *(folder/(flow+".json") for flow in FLOWS)]
    files.extend(sorted((control/"workflows").glob("*.json")))
    evidence = {path.relative_to(folder).as_posix():[digest(path),path.stat().st_mtime_ns] for path in files}
    with closing(sqlite3.connect((control/"project.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
        operations = db.execute("SELECT * FROM dag_operations ORDER BY op").fetchall()
        attempts = db.execute("SELECT * FROM dag_attempts ORDER BY seq").fetchall()
        versions = db.execute("SELECT * FROM experiment_versions ORDER BY id").fetchall()
        revisions = {key:json.loads(body)["snapshot"]["workflowRevision"]
                     for key,body in db.execute("SELECT id,body FROM experiment_versions")}
        source, = db.execute("SELECT result FROM dag_operations WHERE wf='variant_run' AND node='evaluate' AND state='done'").fetchall()
    elapsed = json.loads(source[0])["runtime"].get("elapsedMs")
    rows = json.dumps([operations,attempts,versions], separators=(",",":")).encode()
    return dict(draft=draft, files=evidence, operations=len(operations), attempts=len(attempts),
                revisions=revisions, historicalMs=elapsed, recordsSha256=hashlib.sha256(rows).hexdigest())


def guarded_script_digest(folder):
    """Rebuild the exact payload without running or preparing a checkpoint."""
    from workbench import program_checkpoint, program_runtime
    node = program("variant_run",2)
    args = node["args"]
    name,code = args["checkpoint_id"],args["code"]
    path = ".sciauto-progress/"+hashlib.sha256(name.encode()).hexdigest()+".bin"
    payload = json.dumps([1,name,"python",code,{"cases.json":digest(folder/"cases.json")}], sort_keys=True)
    instrumented = program_runtime.instrument("python",code,path,hashlib.sha256(payload.encode()).hexdigest(),
                                              program_checkpoint.MAX_STATE)
    guard = program_runtime.guarded_copy
    # C5.3 has a two-argument guard. Never retry after an error from a newer guard.
    scope = dict(inputs=node["inputs"], outputs=node["outputs"], checkpoint_id=name)
    options = scope if "inputs" in inspect.signature(guard).parameters else {}
    wrapped = guard(instrumented,folder,**options)
    return hashlib.sha256(wrapped.encode()).hexdigest()


def exercise(lib, host, dest, folder, values):
    stage = values["stage"]
    before = reuse_snapshot(folder) if values.pop("inspectReuse",False) and stage in ("blocked","restored","variant") else None
    if before:
        values["reviewDraft"] = before["draft"]
    if stage=="variant":
        values["variantCode"] = program("variant_run",2)["args"]["code"]
    with serve(lib, dest) as url:
        ui = window(host, dest, url, values)
    if ui["stage"] != stage or ui["rail"] != 252:
        raise AssertionError("Unexpected desktop stage")
    confirm_calculations(folder, ui)
    proof = {}
    if before:
        after = reuse_snapshot(folder)
        if before != after:
            raise AssertionError("Draft review changed files or execution records")
        proof["reuseProof"] = dict(before=before, after=after)
    return ui, proof


def main(stage, host, options="{}"):
    dest = ROOT/stage
    lib = runtime()
    pid, chat, folder = prepare(lib) if stage=="record" else resume(lib, stage)
    print("Prepared isolated project:", stage, flush=True)
    values = dict(json.loads(options), stage=stage, chat=chat,
                  scripts={key:program(key, value)["args"]["code"] for key, (value, _) in FLOWS.items()})
    ui, proof = exercise(lib, host, dest, folder, values)
    inspect = values.get("inspectDigests") and stage not in ("blocked","variant")
    result = verify(lib, pid, chat, folder, stage, ui["digests"] if inspect else None)
    if stage=="variant":
        result["guardedScriptSha256"] = guarded_script_digest(folder)
    for key in ("local_backend", "local_server", "local_experiments", "workbench.experiment_snapshot"):
        if not Path(sys.modules[key].__file__).resolve().is_relative_to(APP):
            raise RuntimeError("Module outside the candidate wheel")
    captures = {p.name:digest(p) for p in (dest/"captures").glob("*.png")}
    if not captures:
        raise AssertionError("No native evidence")
    output = dict(result, stage=stage, ui=ui, captures=captures, closed=True, **proof)
    (dest/"outcome.json").write_text(json.dumps(output, indent=2), encoding="utf8")
    print("Verified", stage, result["status"], len(captures), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
