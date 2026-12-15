"""Opt-in program checkpoints shared by the Python and R analysis tools.

The application checks identities and byte integrity only. Deserialization
belongs to the selected interpreter in the original execution boundary.
"""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from sciauto.fs_atomic import cross_process_lock
from workbench import execution_policy, hooks
from workbench.identity import sha256_file
from workbench.program_records import _sci_unpack


MAX_STATE = 32 * 1024 * 1024


def _name(args):
    name = args.get("checkpoint_id")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", name):
        raise ValueError("请指定 1 至 64 位断点名称，以字母或数字开头，仅允许字母、数字、点、下划线和短横线。")
    return name


def _file(root, rel):
    from workbench import agent_tools

    path, canon = agent_tools.resolve_workspace_path(root, rel)
    locks = hooks._list_blind_locks_readonly(root, strict=True)
    if agent_tools._is_blind_locked_nfc_nfd(canon, locks):
        raise PermissionError("未揭盲文件不能用于程序断点。")
    if os.path.lexists(path) and (not path.is_file() or path.stat().st_nlink != 1):
        raise PermissionError("断点及其输入须为独立的普通文件。")
    return path, canon


def _stamp(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns


@lru_cache(maxsize=512)
def _poll_digest(path, stamp):
    digest = sha256_file(path)
    if stamp != _stamp(path):
        raise ValueError("正在更新输入。")
    return digest


def _inputs(root, items, *, polling=False):
    if not isinstance(items, list) or len(items) > 128:
        raise ValueError("checkpoint_inputs 应为工程内输入文件路径列表，最多 128 项。")
    result = {}
    for rel in items:
        path, canon = _file(root, rel)
        if not path.is_file():
            raise FileNotFoundError(f"断点输入缺失：{canon}")
        result[canon] = _poll_digest(path, _stamp(path)) if polling else sha256_file(path)
    return result


@dataclass(frozen=True)
class Program:
    name: str
    root: Path
    relative: str
    identity: str
    language: str
    inputs: dict
    code: str

    @property
    def legacy(self):
        return f".sciauto-progress-{Path(self.relative).name}"

    def verify(self, data):
        return _sci_unpack(data, self.identity, MAX_STATE, self.language)[1]["sequence"]

    def snapshot(self, *, polling=False, bind_state=False):
        path, _ = _file(self.root, self.relative)
        if polling and not path.exists():
            path, _ = _file(self.root, self.legacy)
        if not path.exists():
            return None
        if polling:
            return _poll_slot(path, _stamp(path), self.identity, self.language)
        return _read_slot(path, self.identity, self.language, bind_state=bind_state)

    def sequence(self):
        return (self.snapshot() or {}).get("sequence", 0)

    def import_legacy(self):
        """Called under the checkpoint lock. Keep the original as a backup."""
        from workbench import agent_tools

        target = self.root / self.relative
        legacy = self.legacy
        if os.path.lexists(target) or not os.path.lexists(self.root / legacy):
            return
        source, _ = _file(self.root, legacy)
        data, _ = agent_tools._read_regular_file_nofollow(source, MAX_STATE + 256)
        self.verify(data)
        # Publish only if the destination is still free, including on POSIX.
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            try:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                tmp.close()
                os.link(tmp.name, target)
            finally:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)

    def check_inputs(self, root):
        if self.inputs != _inputs(root, list(self.inputs)):
            raise ValueError("运行期间输入已改变，请核对数据后使用新的断点名称。")


def _program(root, language, args, *, polling):
    from workbench.program_runtime import instrument

    name = _name(args)
    if language not in ("python", "r") or not isinstance(args.get("code"), str):
        raise ValueError("缺少断点脚本或语言。")
    key = hashlib.sha256(name.encode()).hexdigest()
    root = Path(root)
    # The shared sandbox root is sticky and the workbench owns files after
    # each run. Only a working subdirectory permits atomic replacement by
    # the next unprivileged interpreter without changing root permissions.
    path, relative = _file(root, f".sciauto-progress/{key}.bin")
    inputs = _inputs(root, args.get("checkpoint_inputs", []), polling=polling)
    if relative in inputs:
        raise ValueError("断点文件不能作为自身的输入。")
    spec = json.dumps([1, name, language, args["code"], inputs], sort_keys=True)
    identity = hashlib.sha256(spec.encode()).hexdigest()
    code = ""
    if not polling:
        path.parent.mkdir(exist_ok=True)
        code = instrument(language, args["code"], relative, identity, MAX_STATE)
    return Program(name, root, relative, identity, language, inputs, code)


def prepare(root, language, args):
    return _program(root, language, args, polling=False)


def _read_slot(path, identity, language, *, bind_state=False):
    from workbench import agent_tools
    data, _ = agent_tools._read_regular_file_nofollow(path, MAX_STATE + 256)
    summary = _sci_unpack(data, identity, MAX_STATE, language)[1]
    if bind_state:
        # Compare the exact verified bytes, including state and random generators.
        summary["_state_hash"] = hashlib.sha256(data).digest()
    return summary


@lru_cache(maxsize=128)
def _poll_slot(path, stamp, identity, language):
    summary = _read_slot(path, identity, language)
    if stamp != _stamp(path):
        raise ValueError("正在更新断点。")
    return dict(summary, updatedAt=stamp[-1] / 1e9)


def read_progress(root, language, args):
    """Read only verified counters, without creating directories or decoding program state."""
    from .program_staging import read_live
    if not isinstance(args, dict):
        return None
    try:
        program = _program(Path(root).resolve(), language, args, polling=True)
        saved = program.snapshot(polling=True)
        live = read_live(program)
        if live and (not saved or live["sequence"] > saved["sequence"]):
            return dict(live, id=program.name, source="staged")
        if saved:
            return dict(saved, id=program.name, source="checkpoint")
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _take_budget(ctx, args):
    # The host sets a single-use grant on the node context, never in model arguments.
    granted = getattr(ctx, "program_retry_limit", 0)
    ctx.program_retry_limit = ctx.program_retry_count = 0
    requested = args.get("checkpoint_retries", 0)
    if type(requested) is not int or requested not in (0, 1, 2):
        raise ValueError("checkpoint_retries 只接受整数 0、1 或 2。")
    if requested and "checkpoint_id" not in args:
        raise ValueError("自动续算需要 checkpoint_id。")
    return requested if type(granted) is int and requested == granted else 0


def _workspace_signature(ctx, program, *, marker=None):
    """Detect local side effects outside the one checkpoint before restarting."""
    from workbench import member_io

    digest, skipped = hashlib.sha256(), []
    try:
        files = member_io.walk(program.root, root_key=getattr(ctx, "root_key", None),
                               excluded={".sciauto", *hooks.VCS_METADATA_DIRS}, skipped=skipped)
        for name, folder, size in files:
            if name == program.relative or name == marker:
                continue
            info = (program.root / name).stat(follow_symlinks=False)
            entry = (name, folder, info.st_dev, info.st_ino, size, None if folder else info.st_mtime_ns)
            digest.update(repr(entry).encode())
    except OSError:
        return None
    return None if skipped else digest.digest()


def _restart_requested(result, summary, before):
    if result.get("ok") is not False or result.get("exitCode") != 75:
        return False
    if any(result.get(k) for k in ("error", "stderr", "figures", "cancelled", "timedOut", "blockedByHook")):
        return False
    return (summary.get("mode") == "batches" and summary["sequence"] > before
            and summary["completed"] < summary["total"])


def _dispatch_attempt(ctx, program, args, handler, retries, expected):
    if retries:
        # Walking the workspace may take time. Recheck immediately before dispatch.
        program.check_inputs(program.root)
        if program.snapshot(bind_state=True) != expected:
            raise ValueError("重启前断点已改变，请核对后手动继续。")
    ctx.guard()
    ctx.program_retry_count = len(retries)
    result = handler(ctx, program.root, dict(args, code=program.code), program)
    ctx.guard()
    program.check_inputs(program.root)
    return result


def _run_program(ctx, program, args, handler, limit):
    from . import program_recovery
    start = before = program.sequence()
    signature = _workspace_signature(ctx, program) if limit or getattr(ctx, "program_recovery", None) else None
    retries = []
    summary = None
    while True:
        with program_recovery.monitor(ctx, program, signature, before):
            result = _dispatch_attempt(ctx, program, args, handler, retries, summary)
        summary = program.snapshot(bind_state=len(retries) < limit) or {}
        end = summary.get("sequence", 0)
        if end < before:
            raise ValueError("程序断点丢失或发生回退，不能确认本次结果。")
        if len(retries) >= limit or not signature or not _restart_requested(result, summary, before):
            break
        if _workspace_signature(ctx, program) != signature:
            break
        retries.append(dict(exitCode=75, sequence=end, completed=summary["completed"], total=summary["total"]))
        before = end
    summary.pop("_state_hash", None)
    attempted = bool(start or retries)
    resumed = attempted and not result.get("effectUnknown") and (result.get("ok") is True or end > before)
    if attempted and not resumed and re.search(r"(?:Python|NumPy|R) runtime changed\.", result.get("stderr") or ""):
        result.setdefault("error", "断点与当前版本不兼容。请切回原运行环境继续，或另选断点名称重新计算。")
    result["checkpoint"] = dict(summary, id=program.name, resumeAttempted=attempted, resumed=resumed, sequence=end,
                                saved=end > start, retryLimit=limit, retryCount=len(retries), retries=retries)
    if resumed and getattr(ctx, "program_expected", None):
        result["checkpoint"]["resumedAfterInterruption"] = True
    return result


def run(ctx, root, language, args, handler):
    limit = _take_budget(ctx, args)
    if "checkpoint_id" not in args and "checkpoint_inputs" not in args:
        return handler(ctx, root, args, None)
    ctx.guard()
    lock = hashlib.sha256(_name(args).encode()).hexdigest()
    from .program_recovery import active_grant
    with active_grant(ctx, limit), cross_process_lock(
            execution_policy.control_directory(root) / f"progress-{lock}", timeout_sec=.3):
        program = prepare(root, language, args)
        approved = getattr(ctx, "program_input_hashes", None)
        if approved is not None and program.inputs != approved:
            raise ValueError("已确认的输入发生变化，请刷新流程后重新核对。")
        program.import_legacy()
        return _run_program(ctx, program, args, handler, limit)
