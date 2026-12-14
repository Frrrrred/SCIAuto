"""C4 Deterministic Scientific Lifecycle Hooks Engine (`.sciauto/hooks.json` + `.sciauto/hook_trust.json`).
Provides 5 built-in zero-config scientific guards (`raw_data_immutable`, `rng_seed_audit`,
`citation_bib_verify`, `env_lock_guard`, and SHA-256 content-addressed custom script trust),
plus reparse-safe out-of-workspace rollback and exact row-level SQLite control-plane reconciliation.
"""
from __future__ import annotations
import ast
from contextlib import closing
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess  # Exported by the original hooks facade.
import sys
import tempfile
import threading
import time
import unicodedata
import uuid

from .identity import process_create_token, sha256_file
from .tool_capabilities import SUBPROCESS_TOOL_NAMES
from .event_log import (
    _ctrl_key,
    active_host_writers_for,
    close_guard_mutation_cursor,
    cross_process_file_lock,
    ensure_private_host_dir,
    get_host_control_lock,
    get_host_vault_root,
    get_mutations_since,
    get_or_create_dpapi_secret,
    get_workspace_guard_lock,
    host_control_write_scope,
    is_deleted_sentinel,
    is_host_active_temp_file,
    is_reparse_or_link,
    open_guard_mutation_cursor,
    record_host_file_digest,
)

ALLOWED_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PreCompact", "PreStageVerify", "Stop"})
WRITE_TOOL_NAMES = SUBPROCESS_TOOL_NAMES | frozenset({"sciauto_write_file", "sciauto_edit_file", "report", "chart", "table"})
PATH_ARG_KEYS = ("path", "paths", "files", "notebook_path", "target", "dest", "destination", "output", "output_path", "file", "filepath", "source", "attachment")
ENV_MANIFEST_NAMES = frozenset({"requirements.txt", "environment.yml", "environment.yaml", "pyproject.toml", "renv.lock", "package.json"})
SQLITE_JOURNAL_SUFFIXES = ("-journal", "-wal", "-shm")
GUARDED_SQLITE_SPECS: dict[str, list[tuple[str, tuple[str, ...], tuple[str, ...]]]] = {
    ".sciauto/provenance.sqlite3": [
        ("path_ownership", ("path",), ("path", "class", "created_by_run", "base_sha256", "last_writer_run", "updated_ms")),
        ("blind_locks", ("path",), ("path", "locked", "reason", "actor", "updated_ms")),
        ("unblind_audit", ("audit_id",), ("audit_id", "path", "approved_by", "rationale", "ts_ms")),
    ],
    ".sciauto/memory_fabric.sqlite3": [
        ("memory_entries", ("id",), ("id", "title", "body", "claim_type", "scope", "provenance", "created_by", "review_state", "reviewer", "revision", "created_ms", "updated_ms")),
    ],
    ".sciauto/cas_refs.sqlite3": [
        ("cas_refs", ("ref_name",), ("ref_name", "sha256", "kind", "created_run", "updated_ms")),
    ],
    ".sciauto/events.sqlite3": [
        ("run_events", ("event_id",), ("event_id", "run_id", "parent_run_id", "actor", "seq", "ts_ms", "kind", "origin", "payload_json", "payload_sha256")),
    ],
    ".sciauto/project.sqlite3": [
        ("project", ("id",), ("id", "object_key", "owner", "created_at")),
        ("grants", ("sid",), ("sid", "role", "generation")),
        ("changes", ("n",), ("n", "event", "actor", "subject")),
        ("chats", ("id",), ("id", "actor", "model", "label")),
        ("jobs", ("id",), ("id", "chat", "actor", "generation", "model", "label", "status", "stopped", "owner_pid", "owner_birth")),
        ("messages", ("n",), ("n", "job", "role", "text")),
        ("tool_policies", ("chat", "actor", "generation", "tool"), ("chat", "actor", "generation", "tool", "mode", "revision")),
        ("tool_requests", ("id",), ("id", "chat", "actor", "generation", "job", "tool", "input", "status", "revision", "expires")),
    ],
}
_GUARDED_DB_BY_CF = {name.casefold(): name for name in GUARDED_SQLITE_SPECS}
_EMERGENCY_LOCKED_WORKSPACES: dict[str, str] = {}
_INLINE_BACKUP_MAX_BYTES = 4 * 1024 * 1024
_MAX_TOTAL_INLINE_BACKUP_BYTES = 64 * 1024 * 1024


def _emergency_lock_vault_path(root: Path) -> Path:
    from .provenance import workspace_vault_dir

    return workspace_vault_dir(root) / "emergency_lock.json"


def _process_create_token(pid: int) -> int | None:
    """Return an OS process-creation timestamp token for `pid` (`None` if `pid` is dead or inaccessible)."""
    return process_create_token(pid)


_ACTIVE_INFLIGHT_CURSORS: set[str] = set()
_ACTIVE_INFLIGHT_LOCK = threading.Lock()


def _register_active_inflight_cursor(cursor_id: str) -> None:
    if cursor_id:
        with _ACTIVE_INFLIGHT_LOCK:
            _ACTIVE_INFLIGHT_CURSORS.add(cursor_id)


def _unregister_active_inflight_cursor(cursor_id: str) -> None:
    if cursor_id:
        with _ACTIVE_INFLIGHT_LOCK:
            _ACTIVE_INFLIGHT_CURSORS.discard(cursor_id)


def _is_inflight_owner_alive(pid: int, expected_token: object, cursor_id: str = "") -> bool:
    if int(pid) == os.getpid():
        with _ACTIVE_INFLIGHT_LOCK:
            return bool(cursor_id and cursor_id in _ACTIVE_INFLIGHT_CURSORS)
    if not isinstance(expected_token, int) or expected_token <= 1:
        return False
    cur_tok = _process_create_token(pid)
    if cur_tok is None or cur_tok <= 1:
        return False
    return cur_tok == expected_token


def _cleanup_settled_guard(marker, record):
    directory = Path(record["backupDir"])
    parent = ensure_private_host_dir(get_host_vault_root() / "_guard_backups")
    if (directory.parent != parent or not directory.name.startswith("sciauto-guard-")
            or marker.name != f"guard_inflight_{record['pid']}_{record['cursorId']}.json"):
        raise ValueError("完整性备份位置与已结算事务不符")
    try:
        info = directory.lstat()
    except FileNotFoundError:
        pass
    else:
        if (not stat.S_ISDIR(info.st_mode) or is_reparse_or_link(directory)
                or [info.st_dev, info.st_ino] != record.get("backupIdentity")):
            raise ValueError("已结算备份目录身份不符")
        shutil.rmtree(directory)
    marker.unlink(missing_ok=True)


def _is_workspace_emergency_locked(root: Path, *, under_lock=False) -> str | None:
    from .provenance import workspace_vault_dir

    rk = _ctrl_key(root)
    if rk in _EMERGENCY_LOCKED_WORKSPACES:
        return _EMERGENCY_LOCKED_WORKSPACES[rk]
    vdir = workspace_vault_dir(root)
    lock_file = vdir / "emergency_lock.json"
    if os.path.lexists(lock_file):
        if is_reparse_or_link(lock_file) or not lock_file.is_file():
            return "工程紧急完整性锁文件异常（重解析点或非常规文件），按失败关闭策略拒绝执行"
        try:
            parsed = json.loads(lock_file.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                return "工程紧急完整性锁文件结构异常，按失败关闭策略拒绝执行"
            if parsed.get("locked", True):
                msg = str(parsed.get("reason") or "工程处于紧急完整性锁定状态")
                _EMERGENCY_LOCKED_WORKSPACES[rk] = msg
                return msg
        except Exception as exc:
            # Fail-closed (`A1 P1-1`): unreadable or half-written lockfile MUST be treated as locked!
            return f"工程紧急完整性锁文件无法读取或已损坏，按失败关闭策略拒绝执行: {exc}"

    # Scan for orphaned `guard_inflight_*.json` markers left by a crashed/killed prior host process (`A1 P1-B`)!
    try:
        inflight_markers = sorted(vdir.glob("guard_inflight_*.json"))
    except OSError as exc:
        return f"无法枚举宿主保护事务状态目录，按失败关闭策略拒绝执行: {exc}"
    for marker in inflight_markers:
        if is_reparse_or_link(marker) or not marker.is_file():
            if not os.path.lexists(marker):
                continue
            return f"检测到异常的在途保护标记 `{marker.name}`，按失败关闭策略锁定工程"
        try:
            m_obj = json.loads(marker.read_text(encoding="utf-8"))
            if not isinstance(m_obj, dict) or "pid" not in m_obj:
                raise ValueError("missing pid")
            m_pid = int(m_obj["pid"])
            m_tok = m_obj.get("pidCreateTime")
            m_cur = str(m_obj.get("cursorId") or "")
            m_bdir = str(m_obj.get("backupDir") or "")
        except FileNotFoundError:
            continue
        except Exception as exc:
            return f"在途保护标记 `{marker.name}` 损坏或无法解析，按失败关闭策略锁定工程: {exc}"
        if not under_lock and (m_obj.get("state") == "settled" or not _is_inflight_owner_alive(m_pid, m_tok, m_cur)):
            with get_workspace_guard_lock(root):
                return _is_workspace_emergency_locked(root, under_lock=True)
        if m_obj.get("state") == "settled":
            try:
                _cleanup_settled_guard(marker, m_obj)
            except OSError:
                pass  # The audit is settled; retry cleanup on the next open.
            except (KeyError, TypeError, ValueError) as exc:
                return f"已结算的保护事务记录无效: {exc}"
            continue
        if not _is_inflight_owner_alive(m_pid, m_tok, m_cur):
            crash_msg = (
                f"检测到前序宿主进程 (PID={m_pid}) 在子进程保护窗口内异常终止且未完成完整性回滚，"
                f"已保留隔离备份 `{m_bdir}` 并按失败关闭策略锁定工程"
            )
            try:
                _persist_workspace_emergency_lock(root, crash_msg)
            except Exception:
                _EMERGENCY_LOCKED_WORKSPACES[rk] = crash_msg
            return crash_msg
    return None


def _persist_workspace_emergency_lock(root: Path, reason: str) -> None:
    from .provenance import _atomic_fsync_write

    rk = _ctrl_key(root)
    _EMERGENCY_LOCKED_WORKSPACES[rk] = reason
    lock_file = _emergency_lock_vault_path(root)
    payload = (json.dumps({"locked": True, "reason": reason}, ensure_ascii=False) + "\n").encode("utf-8")
    _atomic_fsync_write(lock_file, payload)

_UNSEEDED_RNG_RE = re.compile(
    r"\b(?:random\.(?:random|randint|choice|shuffle|gauss|uniform)|np\.random\.(?:rand|randn|randint|choice)|torch\.rand(?:n|int)?)\s*\("
)
_SEED_SET_RE = re.compile(r"\b(?:seed|default_rng|RandomState|manual_seed|set\.seed)\s*\(")
_TEX_CITE_RE = re.compile(r"\\cite[a-zA-Z*]*\{([^}]+)\}")
_BIB_KEY_RE = re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,")


class HookTrustError(PermissionError):
    """Raised when a custom command hook lacks or fails content-addressed SHA-256 trust."""


def _sha256_file(path: Path) -> str:
    return sha256_file(path)


def _extract_path_candidates(args: dict | None, tool_name: str = "") -> list[str]:
    if not isinstance(args, dict):
        return []
    out: list[str] = []
    for k in PATH_ARG_KEYS:
        if (tool_name == "sciauto_edit_file" and k == "target") or (
            tool_name == "sciauto_compile_manuscript" and k == "source"
        ):
            continue
        val = args.get(k)
        if not val:
            continue
        if isinstance(val, (list, tuple, set)):
            for item in val:
                if item:
                    out.append(str(item))
        else:
            out.append(str(val))
    return out


def _has_win32_device_or_ads_syntax(raw_str: str) -> bool:
    slash_norm = raw_str.lstrip(" \t\r\n").replace("\\", "/")
    if slash_norm.startswith(("//?/", "//./", "/??/", "/?/")):
        return True
    raw_segs = [s for s in raw_str.replace("\\", "/").split("/") if s and s != "."]
    for idx_s, seg in enumerate(raw_segs):
        is_drive_root = idx_s == 0 and len(seg) == 2 and seg[1] == ":" and seg[0].isalpha()
        if not is_drive_root and ":" in seg:
            return True
    return False


def _strip_win32_extended_prefix(p_str: str) -> str:
    s_norm = p_str.replace("\\", "/")
    if s_norm.upper().startswith("//?/UNC/"):
        return "\\\\" + p_str[8:]
    if s_norm.startswith(("//?/", "//./", "/??/")):
        return p_str[4:]
    return p_str


_WIN32_RESERVED_DEV_STEMS = frozenset({
    "con", "prn", "aux", "nul", "conin$", "conout$",
    *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10)),
    "com\u00b9", "com\u00b2", "com\u00b3", "lpt\u00b9", "lpt\u00b2", "lpt\u00b3",
})


def _has_nt_verbatim_hazard_seg(seg: str) -> bool:
    if seg in (".", ".."):
        return False
    if seg != seg.rstrip(". "):
        return True
    stem = unicodedata.normalize("NFC", seg).rstrip(". ").split(".", 1)[0].split(":", 1)[0].rstrip(". ").casefold()
    return stem in _WIN32_RESERVED_DEV_STEMS


def _nt_verbatim_path(p: Path) -> Path:
    """Return `\\\\?\\<abspath>` (or `\\\\?\\UNC\\...`) on Windows after collapsing `.`/`..` whenever ANY segment has trailing dot/space or Win32 reserved stem."""
    if os.name != "nt":
        return p
    raw = str(p)
    if raw.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
        return p
    s_raw = _strip_win32_extended_prefix(raw).replace("/", "\\")
    drv, tail = os.path.splitdrive(s_raw)
    has_root = tail.startswith("\\")
    collapsed: list[str] = []
    for seg in tail.split("\\"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if collapsed and collapsed[-1] != "..":
                collapsed.pop()
            elif not has_root:
                collapsed.append("..")
        else:
            collapsed.append(seg)
    s = drv + ("\\" if has_root else "") + "\\".join(collapsed)
    if any(_has_nt_verbatim_hazard_seg(seg) for seg in collapsed):
        if drv.startswith("\\\\"):
            return Path("\\\\?\\UNC\\" + s[2:])
        if len(drv) == 2 and drv[1] == ":" and has_root:
            return Path("\\\\?\\" + s)
        base = _strip_win32_extended_prefix(os.getcwd()).rstrip("\\/")
        return _nt_verbatim_path(Path(base + "\\" + s))
    return Path(s) if s != s_raw else p


def _lexists_lit(p: Path) -> bool:
    return os.path.lexists(_nt_verbatim_path(p))


def _rel_under_root_ci_safe(cand_resolved: Path, root: Path) -> list[str] | None:
    """Return relative parts of `cand_resolved` under `root`, using `os.path.samefile` on ancestors so APFS/case-insensitive
    `PosixPath.resolve()` (which preserves non-symlink input casing like `../<WS>/.SCIAUTO` or `SRC/_h.py`) NEVER escapes (`A1a P0/P1`)!
    """
    if cand_resolved == root:
        return []
    if root in cand_resolved.parents:
        return list(cand_resolved.relative_to(root).parts)
    cur = cand_resolved
    tail: list[str] = []
    while cur != cur.parent:
        try:
            if os.path.lexists(cur) and os.path.samefile(cur, root):
                return list(reversed(tail))
        except OSError:
            pass
        tail.append(cur.name)
        cur = cur.parent
    return None


def _is_raw_protected_rel(rel_posix: str, workspace_path: str | Path | None = None) -> bool:
    raw_str = str(rel_posix or "")
    if not raw_str:
        return False
    if "\x00" in raw_str or _has_win32_device_or_ads_syntax(raw_str):
        return True
    norm = os.path.normpath(raw_str).replace("\\", "/").strip("/")
    parts = [unicodedata.normalize("NFC", p).rstrip(". ").casefold() for p in norm.split("/") if p and p != "."]
    if parts and (parts[0] == "raw" or (len(parts) >= 2 and parts[0] == "data" and parts[1] == "raw")):
        return True
    if workspace_path is not None:
        try:
            root = Path(_strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
            cand = Path(raw_str)
            res_raw = cand.resolve() if cand.is_absolute() else (root / cand).resolve()
            resolved = Path(_strip_win32_extended_prefix(str(res_raw)))
            rel_p = _rel_under_root_ci_safe(resolved, root)
            if rel_p is not None:
                rp_cf = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in rel_p]
                if rp_cf and (rp_cf[0] == "raw" or (len(rp_cf) >= 2 and rp_cf[0] == "data" and rp_cf[1] == "raw")):
                    return True
        except OSError:
            return True
    return False


def _is_control_plane_protected_rel(rel_posix: str, workspace_path: str | Path | None = None) -> bool:
    raw_str = str(rel_posix or "")
    if not raw_str:
        return False
    if "\x00" in raw_str or _has_win32_device_or_ads_syntax(raw_str):
        return True
    norm = os.path.normpath(raw_str).replace("\\", "/").strip("/")
    parts = [unicodedata.normalize("NFC", p).rstrip(". ").casefold() for p in norm.split("/") if p and p != "."]
    if parts and parts[0] == ".sciauto":
        return True
    if workspace_path is not None:
        try:
            root = Path(_strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
            cand = Path(raw_str)
            res_raw = cand.resolve() if cand.is_absolute() else (root / cand).resolve()
            resolved = Path(_strip_win32_extended_prefix(str(res_raw)))
            rel_p = _rel_under_root_ci_safe(resolved, root)
            if rel_p is not None:
                rp_cf = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in rel_p]
                if rp_cf and rp_cf[0] == ".sciauto":
                    return True
        except OSError:
            return True
    return False


VCS_METADATA_DIRS = frozenset({".git", ".hg", ".sl", ".svn", ".bzr", ".jj", "_darcs", "cvs", ".fslckout", "_fossil_"})
_ENV_CONTAINER_DIRS = frozenset({".venv", "venv", ".conda", ".pixi"})
_HOST_EXEC_PERSIST_DIRS = VCS_METADATA_DIRS | _ENV_CONTAINER_DIRS | frozenset(
    {".vscode", ".husky", ".idea", ".devcontainer", ".rproj.user", "conda-meta"}
)


# --- Cohesive lifecycle & raw-guard submodules bound into `workbench.hooks` ---
from ._facade import bind_modules as _bind_modules  # noqa: E402
from .hooks_pkg import (  # noqa: E402
    persistence_rules as _persistence_rules,
    venv_and_inode_scan as _venv_and_inode_scan,
    backup_and_sqlite_ops as _backup_and_sqlite_ops,
    sqlite_snapshot_capture as _sqlite_snapshot_capture,
    snapshot_reconcile as _snapshot_reconcile,
    raw_guard_enforcer as _raw_guard_enforcer,
    lifecycle_runner as _lifecycle_runner,
)

_bind_modules(
    globals(),
    _persistence_rules,
    _venv_and_inode_scan,
    _backup_and_sqlite_ops,
    _sqlite_snapshot_capture,
    _snapshot_reconcile,
    _raw_guard_enforcer,
    _lifecycle_runner,
)
del _bind_modules
