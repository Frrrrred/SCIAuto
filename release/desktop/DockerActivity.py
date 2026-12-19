"""Read-only Docker update probe, embedded and sent to python3 -IB -.

Use only stdlib. The caller verifies the container before exec. This snapshot
does not lock out new work. Never return a path, process name, or SQL error.
"""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat
import time


# Cover upgrade_preflight and local_update_idle without importing the installed
# application. Only test existence of nonterminal records, never fetch row data.
_PROJECT = {
    "jobs": "status IS NULL OR status NOT IN ('done','failed','stopped')",
    "dag_operations": "state IS NULL OR state NOT IN ('done','failed')",
    "workflow_versions": "status IS NULL OR status NOT IN ('done','rolledBack','recovered','conflict')",
    "image_jobs": "state IS NULL OR state NOT IN ('ready','failed','cancelled')",
    "research_joins": "status IS NULL OR status NOT IN ('done','cancelled')",
    "finished_research": "1",
    "research_goals": "coalesce(json_extract(state,'$.status'),'') NOT IN ('complete','failed','cancelled','stopped')",
    "notebook_events": "ended IS NULL",
    "turn_pending": "1",
    "ssh_terminal_tabs": "1",
    "replay_tasks": "state IS NULL OR state NOT IN ('complete','failed')",
}
_SCHEDULE = {
    "automation_runs": "status IS NULL OR status NOT IN ('ok','attention','error','interrupted','cancelled')",
    "automations": "enabled IS NOT 0 AND (enabled IS NOT 1 OR schedule_kind IS NOT 'manual')",
}


class Busy(Exception):
    pass


def _processes(proc, pid):
    pids = {item.name for item in proc.iterdir() if item.name.isdecimal()}
    expected = {"1", str(pid)}
    if pid <= 1 or not expected <= pids:
        raise ValueError
    if (proc / "1/comm").read_bytes() != b"sciauto-workben\n":
        raise ValueError
    # A terminal, SSH, kernel, renderer, another probe or unknown worker.
    # No need to read any command lines or process environments.
    if pids != expected:
        raise Busy


def _entry(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError
    return info


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _record(db, output, schedule=False):
    # immutable avoids creating SHM, but skips live WAL pages. Never rely on
    # the main file in the presence of any journal, even an empty sidecar.
    if any(_entry(Path(str(db)+suffix)) for suffix in ("-wal", "-shm", "-journal")):
        raise ValueError
    info = _entry(db)
    if not info and schedule:
        return
    if not info or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    output[db] = (_identity(info), schedule)


def _inspect_folder(folder, output):
    info = _entry(folder)
    if not info:
        raise ValueError
    if folder.name == ".sciauto-control":
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError
        _record(folder / "automations.sqlite3", output, schedule=True)
    elif stat.S_ISDIR(info.st_mode):
        control = folder / ".sciauto"
        private = _entry(control)
        if private:
            if not stat.S_ISDIR(private.st_mode):
                raise ValueError
            _record(control / "project.sqlite3", output)


def _catalog(root, deadline):
    for path in (*reversed(root.parents), root):
        info = _entry(path)
        if not info or not stat.S_ISDIR(info.st_mode):
            raise ValueError
    if _entry(root / ".sciauto-restore-incomplete"):
        raise ValueError
    output = {}
    for folder in root.iterdir():
        if time.monotonic() >= deadline:
            raise TimeoutError
        _inspect_folder(folder, output)
    return _identity(info), output


def _tables(db, checks):
    tables = set()
    for name, kind, page in db.execute("SELECT lower(name),type,rootpage FROM sqlite_master"):
        if name in checks:
            if kind != "table" or not page:
                raise ValueError
            tables.add(name)
    return tables


def _check(db, schedule):
    checks = _SCHEDULE if schedule else _PROJECT
    required = checks.keys() if schedule else {"jobs"}
    tables = _tables(db, checks)
    if not required <= tables:
        raise ValueError
    for table in tables:
        if db.execute(f"SELECT 1 FROM {table} WHERE {checks[table]} LIMIT 1").fetchone():
            raise Busy


def _quiet(root):
    deadline = time.monotonic() + 8
    before = _catalog(root, deadline)
    for path, (_, schedule) in before[1].items():
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True, timeout=0)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
            _check(db, schedule)
    if before != _catalog(root, deadline) or time.monotonic() >= deadline:
        raise ValueError


def main(root, proc, pid):
    try:
        _processes(proc, pid)
        _quiet(root)
        _processes(proc, pid)
    except Busy:
        print("busy")
        return 1
    except Exception:
        print("unknown")
        return 2
    print("idle")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path("/data/projects"), Path("/proc"), os.getpid()))
