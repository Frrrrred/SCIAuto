"""Nonblocking update gate for an authenticated, local desktop service.

Admission is locked by the caller. Keep the scheduler and relevant activity
registries locked until shutdown has been signalled. Never run project recovery.
"""
from contextlib import ExitStack, contextmanager
import sqlite3
import sys
import time

from local_health_project import _identity
from local_notebook import REGISTRY
from local_project_migration import check_quiet
from local_storage_check import _belongs_to_user
from workbench import automation_runs, parallel_subagents
from workbench.identity import current_sid
from workbench.project import Busy
from workbench.turns import exists


class Active(Exception):
    def __init__(self, reason):
        self.reason = reason


def _reject(active, reason="tasks"):
    if active:
        raise Active(reason)


def _devices(lib, hold):
    views, devices = lib.gui_views, lib.document_devices
    hold(views.lock, "devices")
    hold(devices.lock, "devices")
    _reject(views.stopped or views.items or devices.closed or devices.server or devices.thread
            or any(grant.expires > time.time() for grant in devices.grants.values()), "devices")
    remote = lib.remote_terminals
    hold(remote.lock, "terminal")
    _reject(remote.closed or remote.closing, "terminal")
    for space in (lib.terminals, *remote.spaces.values()):
        hold(space.lock, "terminal")
        _reject(space.shutdown or space.sessions or space.connections, "terminal")


def _kernels(pool, hold):
    hold(pool.lock, "kernel")
    hold(REGISTRY.lock, "kernel")
    _reject(pool.closing.is_set() or REGISTRY.live, "kernel")
    for slot in pool.slots.values():
        hold(slot.lock, "kernel")
        process = slot.kernel.process
        _reject(slot.intent or slot.kernel.executing.is_set()
                or (process is not None and process.poll() is None), "kernel")
    module = sys.modules.get("workbench.science_precision")
    if module is not None:
        hold(module._KERNEL_LOCK, "kernel")
        _reject(module._KERNELS, "kernel")


def _tasks(lib, hold):
    live, copies = lib.live, lib.copies
    hold(live.lock)
    hold(lib.cancel_lock)
    hold(lib.uncertain_lock)
    hold(copies.lock)
    _reject(live.scopes or live.tool_steps or live.pending or lib.cancel_signals or lib.uncertain)
    _reject(copies.active or any(end > time.monotonic() for end in copies.pending.values()))
    for group in lib.mental_operations.values():
        for job in group.values():
            _reject(job.busy or job.status in ("pending", "running", "uncertain"))
    hold(automation_runs._LOCK)
    hold(parallel_subagents._SWIMLANE_LOCK)
    _reject(automation_runs._ACTIVE)
    for lanes in parallel_subagents._SWIMLANES.values():
        _reject(any(lane["status"] not in ("stopped", "completed", "failed") for lane in lanes.values()))


def _optional_tasks(hold):
    bridge = sys.modules.get("local_mcp_agent_bridge")
    if bridge is not None:
        hold(bridge._LOCK, "devices")
        _reject(bridge._STDIO_POOL or any(item["inflight"] for item in bridge._GENERATIONS.values()), "devices")
    builds = sys.modules.get("local_research")
    if builds is not None:
        hold(builds.COMPILE_LOCK)
        _reject(builds.ACTIVE_BUILDS)
    scans = sys.modules.get("local_semantic_tasks")
    if scans is not None:
        hold(scans._LOCK)
        _reject(scans._ACTIVE or any(task["expires"] > time.monotonic() for task in scans._PAUSED.values()))


def _check_tables(db):
    try:
        check_quiet(db)
    except Busy as exc:
        raise Active("tasks") from exc
    _reject(db.execute("SELECT 1 FROM jobs WHERE status IS NULL OR status NOT IN ('done','failed','stopped') LIMIT 1").fetchone())
    if exists(db, "turn_pending"):
        _reject(db.execute("SELECT 1 FROM turn_pending LIMIT 1").fetchone())
    if exists(db, "ssh_terminal_tabs"):
        _reject(db.execute("SELECT 1 FROM ssh_terminal_tabs LIMIT 1").fetchone(), "terminal")
    if exists(db, "dag_operations"):
        _reject(db.execute("SELECT 1 FROM dag_operations WHERE state IS NULL OR state NOT IN ('done','failed') LIMIT 1").fetchone())


def _projects(lib, stack, deadline):
    sid = current_sid()
    roots = lib.directories()
    for root in roots:
        _reject(time.monotonic() >= deadline, "unknown")
        path = root / ".sciauto/project.sqlite3"
        identity = _identity(root, path, sid)
        with path.open("rb") as stream:
            # Opening a WAL database, even read-only, can create sidecars.
            _reject(stream.read(20)[18:] != bytes((1, 1)), "unknown")
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)
        stack.callback(db.close)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        db.set_progress_handler(lambda: time.monotonic() >= deadline, 1000)
        _reject(not _belongs_to_user(db, sid, identity[0]), "unknown")
        _check_tables(db)
        _reject(identity != _identity(root, path, sid), "unknown")
    _reject(roots != lib.directories(), "unknown")


@contextmanager
def idle(server, deadline):
    with ExitStack() as stack:
        def hold(lock, reason="tasks"):
            _reject(not lock.acquire(False), reason)
            stack.callback(lock.release)

        scheduler = server._automation_scheduler
        hold(scheduler.update_lock)
        _reject(not scheduler.is_alive() or scheduler._closing_set(), "unknown")
        lib = server.library
        _devices(lib, hold)
        _kernels(lib.notebooks, hold)
        _tasks(lib, hold)
        _optional_tasks(hold)
        _projects(lib, stack, deadline)
        yield
