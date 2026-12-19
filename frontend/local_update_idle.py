"""Nonblocking update gate for an authenticated, local desktop service.

Admission is locked by the caller. Keep the scheduler and relevant activity
registries locked until shutdown has been signalled. Never run project recovery.
"""
from contextlib import ExitStack, contextmanager, suppress
import os
from pathlib import Path
import socket
import sqlite3
import struct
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
    _terminals(lib, hold)


def _terminals(lib, hold):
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
    _agents(lib, hold)


def _agents(lib, hold):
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
def idle(server, deadline, *, scheduler_guard=None):
    with ExitStack() as stack:
        def hold(lock, reason="tasks", owner=stack):
            _reject(not lock.acquire(False), reason)
            owner.callback(lock.release)

        scheduler = server._automation_scheduler
        hold(scheduler.update_lock, owner=scheduler_guard if scheduler_guard is not None else stack)
        _reject(not scheduler.is_alive() or scheduler._closing_set(), "unknown")
        lib = server.library
        _devices(lib, hold)
        _kernels(lib.notebooks, hold)
        _tasks(lib, hold)
        _optional_tasks(hold)
        _projects(lib, stack, deadline)
        yield


def _docker_exec(pid):
    # docker exec comes from outside this PID namespace. Even a same-user
    # terminal launched by the workbench has a visible parent here.
    status = Path(f"/proc/{pid}/status").read_bytes()
    return [line.split() for line in status.splitlines() if line.startswith(b"PPid:")] == [[b"PPid:", b"0"]]


def _authorized(peer):
    creds = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    pid, uid, _ = struct.unpack("iII", creds)
    return pid > 1 and uid == os.geteuid() and _docker_exec(pid)


def docker_listener():
    """No new thread, network port or filesystem entry. Fail closed for updates."""
    try:
        with ExitStack() as cleanup:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            cleanup.callback(sock.close)
            sock.setblocking(False)
            sock.bind(b"\0sciauto.update.v1")
            sock.listen(2)
            cleanup.pop_all()
            return DockerGate(sock)
    except (AttributeError, OSError):
        return None


class DockerGate:
    """Serialised under DesktopServer.active_lock. Only poll in service_actions."""
    def __init__(self, listener):
        self.listener = listener
        self.peer = None
        self.lease = None

    def _release(self):
        if self.lease is not None:
            self.lease.close()
            self.lease = None

    def _disconnect(self):
        if self.peer is not None:
            with suppress(OSError):
                self.peer.close()
            self.peer = None

    def close(self):
        self._release()
        self._disconnect()
        with suppress(OSError):
            self.listener.close()

    def _reserve(self, server):
        if self.lease is not None or server._closed or server._shutting_down or server.closing.is_set():
            return False
        deadline = time.monotonic() + 4
        try:
            with ExitStack() as scheduler:
                _reject(not server._only_update_connection(expected=0))
                with idle(server, deadline, scheduler_guard=scheduler):
                    _reject(time.monotonic() >= deadline or not server._only_update_connection(expected=0))
                self.until = time.monotonic() + 45
                self.lease = scheduler.pop_all()
                return True
        except Exception:
            return False

    def _command(self):
        if self.peer is None:
            self.peer, _ = self.listener.accept()
            self.peer.setblocking(False)
            self.expires = time.monotonic() + 2
        if time.monotonic() >= self.expires or not _authorized(self.peer):
            return False
        # A packet preserves the boundary. One extra byte rejects longer frames.
        return self.peer.recv(8) == b"hold-v1"

    def poll(self, server):
        if self.lease is not None and time.monotonic() >= self.until:
            self._release()
        try:
            valid = self._command()
        except BlockingIOError:
            return
        except Exception:
            valid = False
        try:
            if valid:
                reserved = self._reserve(server)
                try:
                    self.peer.sendall(b"held-v1" if reserved else b"busy")
                except OSError:
                    if reserved:
                        self._release()
        finally:
            self._disconnect()
