"""Read-only upgrade checks for a local SCIAuto Python desktop.

Called only by the matching local_setup.py. Do not start an interpreter from the
profile, import any installed application modules, or open a mutable project.
"""
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import zipfile


_ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error,
           zipfile.BadZipFile, OverflowError, RecursionError)
_PROJECT_QUERIES = {
    "jobs": "status IN ('queued','armed','sent','unknown','running','stopping')",
    "dag_operations": "state IN ('accepted','dispatched','unknown')",
    "workflow_versions": "status='pending'",
    # Keep these aligned with frontend/local_project_migration.check_quiet.
    # Loading that module would import application code outside this verifier.
    "image_jobs": "state IN ('pending','unknown')",
    "research_joins": "status='pending'",
    "finished_research": "1",
    "research_goals": "json_extract(state, '$.status') IN ('ready','running','resume','unknown')",
    "notebook_events": "ended IS NULL",
}
_SCHEDULE_QUERIES = {
    "automation_runs":"status IN ('running','stopping')",
    "automations":"enabled=1 AND schedule_kind!='manual'",
}
_ARTIFACTS = {
    "scienceBundleSHA256":"science_bundle.py",
    "localSetupSHA256":"local_setup.py",
    "upgradePreflightSHA256":"upgrade_preflight.py",
    "trialServerSHA256":"trial_server.py",
    "environmentBundleSHA256":"environment_bundle.py",
    "installationCheckSHA256":"installation_check.py",
    "installRuntimeSHA256":"install_runtime.py",
}


def _directory(path):
    # Reject UNC paths before any file operation. Avoid redirected ancestors.
    if not path.is_absolute() or ".." in path.parts or path.drive.startswith("\\\\"):
        raise ValueError
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or getattr(info,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError
    return path


def _json(setup, path):
    if setup._single_file(path).st_size > 2**20:
        raise ValueError
    def unique(pairs):
        value=dict(pairs)
        if len(value)!=len(pairs):
            raise ValueError
        return value
    return json.loads(path.read_bytes(),object_pairs_hook=unique)


def _identity(data):
    patterns={"applicationCommit":"[0-9a-f]{40}", "version":r"[0-9]+\.[0-9]+\.[0-9]+",
              "wheelSHA256":"[0-9a-f]{64}"}
    result={}
    for key,pattern in patterns.items():
        if not re.fullmatch(pattern, data[key]) or not data[key].strip("0"):
            raise ValueError
        result[key]=data[key]
    return result


def _verified_file(setup,path,digest):
    before=setup._single_file(path)
    if setup.sha256_file(path)!=digest:
        raise ValueError
    setup._file_unchanged(path,before)
    return before.st_size


def _runtime(setup, root):
    manifest = _directory(root) / "components.json"
    raw = _json(setup, manifest)
    identity = _identity(raw)
    if raw["wheel"] != f'sciauto-{identity["version"]}-py3-none-any.whl':
        raise ValueError
    wheel = root / raw["wheel"]
    size = _verified_file(setup, wheel, identity["wheelSHA256"])
    if raw.get("wheelBytes", size) != size:
        raise ValueError
    size += setup._single_file(manifest).st_size
    for key, name in _ARTIFACTS.items():
        if key in raw:
            size += _verified_file(setup, root / name, raw[key])
    files = setup._wheel_files(wheel, desktop_tools=raw.get("desktopTools"))
    record = setup._record_path(files)
    if not record or record.parts[0] != f'sciauto-{identity["version"]}.dist-info':
        raise ValueError
    return identity, size, sum(map(len, files.values())), setup._wheel_hashes(files)


def _instances(setup,state):
    active=0
    for name in ("local-server.json","host-pair-daemon.json"):
        path=state/name
        if setup._local_entry(path):
            setup._single_file(path)
            if setup._live_record(path):
                active+=1
    return {"active":active}


def _safe_database(setup,path):
    # immutable=1 avoids writing -shm, but ignores WAL pages. Never accept a
    # snapshot with a pending journal or WAL even if its main file looks idle.
    before=setup._single_file(path)
    for suffix in ("-wal","-journal","-shm"):
        if setup._local_entry(Path(str(path)+suffix)):
            raise ValueError
    return before


def _count(setup,path,queries):
    before=_safe_database(setup,path)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1",uri=True,timeout=0)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        tables={name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not queries.keys() & tables:
            raise ValueError
        total=sum(db.execute(f"SELECT count(*) FROM {table} WHERE {condition}").fetchone()[0]
                  for table,condition in queries.items() if table in tables)
    setup._file_unchanged(path,before)
    _safe_database(setup,path)
    return total


def _activity(setup,projects):
    _directory(projects)
    if setup._local_entry(projects/".sciauto-restore-incomplete"):
        raise ValueError
    count=tasks=automation=0
    for project in projects.iterdir():
        info = setup._local_entry(project)
        if not info:
            raise ValueError
        if not stat.S_ISDIR(info.st_mode):
            continue
        if project.name==".sciauto-control":
            path=project/"automations.sqlite3"
            if setup._local_entry(path):
                automation=_count(setup,path,_SCHEDULE_QUERIES)
            continue
        if setup._local_entry(project/".sciauto"):
            tasks+=_count(setup,project/".sciauto/project.sqlite3",_PROJECT_QUERIES)
            count+=1
    return {"projects":count,"projectTasks":tasks,"scheduledOrRunning":automation,"active":tasks+automation}


def _environment(setup,profile,expected,checks):
    checks["environmentIssue"] = "layout"
    folder=_directory(Path(profile["venvDir"]))
    python=Path(profile["venvPython"])
    if python!=folder/"Scripts/python.exe":
        raise ValueError
    setup._single_file(folder/"pyvenv.cfg")
    checks["environmentIssue"] = "launcher"
    setup._check_entry_points(python,_directory(python.parent))
    setup._single_file(python)
    checks["environmentIssue"] = "components"
    purelib=_directory(folder/"Lib/site-packages")
    existing, _ = setup._package_plan(purelib, {}, expected=expected)
    checks["environmentIssue"] = "receipt"
    record = setup._record_path(existing)
    if not record:
        raise ValueError
    digest = setup.sha256_file(purelib / record)
    setup._file_unchanged(purelib / record, existing[record])
    if profile.get("installedRecordSHA256", digest) != digest:
        raise ValueError
    del checks["environmentIssue"]
    return {"files": len(existing), "bytes": sum(item.st_size for item in existing.values()),
            "verifiedAgainstProfile": "installedRecordSHA256" in profile,
            "verifiedAgainstWheel": expected is not None}


def _disk(runtime,profile,current_root,sizes,installed):
    # Check peak transient space for the candidate copy plus a rollback copy
    # and extracted source. Combine demands on one volume before testing free space.
    compressed,expanded=sizes
    destinations={}
    for path,need in ((current_root or runtime,compressed*2),
                      (Path(profile["venvDir"]),expanded+installed["bytes"])):
        key=_directory(path).stat().st_dev
        free,prior=destinations.get(key,(shutil.disk_usage(path).free,0))
        destinations[key]=(free,prior+need)
    rows=[dict(freeBytes=free,requiredBytes=need) for free,need in destinations.values()]
    return {"volumes":rows,"requiredBytes":sum(item["requiredBytes"] for item in rows),
            "scope":"python-runtime", "includesProjectBackup": False,
            "sufficient":all(item["freeBytes"]>=item["requiredBytes"] for item in rows)}


def _attempt(report,code,operation,*args):
    try:
        return operation(*args)
    except _ERRORS:
        report["blockers"].append(code)
        return None


def _profile(setup,state,expected):
    data=_json(setup,_directory(state)/"setup-profile.json")
    if data["mode"]!="local-python":
        raise ValueError
    _identity(data)
    projects=Path(data["projectsDir"])
    if expected is not None and expected.absolute()!=projects:
        raise ValueError
    return data


def _status(report,setup,state,profile):
    checks=report["checks"]
    instances=_attempt(report,"instance_unknown",_instances,setup,state)
    checks["instance"]=instances
    if instances and instances["active"]:
        report["blockers"].append("running_instance")
    activity=_attempt(report,"activity_unknown",_activity,setup,Path(profile["projectsDir"]))
    checks["activity"]=activity
    if activity and activity["active"]:
        report["blockers"].append("active_tasks")


def _current_hashes(report, setup, current_root, candidate):
    if current_root:
        current = _attempt(report, "current_integrity", _runtime, setup, current_root)
        if current and current[0] != report["current"]:
            report["blockers"].append("current_mismatch")
        return current[3] if current else None
    if candidate and candidate[0]["wheelSHA256"] == report["current"]["wheelSHA256"]:
        return candidate[3]
    return None


def _inspect_profile(report, setup, args, profile, candidate):
    report["current"] = _identity(profile)
    _status(report, setup, args.state.absolute(), profile)
    current_root = args.current_runtime.absolute() if args.current_runtime else None
    expected = _current_hashes(report, setup, current_root, candidate)
    environment = _attempt(report, "environment_conflict", _environment, setup, profile, expected, report["checks"])
    report["checks"]["environment"] = environment
    if candidate:
        # A requested fresh environment uses the state volume even if the old one is healthy.
        reuse = environment if not vars(args).get("reinstall") else None
        destination = profile if reuse else {"venvDir": str(args.state.absolute())}
        disk=_attempt(report,"disk_unknown",_disk,args.runtime.absolute(),destination,current_root,
                      candidate[1:3],reuse or {"bytes": 64 * 1024**2})
        report["checks"]["disk" if reuse else "recoveryDisk"]=disk
        if disk and not disk["sufficient"]:
            report["blockers"].append("disk_space")


def verify_replacement(setup, profile, candidate):
    """Require the installed bytes and receipt to agree with the checked release."""
    if not profile.get("installedRecordSHA256") or _identity(profile) != candidate[0]:
        raise ValueError
    _environment(setup, profile, candidate[3], {})
    python = Path(profile["venvPython"])
    for path, expected in setup._entry_points(python, python.parent):
        before = setup._single_file(path)
        if path.read_bytes() != expected:
            raise ValueError
        setup._file_unchanged(path, before)


def inspect_upgrade(setup,args):
    report={"schemaVersion":1,"checks":{},"blockers":[],"current":None,"candidate":None}
    candidate=_attempt(report,"candidate_integrity",_runtime,setup,args.runtime.absolute())
    if candidate:
        report["candidate"]=candidate[0]
    profile=_attempt(report,"current_profile",_profile,setup,args.state.absolute(),args.projects_dir)
    if profile:
        _inspect_profile(report,setup,args,profile,candidate)
    replacement = vars(args).get("replacement")
    if replacement is not None and candidate:
        _attempt(report, "replacement_integrity", verify_replacement, setup, replacement, candidate)
    report["ok"]=not report["blockers"]
    report["blocked"]=not report["ok"]
    return report
