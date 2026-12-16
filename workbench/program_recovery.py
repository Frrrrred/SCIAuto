"""Single-use recovery of a reviewed, interrupted pure batch, never the next DAG node."""
from contextlib import contextmanager, suppress
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from threading import Event, Thread
from uuid import uuid4

from sciauto.fs_atomic import atomic_write_bytes, atomic_write_json
from . import container_rpc, dag_receipts, execution_policy, hooks, identity, program_checkpoint as checkpoints
from .event_log import host_vault_path
from .provenance import workspace_vault_dir
from . import runtime_paths


class WorkerRunning(Exception):
    """The previous interpreter is still running without its coordinator."""


def _seal(program, sandbox, marker=None):
    """Bind even the protected databases and raw files, which ordinary retry checks skip."""
    entries = []
    pending = [program.root]
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(program.root).as_posix()
            if name in (program.relative, marker):
                continue
            info = path.lstat()
            if hooks.is_reparse_or_link(path):
                raise ValueError("无法核实链接目标")
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
                digest = None
            elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                digest = checkpoints.sha256_file(path)
            else:
                raise ValueError("无法核实特殊文件")
            # The shared sandbox adjusts group permissions on its working copy.
            mode = info.st_mode if not sandbox or name.split("/")[0] == ".sciauto" else info.st_mode & 0o110
            entries.append((name, info.st_dev, info.st_ino, mode, digest))
    return dag_receipts.digest(sorted(entries))


def _guard(root):
    marker, = workspace_vault_dir(root).glob("guard_inflight_*.json")
    if hooks.is_reparse_or_link(marker):
        raise ValueError("保护记录异常")
    raw = marker.read_bytes()
    data = json.loads(raw)
    backup = Path(data["backupDir"])
    if (backup.parent != hooks.get_host_vault_root() / "_guard_backups"
            or hooks.is_reparse_or_link(backup) or data.get("state") == "settled"):
        raise ValueError("保护备份异常")
    info = backup.lstat()
    return marker, data, [hashlib.sha256(raw).hexdigest(), info.st_dev, info.st_ino]


def _settle_original_guard(program, receipt):
    from .hooks_pkg.raw_guard_enforcer import _settle_guard

    with hooks.get_workspace_guard_lock(program.root):
        marker, data, key = _guard(program.root)
        worker = receipt["worker"]
        ignored = _worker_marker(worker["marker"]) if "marker" in worker else None
        if (key != receipt["guard"] or [data["pid"], data["pidCreateTime"]] != receipt["coordinator"]
                or _seal(program, receipt["environment"] == "sandbox", ignored) != receipt["seal"]):
            raise ValueError("保护区内容或计算事务已变化")
        # The previous scope left exactly the approved slot and no other changes.
        # Use the normal settled-marker protocol. Never remove a pre-existing emergency lock.
        _settle_guard(marker, data["backupDir"])


_container_stopping = Event()


def revoke_container_resumes():
    """Persist an intentional shutdown before the science container is stopped."""
    _container_stopping.set()
    atomic_write_bytes(hooks.get_host_vault_root() / "program-stop", os.urandom(32))


def _read_stop_generation(marker):
    try:
        info = marker.lstat()
        if not stat.S_ISREG(info.st_mode) or identity.is_reparse_or_link(marker):
            raise PermissionError("停止记录不是普通文件，无法核验授权。")
        with marker.open("rb") as source:
            raw = source.read(33)
    except FileNotFoundError:
        return ""
    if len(raw) != 32:
        raise PermissionError("停止记录异常，请重新停止工作台后再核对授权。")
    return hashlib.sha256(raw).hexdigest()


def stop_generation():
    """A host-owned revision shared by desktop confirmations, retries and crash recovery."""
    if _container_stopping.is_set():
        raise PermissionError("工作台正在停止，暂停自动续算。")
    if os.environ.get("SCIAUTO_CONTAINER_MODE") == "1":
        return _read_stop_generation(host_vault_path() / "program-stop")
    if url := os.environ.get("SCIAUTO_BROWSER_URL_FILE"):
        return _read_stop_generation(Path(url).with_name("program-stop"))
    return ""


@contextmanager
def active_grant(ctx, retry_limit):
    """A stop revokes the entire grant, including gaps between process attempts."""
    generation = getattr(ctx, "program_stop_generation", None)
    if generation is None and not (retry_limit or getattr(ctx,"program_recovery",None) or getattr(ctx,"program_expected",None)):
        yield
        return
    if generation is None:
        generation = stop_generation()
    previous = ctx.guard
    launcher = getattr(ctx, "program_launcher_stamp", None)

    def check():
        previous()
        if generation != stop_generation():
            raise PermissionError("工作台已收到停止请求，已取消此次续算。")

    ctx.guard = check
    try:
        check()
        yield
    finally:
        ctx.guard = previous
        ctx.program_launcher_stamp = launcher


def _scope(ctx, control, environment):
    lease = ctx.lease
    scope = [
        lease.project, lease.sid, lease.generation, lease.role, ctx.chat_id,
        execution_policy.generation(control).hex(), stop_generation(),
        sys.executable, sys.version, os.environ.get("SCIAUTO_SCIENCE_RPC_URL", ""),
    ]
    launcher = None
    if environment == "local":
        launcher = runtime_paths.python_launcher_stamp()
        scope.append(launcher)
    return dag_receipts.digest(scope), launcher


def _worker_marker(token):
    if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("计算进程标识不符")
    return ".sciauto-progress/.worker-" + token


def _sidecar_active(program, worker):
    # The isolated supervisor and its interpreter both hold this descriptor.
    import fcntl
    path, _ = checkpoints._file(program.root, _worker_marker(worker["marker"]))
    with path.open("rb") as source:
        st = os.fstat(source.fileno())
        if [st.st_dev, st.st_ino] != worker["file"]:
            raise ValueError("原计算进程记录已更改")
        try:
            fcntl.flock(source, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def _active(program, worker, *, wait_ms=0):
    if "marker" in worker:
        return _sidecar_active(program, worker)
    return not identity.definitely_exited(worker["pid"], worker["birth"], wait_ms=wait_ms)


def _matches(program, receipt):
    path, _ = checkpoints._file(program.root, program.relative)
    return (receipt["identity"] == program.identity and receipt["inputs"] == program.inputs
            and receipt["slot"] == list(checkpoints._stamp(path)))


def _slot(program, before):
    saved = program.snapshot(bind_state=True)
    if (not saved or saved["mode"] != "batches" or saved["sequence"] <= before
            or saved["completed"] >= saved["total"]):
        return None
    return saved["_state_hash"].hex()


def _check(ctx, program, receipt):
    control = execution_policy.control_directory(program.root)
    marker = _worker_marker(receipt["worker"]["marker"]) if "marker" in receipt["worker"] else None
    signature = checkpoints._workspace_signature(ctx, program, marker=marker)
    if receipt["environment"] == "sandbox" and not container_rpc.can_use_project_sandbox(program.root, is_typeset=False):
        raise ValueError("之前使用的科研沙箱不可用。")
    scope, launcher = _scope(ctx, control, receipt["environment"])
    if (not signature or receipt["signature"] != signature.hex() or scope != receipt["scope"]
            or not _matches(program, receipt) or _slot(program, receipt["before"]) != receipt["digest"]):
        raise ValueError("程序、输入、断点或工作区已变化，请重新核对。")
    return launcher


class _Watcher:
    def __init__(self, ctx, program, signature, before):
        self.program = program
        self.control = execution_policy.control_directory(program.root)
        claim = ctx.program_claim
        self.ticket = self.control / ("resume-" + claim["op"] + ".json")
        scope, launcher = _scope(ctx, self.control, ctx.program_recovery)
        if launcher != ctx.program_launcher_stamp:
            raise ValueError("科研 Python 已变化，无法创建续算凭据。")
        self.record = dict(scope=scope, owner=claim["owner"], fence=claim["fence"],
                           guard=_guard(program.root)[2], coordinator=list(identity.current_process()),
                           seal=_seal(program, ctx.program_recovery == "sandbox"),
                           environment=ctx.program_recovery, identity=program.identity, inputs=program.inputs,
                           signature=signature.hex(), before=before)
        if execution := getattr(ctx, "program_execution", None):
            self.record["execution"] = execution
        self.stop = Event()
        self.worker = None
        self.last_stamp = None
        self.marker = None
        self.observer = Thread(target=self.observe, name="sciauto-batch-proof")

    def started(self, pid):
        birth = identity.process_create_token(pid)
        if birth and birth > 1 and self.record["environment"] == "local":
            self.worker = dict(pid=pid, birth=birth)

    def rpc_options(self):
        if self.record["environment"] != "sandbox" or os.name != "posix":
            return {}
        token = uuid4().hex
        self.marker = self.program.root / _worker_marker(token)
        with self.marker.open("xb") as stream:
            st = os.fstat(stream.fileno())
        self.worker = dict(marker=token, file=[st.st_dev, st.st_ino])
        return {"document": {"checkpointLease": token}}

    def observe(self):
        while not self.stop.wait(.25):
            if not self.worker:
                continue
            with suppress(OSError, KeyError, TypeError, ValueError):
                self.sample()

    def sample(self):
        path = self.program.root / self.program.relative
        stamp = checkpoints._stamp(path)
        if stamp == self.last_stamp or not _active(self.program, self.worker):
            return
        digest = _slot(self.program, self.record["before"])
        if not digest or stamp != checkpoints._stamp(path):
            return
        # A new slot is eligible only if it was verified while the original worker lived.
        if _active(self.program, self.worker):
            atomic_write_json(self.ticket, dict(self.record, worker=self.worker, slot=stamp, digest=digest))
            self.last_stamp = stamp

    def close(self):
        self.stop.set()
        self.observer.join()
        self.ticket.unlink(missing_ok=True)
        if self.marker:
            self.marker.unlink(missing_ok=True)


@contextmanager
def monitor(ctx, program, signature, before):
    expected = getattr(ctx, "program_expected", None)
    if expected:
        # Revalidate under the exclusive checkpoint lock before executing any code.
        # Carry the exact verified launcher to the runner, just as on the original dispatch.
        ctx.program_launcher_stamp = _check(ctx, program, expected)
        if "marker" in expected["worker"]:
            (program.root / _worker_marker(expected["worker"]["marker"])).unlink(missing_ok=True)
    if not signature or not getattr(ctx, "program_recovery", None):
        yield
        return
    try:
        watch = ctx.program_watch = _Watcher(ctx, program, signature, before)
    except (ValueError, OSError, TypeError, KeyError):
        yield
        return
    watch.observer.start()
    try:
        yield
    finally:
        ctx.program_watch = None
        watch.close()


def _previous(db, op, receipt):
    row = db.execute("SELECT * FROM dag_operations WHERE op=?", (op,)).fetchone()
    return (row and row["state"] == "dispatched" and row["owner"] == receipt["owner"]
            and [row["pid"], row["birth"]] == receipt["coordinator"]
            and row["fence"] == receipt["fence"] and identity.definitely_exited(row["pid"], row["birth"]))


def redeem(root, db, ctx, state, step, version):
    """A project copy may contain scripts, never permission to replay them."""
    node = step["id"]
    op = dag_receipts.digest([state["id"], node, state["nodeEpochs"].get(node, 0), version])
    path = execution_policy.control_directory(root) / ("resume-" + op + ".json")
    if not path.is_file():
        return None
    try:
        receipt = json.loads(path.read_bytes())
        if not _previous(db, op, receipt):
            return None
        language = "python" if step["tool"] == "sciauto_run_python" else "r"
        program = checkpoints._program(root, language, step["args"], polling=True)
        # Only after the original coordinator is confirmed dead. Windows can
        # signal its exit slightly before releasing the final Job process.
        if _active(program, receipt["worker"], wait_ms=150):
            raise WorkerRunning
        _check(ctx, program, receipt)
        _settle_original_guard(program, receipt)
        # Consume before dispatch, even if the replacement coordinator itself fails.
        path.unlink()
        return receipt
    except (OSError, ValueError, TypeError, KeyError, ImportError):
        return None
