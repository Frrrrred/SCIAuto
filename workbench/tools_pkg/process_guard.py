"""Capability shims, scrubbed environment, git-exposure scan, and guarded subprocess runner."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
from time import monotonic

from workbench import runtime_paths
from workbench.identity import attach_win_job_kill_on_close, is_reparse_or_link, terminate_process_tree

_SCRUB_ENV_RE = re.compile(
    r"(?:API_KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL|AUTHORIZATION|SLURM_JWT|SCIAUTO_BLIND_VAULT|^PYTHON|^GIT_)",
    re.I,
)
_CAPABILITY_SHIM_DIR: str | None = None
_POSIX_SHIM_BYTES = b"#!/bin/sh\necho 'SCIAuto capability guard: direct scancel from subprocess is forbidden' >&2\nexit 126\n"
_WIN_SHIM_BYTES = b"@echo off\r\necho SCIAuto capability guard: direct scancel from subprocess is forbidden 1>&2\r\nexit /b 126\r\n"
_BLIND_PLACEHOLDER_SHIM = (
    b"# SCIAUTO_BLIND_HOLDOUT_LOCKED: content sequestered in encrypted host vault until formal unblinding\n"
)
_SITECUSTOMIZE_BYTES = (
    "import os as _os, re as _re, sys as _sys\n"
    "_SHIM_D = _os.path.dirname(_os.path.abspath(__file__))\n"
    "try:\n"
    "    _sys.path.remove(_SHIM_D)\n"
    "except ValueError:\n"
    "    pass\n"
    "_JID_RE = _re.compile(r'^\\d+(?:_\\d+)?$')\n"
    "_SPLIT_RE = _re.compile(r'[\\s\"\\x27;|&()]+')\n"
    "_ALLOWED = {s.strip() for s in _os.environ.get('SCIAUTO_ALLOWED_SLURM_JOBS', '').split(',') if s.strip()}\n"
    "_BLIND_ACTIVE = _os.environ.get('SCIAUTO_HAS_BLIND_LOCKS', '') == '1'\n"
    "def _norm_abs(p_arg):\n"
    "    try:\n"
    "        raw = _os.fsdecode(_os.fspath(p_arg))\n"
    "    except Exception:\n"
    "        raw = str(p_arg)\n"
    "    try:\n"
    "        raw = _os.path.abspath(raw)\n"
    "    except Exception:\n"
    "        pass\n"
    "    return raw.replace('\\\\', '/').lower()\n"
    "def _sciauto_audit(event, args):\n"
    "    if event in ('open', 'os.listdir', 'os.scandir', 'os.chdir') and args:\n"
    "        p_arg = args[0]\n"
    "        if isinstance(p_arg, (str, bytes)) or hasattr(p_arg, '__fspath__'):\n"
    "            ps = _norm_abs(p_arg)\n"
    "            if '.sciauto_blind_vault' in ps:\n"
    "                raise PermissionError('SCIAuto CPython runtime audit guard blocked access to host blind vault')\n"
    "            if _BLIND_ACTIVE and ('/.git/' in ps or ps.endswith('/.git') or '/.sciauto/' in ps or ps.endswith('/.sciauto')):\n"
    "                raise PermissionError('SCIAuto CPython runtime audit guard blocked .git/.sciauto control-plane access during blind lock')\n"
    "    elif event in ('subprocess.Popen', 'os.exec', 'os.spawn', 'os.posix_spawn', 'os.system'):\n"
    "        raw_items = []\n"
    "        if event == 'subprocess.Popen' and len(args) >= 2:\n"
    "            exe, argv = args[0], args[1]\n"
    "            if exe:\n"
    "                raw_items.append(str(exe))\n"
    "            if isinstance(argv, (list, tuple)):\n"
    "                raw_items.extend(str(x) for x in argv)\n"
    "            elif argv:\n"
    "                raw_items.extend(t for t in _SPLIT_RE.split(str(argv)) if t)\n"
    "        elif event == 'os.system' and args:\n"
    "            raw_items.extend(t for t in _SPLIT_RE.split(str(args[0])) if t)\n"
    "        else:\n"
    "            for item in args:\n"
    "                if isinstance(item, (list, tuple)):\n"
    "                    raw_items.extend(str(x) for x in item)\n"
    "                elif isinstance(item, (str, bytes)):\n"
    "                    s = item.decode('utf-8', 'replace') if isinstance(item, bytes) else item\n"
    "                    raw_items.extend(t for t in _SPLIT_RE.split(s) if t)\n"
    "        cand_tokens = []\n"
    "        for item in raw_items:\n"
    "            if ' ' in item or '\"' in item or \"'\" in item:\n"
    "                cand_tokens.extend(t for t in _SPLIT_RE.split(item) if t)\n"
    "            elif item:\n"
    "                cand_tokens.append(item)\n"
    "        saw_py = False\n"
    "        for idx, tok in enumerate(cand_tokens):\n"
    "            clean_t = tok.strip('\"\\x27 ')\n"
    "            base = clean_t.replace('\\\\', '/').rsplit('/', 1)[-1].lower()\n"
    "            for ext in ('.exe', '.cmd', '.bat', '.sh'):\n"
    "                if base.endswith(ext):\n"
    "                    base = base[:-len(ext)]\n"
    "            if base in ('python', 'python3') or base.startswith('python3.'):\n"
    "                saw_py = True\n"
    "            elif _BLIND_ACTIVE and saw_py and clean_t.startswith('-') and not clean_t.startswith('--') and any(c in clean_t[1:] for c in ('I', 'E', 'S')):\n"
    "                raise PermissionError('SCIAuto CPython runtime audit guard blocked -I/-E/-S audit bypass during blind lock')\n"
    "            if _BLIND_ACTIVE and base in ('git', '.git'):\n"
    "                raise PermissionError('SCIAuto CPython runtime audit guard blocked git invocation during blind lock')\n"
    "            if base == 'scancel':\n"
    "                tail = [t.strip('\"\\x27 ') for t in cand_tokens[idx + 1:] if t != tok]\n"
    "                if not tail or any((not _JID_RE.match(t)) or (t not in _ALLOWED) for t in tail):\n"
    "                    raise PermissionError('SCIAuto CPython runtime audit guard blocked unauthorized scancel invocation')\n"
    "_sys.addaudithook(_sciauto_audit)\n"
    "def _package_digest(names, detailed=False):\n"
    "    if not names:\n"
    "        return ''\n"
    "    packages = names.split(',')\n"
    "    unknown = '0' * (64 + (17 * len(packages) if detailed else 0))\n"
    "    try:\n"
    "        from importlib.metadata import version, PackageNotFoundError\n"
    "        from hashlib import sha256\n"
    "        digest = sha256()\n"
    "        proofs = []\n"
    "        for name in packages:\n"
    "            try:\n"
    "                value = version(name)\n"
    "                state = 'v'\n"
    "            except PackageNotFoundError:\n"
    "                value = '<missing>'\n"
    "                state = 'm'\n"
    "            if not value or len(value)>256 or not value.isprintable():\n"
    "                return unknown\n"
    "            line = (name+'='+value+'\\n').encode()\n"
    "            digest.update(line)\n"
    "            if detailed:\n"
    "                proofs.append(state+sha256(line).hexdigest()[:16])\n"
    "        return digest.hexdigest()+''.join(proofs)\n"
    "    except Exception:\n"
    "        return unknown\n"
    "_request = _os.environ.pop('SCIAUTO_PYTHON_TOKEN', '')\n"
    "_token = _request[:32]\n"
    "if _re.fullmatch('[a-f0-9]{32}', _token):\n"
    "    try:\n"
    "        _signal = _package_digest(_request[32:].lstrip(':'), _request[32:33] == ':')\n"
    "        _os.write(2, (_token + '%03d%03d%03d' % _sys.version_info[:3] + _signal).encode('ascii'))\n"
    "        del _signal\n"
    "    except OSError:\n"
    "        pass\n"
    "del _token, _request\n"
).encode("utf-8")
_SHIM_EXPECTED = {
    "scancel": (_POSIX_SHIM_BYTES, hashlib.sha256(_POSIX_SHIM_BYTES).hexdigest()),
    "scancel.cmd": (_WIN_SHIM_BYTES, hashlib.sha256(_WIN_SHIM_BYTES).hexdigest()),
    "scancel.bat": (_WIN_SHIM_BYTES, hashlib.sha256(_WIN_SHIM_BYTES).hexdigest()),
    "sitecustomize.py": (_SITECUSTOMIZE_BYTES, hashlib.sha256(_SITECUSTOMIZE_BYTES).hexdigest()),
    "blind_placeholder.txt": (_BLIND_PLACEHOLDER_SHIM, hashlib.sha256(_BLIND_PLACEHOLDER_SHIM).hexdigest()),
}



def _ensure_capability_shim_dir() -> str:
    """Create & SHA-256 re-verify the capability shim + PEP 578 `sitecustomize.py` before every subprocess launch."""
    global _CAPABILITY_SHIM_DIR
    import atexit
    import stat as _stat
    import tempfile as _tempfile
    from workbench.event_log import is_reparse_or_link

    need_rebuild = True
    if _CAPABILITY_SHIM_DIR and os.path.isdir(_CAPABILITY_SHIM_DIR) and not is_reparse_or_link(_CAPABILITY_SHIM_DIR):
        d_check = Path(_CAPABILITY_SHIM_DIR)
        try:
            existing_names = {p.name for p in d_check.iterdir()}
            if existing_names == set(_SHIM_EXPECTED.keys()) and all(
                (not is_reparse_or_link(d_check / fn))
                and hashlib.sha256((d_check / fn).read_bytes()).hexdigest() == exp_sha
                for fn, (_, exp_sha) in _SHIM_EXPECTED.items()
            ):
                need_rebuild = False
        except OSError:
            need_rebuild = True

    if not need_rebuild:
        return _CAPABILITY_SHIM_DIR  # type: ignore[return-value]

    if _CAPABILITY_SHIM_DIR and os.path.lexists(_CAPABILITY_SHIM_DIR):
        for p_old in Path(_CAPABILITY_SHIM_DIR).glob("*"):
            try:
                os.chmod(p_old, _stat.S_IWRITE | _stat.S_IREAD)
            except OSError:
                pass
        shutil.rmtree(_CAPABILITY_SHIM_DIR, ignore_errors=True)
    d = Path(_tempfile.mkdtemp(prefix="sciauto-cap-shim-"))
    atexit.register(lambda p=d: shutil.rmtree(p, ignore_errors=True))
    for fn, (raw_b, _) in _SHIM_EXPECTED.items():
        fp = d / fn
        fp.write_bytes(raw_b)
        try:
            mode = (_stat.S_IRUSR | _stat.S_IXUSR) if fn != "sitecustomize.py" else _stat.S_IRUSR
            os.chmod(fp, mode)
        except OSError:
            pass
    _CAPABILITY_SHIM_DIR = str(d)
    return _CAPABILITY_SHIM_DIR


def _host_has_real_scancel(orig_path_str: str | None = None, shim_dir: str | None = None) -> bool:
    """Detect whether the host OS has Slurm (`scancel` binary, `SLURM_CONF`, `/etc/slurm/slurm.conf`, or munge socket)."""
    if os.environ.get("SLURM_CONF") or os.path.exists("/etc/slurm/slurm.conf") or os.path.exists("/var/run/munge/munge.socket.2"):
        return True
    shim_norm = os.path.normcase(os.path.abspath(shim_dir)) if shim_dir else ""
    candidates = ["/usr/bin/scancel", "/usr/local/bin/scancel", "/opt/slurm/bin/scancel"]
    raw_path = orig_path_str if orig_path_str is not None else os.environ.get("PATH", "")
    for p_dir in raw_path.split(os.pathsep):
        if not p_dir:
            continue
        try:
            if shim_norm and os.path.normcase(os.path.abspath(p_dir)) == shim_norm:
                continue
        except OSError:
            continue
        candidates.append(os.path.join(p_dir, "scancel"))
        candidates.append(os.path.join(p_dir, "scancel.exe"))
    return any(os.path.isfile(c) for c in candidates)


def _scrubbed_env(
    *,
    allowed_slurm_job_ids: set[str] | tuple[str, ...] = (),
    has_blind_locks: bool = False,
    workspace_root: str | Path | None = None,
):
    orig_pypath = os.environ.get("PYTHONPATH", "").strip()
    cleaned = {k: v for k, v in os.environ.items() if not _SCRUB_ENV_RE.search(k)}
    cleaned["PYTHONUTF8"] = "1"
    cleaned["MPLBACKEND"] = "Agg"
    shim_dir = _ensure_capability_shim_dir()
    cleaned["PYTHONPATH"] = f"{shim_dir}{os.pathsep}{orig_pypath}" if orig_pypath else shim_dir
    cleaned["SCIAUTO_ALLOWED_SLURM_JOBS"] = ",".join(
        sorted(str(j).strip() for j in (allowed_slurm_job_ids or ()) if str(j).strip())
    )
    if workspace_root is not None:
        try:
            ws_parent = str(Path(workspace_root).resolve().parent)
            cleaned["GIT_CEILING_DIRECTORIES"] = ws_parent
            cleaned["GIT_DISCOVERY_ACROSS_FILESYSTEM"] = "0"
        except (OSError, RuntimeError, ValueError):
            pass
    if has_blind_locks:
        cleaned["SCIAUTO_HAS_BLIND_LOCKS"] = "1"
    else:
        cleaned.pop("SCIAUTO_HAS_BLIND_LOCKS", None)
    sep = os.pathsep
    orig_parts = [p for p in cleaned.get("PATH", "").split(sep) if p]
    safe_parts = [shim_dir]
    for p_dir in orig_parts:
        try:
            dp = Path(p_dir)
            if (dp / "scancel").is_file() or (dp / "scancel.exe").is_file():
                continue
        except OSError:
            pass
        safe_parts.append(p_dir)
    cleaned["PATH"] = sep.join(safe_parts)
    return cleaned


if os.name == "nt":
    import ctypes as _ct
    from ctypes import wintypes as _wt

    _NTDLL = _ct.WinDLL("ntdll", use_last_error=True, winmode=0x800)
    _NT_RESUME_PROCESS = _NTDLL.NtResumeProcess
    _NT_RESUME_PROCESS.argtypes = [_wt.HANDLE]
    _NT_RESUME_PROCESS.restype = _ct.c_long
else:
    _NT_RESUME_PROCESS = None


def _resume_suspended_process(proc: subprocess.Popen) -> None:
    if os.name != "nt":
        return
    status = _NT_RESUME_PROCESS(_wt.HANDLE(int(proc._handle)))
    if status != 0:
        raise PermissionError(f"无法恢复挂起子进程句柄 (NTSTATUS={status:#x})")


def _attach_kill_on_close_job(proc: subprocess.Popen):
    """On Windows, bind subprocess to an unnamed Job Object with KILL_ON_JOB_CLOSE so no background child outlives the tool call."""
    return attach_win_job_kill_on_close(proc)


def _close_job_tree(proc: subprocess.Popen, job_ctx) -> None:
    terminate_process_tree(proc, job_ctx=job_ctx, timeout=2.0)


def _pipe_chunks(fd, python_startup):
    chunks = iter(lambda: os.read(fd, 8192), b"")
    return python_startup.filter_stderr(chunks) if python_startup else chunks


def _start_pipe_reader(raw_pipe, sink: list[bytes], max_bytes: int, tail_sink: list[bytes] | None = None,
                       *, python_startup=None):
    """Read raw OS fd via `os.read` (`bufsize=0`) keeping BOTH head and rolling tail so end-of-run tracebacks are never lost!"""
    import threading

    fd = raw_pipe.fileno()
    tail_cap = max(8192, max_bytes)

    def _drain():
        kept = 0
        tail_buf = bytearray()
        try:
            for chunk in _pipe_chunks(fd, python_startup):
                if kept < max_bytes:
                    take = chunk[: max_bytes - kept]
                    sink.append(take)
                    kept += len(take)
                    rem = chunk[len(take) :]
                else:
                    rem = chunk
                if rem and tail_sink is not None:
                    tail_buf.extend(rem)
                    if len(tail_buf) > tail_cap:
                        del tail_buf[: len(tail_buf) - tail_cap]
        except OSError:
            pass
        finally:
            if tail_sink is not None and tail_buf:
                tail_sink.append(bytes(tail_buf))

    th = threading.Thread(target=_drain, daemon=True)
    th.start()
    return th


def _is_git_object_dir(cand: Path) -> bool:
    """Detect any bare, separate, `commondir` (`objects`+`refs` incl. symlinked object store), or worktree (`HEAD`+`commondir`/`config`) Git directory (`A3/A5a P1`)."""
    from workbench.event_log import is_reparse_or_link

    try:
        if not os.path.lexists(cand) or is_reparse_or_link(cand) or not cand.is_dir():
            return False
        has_objs = os.path.lexists(cand / "objects") and (
            is_reparse_or_link(cand / "objects") or (cand / "objects").is_dir()
        )
        has_refs = os.path.lexists(cand / "refs") and (
            is_reparse_or_link(cand / "refs") or (cand / "refs").is_dir()
        )
        if has_objs and has_refs:
            return True
        if os.path.lexists(cand / "HEAD"):
            if has_objs or has_refs:
                return True
            for marker in ("commondir", "config", "gitdir"):
                mp = cand / marker
                if os.path.lexists(mp) and (is_reparse_or_link(mp) or mp.is_file()):
                    return True
        return False
    except OSError:
        return True


def _resolve_commondir_target(git_dir: Path) -> tuple[Path | None, bool]:
    """Resolve optional `commondir` file inside any `.git` directory or worktree metadata dir without trusting reparse points (`A5a P1`)."""
    from workbench.event_log import is_reparse_or_link

    common_file = git_dir / "commondir"
    if not os.path.lexists(common_file):
        return None, False
    if is_reparse_or_link(common_file) or not common_file.is_file():
        return None, True
    try:
        cd_val = common_file.read_bytes()[:4096].decode("utf-8", errors="strict").strip()
        if not cd_val:
            return None, True
        cp = Path(cd_val)
        return (cp if cp.is_absolute() else (git_dir / cp)).resolve(), False
    except Exception:
        return None, True


def _is_in_workspace_git_persistence_target(workspace_path, raw_or_rel_path: str) -> bool:
    """Reject writes into any in-workspace `.git` pointer target, `commondir` (`git_common/`), bare repo, or root-level bare/`gitdir: .` repo (`A5a P1`)."""
    from workbench import hooks

    if workspace_path is None:
        return False
    raw_s = str(raw_or_rel_path or "").strip()
    if not raw_s:
        return False
    try:
        root_p = Path(hooks._strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
        if not root_p.is_dir():
            return False
        _, in_ws_git_entries, has_unparseable_git = _scan_git_exposure(root_p)
        if has_unparseable_git:
            return True
        if not in_ws_git_entries:
            return False
        clean_s = hooks._strip_win32_extended_prefix(raw_s)
        cp = Path(clean_s)
        if not cp.is_absolute():
            if os.name == "nt" and clean_s[:1] in ("/", "\\") and not clean_s.startswith(("\\\\", "//")):
                cp = Path((root_p.drive or "") + "\\" + clean_s.lstrip("/\\").replace("/", "\\"))
            else:
                cp = root_p / clean_s
        res_t = Path(hooks._strip_win32_extended_prefix(str(cp.resolve())))
        for gp in in_ws_git_entries:
            gp_res = Path(hooks._strip_win32_extended_prefix(str(gp.resolve())))
            if hooks._rel_under_root_ci_safe(res_t, gp_res) is not None:
                return True
    except (OSError, ValueError):
        return True
    return False


def _resolve_gitfile_targets(git_file: Path) -> tuple[list[Path], bool]:
    """Parse a `.git` file (`gitdir: <path>` + optional `commondir`) without trusting reparse points; returns `(targets, unparseable)`."""
    from workbench.event_log import is_reparse_or_link

    if is_reparse_or_link(git_file) or not git_file.is_file():
        return [], True
    try:
        raw_txt = git_file.read_bytes()[:8192].decode("utf-8", errors="strict")
    except Exception:
        return [], True
    gitdir_val = ""
    for line in raw_txt.splitlines():
        s = line.strip()
        if s.lower().startswith("gitdir:"):
            gitdir_val = s.split(":", 1)[1].strip()
            break
    if not gitdir_val:
        return [], True
    try:
        gp = Path(gitdir_val)
        target_dir = (gp if gp.is_absolute() else (git_file.parent / gp)).resolve()
    except Exception:
        return [], True
    targets = [target_dir]
    common_dir, bad_cd = _resolve_commondir_target(target_dir)
    if bad_cd:
        return targets, True
    if common_dir is not None and common_dir not in targets:
        targets.append(common_dir)
    return targets, False


def _scan_git_exposure(root: Path) -> tuple[bool, list[Path], bool]:
    """Detect ancestor `.git`/bare repos, in-workspace `.git` dirs/files, `gitdir:`/`commondir` targets, and bare repos (`A3/A5a P1`).
    Returns `(has_any_git, in_ws_paths_to_mask, has_unparseable_or_root_git)`.
    """
    from workbench import hooks
    from workbench.event_log import is_reparse_or_link

    root_p = Path(hooks._strip_win32_extended_prefix(str(Path(root).resolve())))
    if _is_git_object_dir(root_p):
        return True, [root_p], True

    has_ancestor_git = False
    has_unparseable = False
    cur = root_p.parent
    while True:
        if os.path.lexists(cur / ".git") or _is_git_object_dir(cur):
            has_ancestor_git = True
            break
        if cur.parent == cur:
            break
        cur = cur.parent

    in_ws_mask: dict[str, Path] = {}
    has_in_ws_git = False

    def _register_git_target(gt_raw: Path) -> None:
        nonlocal has_unparseable
        gt_res = Path(hooks._strip_win32_extended_prefix(str(gt_raw.resolve())))
        rel_gt = hooks._rel_under_root_ci_safe(gt_res, root_p)
        if rel_gt is not None:
            if len(rel_gt) == 0:
                has_unparseable = True
                in_ws_mask[root_p.as_posix().casefold()] = root_p
            else:
                canon_gt = root_p.joinpath(*rel_gt)
                in_ws_mask[canon_gt.as_posix().casefold()] = canon_gt

    if os.path.lexists(root_p) and not is_reparse_or_link(root_p) and root_p.is_dir():
        stack = [root_p]
        ctrl_dir = root_p / ".sciauto"
        while stack:
            d = stack.pop()
            try:
                with os.scandir(d) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError:
                has_unparseable = True
                continue
            for entry in entries:
                ep = Path(entry.path)
                if ep == ctrl_dir or entry.name.lower() == ".sciauto":
                    continue
                if entry.name.lower() == ".git":
                    has_in_ws_git = True
                    _register_git_target(ep)
                    if is_reparse_or_link(ep):
                        has_unparseable = True
                    elif entry.is_file(follow_symlinks=False):
                        g_targets, bad_gf = _resolve_gitfile_targets(ep)
                        if bad_gf:
                            has_unparseable = True
                        for gt in g_targets:
                            _register_git_target(gt)
                    elif entry.is_dir(follow_symlinks=False):
                        cd_dir, bad_cd = _resolve_commondir_target(ep)
                        if bad_cd:
                            has_unparseable = True
                        if cd_dir is not None:
                            _register_git_target(cd_dir)
                    continue
                if not is_reparse_or_link(ep) and entry.is_dir(follow_symlinks=False):
                    if _is_git_object_dir(ep):
                        has_in_ws_git = True
                        _register_git_target(ep)
                        cd_dir2, bad_cd2 = _resolve_commondir_target(ep)
                        if bad_cd2:
                            has_unparseable = True
                        if cd_dir2 is not None:
                            _register_git_target(cd_dir2)
                        continue
                    stack.append(ep)
    ordered_mask = [in_ws_mask[k] for k in sorted(in_ws_mask)]
    return (has_ancestor_git or has_in_ws_git or has_unparseable), ordered_mask, has_unparseable


def _blind_locks_require_docker(root: Path) -> bool:
    """Whenever ANY blind lock is active (`A5 P1`), MANDATE `--network none` Docker container isolation
    so the host DPAPI blind vault, ancestor `.git`, and `.sciauto` control-plane DBs remain 100% OS-isolated!
    """
    from workbench import provenance

    try:
        return bool(provenance.ProvenanceLedger(root).list_blind_locks())
    except Exception:
        return True


def _run_guarded_process(
    cmd,
    cwd,
    guard,
    timeout_sec,
    *,
    stdin_bytes=None,
    allowed_slurm_job_ids: tuple[str, ...] = (),
    custom_env: dict | None = None,
    staged_container: bool = False,
    on_started=None,
    python_startup=None,
    policy_root: Path | None = None,
):
    from time import sleep

    from workbench import execution_policy

    workspace = policy_root if policy_root is not None else cwd
    if workspace is not None:
        control = execution_policy.directory(workspace)
        guard = execution_policy.live_guard(control, execution_policy.generation(control), guard)
    guard()
    max_to = max(90, int(os.environ.get("SCIAUTO_MAX_SUBPROC_TIMEOUT_SEC") or 1800))
    deadline = monotonic() + max(1, min(int(timeout_sec), max_to))
    has_blind = workspace is not None and _blind_locks_require_docker(Path(workspace))
    if staged_container and list(cmd[:2]) != ["docker", "run"]:
        raise PermissionError("隔离执行器启动目标无效")
    if has_blind and not staged_container:
        raise PermissionError("盲法锁定期间禁止启动宿主执行器")
    if custom_env is not None:
        env = dict(custom_env)
    else:
        env = _scrubbed_env(
            allowed_slurm_job_ids=allowed_slurm_job_ids,
            has_blind_locks=has_blind,
            workspace_root=cwd,
        )
    if python_startup:
        env["SCIAUTO_PYTHON_TOKEN"] = python_startup.request
    if Path(str(cmd[0])).name.casefold() in ("docker", "docker.exe"):
        env = _local_docker_env(env)
    if staged_container:
        cmd = [runtime_paths.docker_command(), *cmd[1:]]
    popen_kw = {"start_new_session": True} if os.name != "nt" else {}
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if os.name == "nt":
        cflags |= 0x00000004  # CREATE_SUSPENDED: bind Job Object BEFORE instruction 0 executes!
    guard()
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        bufsize=0,
        stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=cflags,
        **popen_kw,
    )
    job_ctx = None
    try:
        if os.name == "nt":
            job_ctx = _attach_kill_on_close_job(proc)
            if job_ctx is None:
                proc.kill()
                raise PermissionError("Windows Job Object 进程树隔离沙箱绑定失败，已按安全策略拒绝执行")
            guard()
            _resume_suspended_process(proc)
    except BaseException:
        _close_job_tree(proc, job_ctx)
        for s in (proc.stdin, proc.stdout, proc.stderr):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        raise

    out_chunks: list[bytes] = []
    out_tail: list[bytes] = []
    err_chunks: list[bytes] = []
    err_tail: list[bytes] = []
    t_out = _start_pipe_reader(proc.stdout, out_chunks, 32768, out_tail)
    t_err = _start_pipe_reader(proc.stderr, err_chunks, 16384, err_tail,
                               python_startup=python_startup)

    def _merge_head_tail(head_parts: list[bytes], tail_parts: list[bytes], head_chars: int, tail_chars: int) -> str:
        head_s = b"".join(head_parts).decode("utf-8", "replace")
        tail_s = b"".join(tail_parts).decode("utf-8", "replace")
        combined = head_s + tail_s
        budget = head_chars + tail_chars
        if len(combined) <= budget and not tail_parts:
            return combined
        tail_keep = tail_s[-tail_chars:] if tail_s else combined[-tail_chars:]
        return head_s[:head_chars] + "\n...[中间日志已折叠，保留末尾输出]...\n" + tail_keep

    try:
        if stdin_bytes is not None and proc.stdin is not None:
            if on_started is not None:
                on_started(proc.pid)
            try:
                mv = memoryview(stdin_bytes)
                sent = 0
                in_fd = proc.stdin.fileno()
                while sent < len(mv):
                    sent += os.write(in_fd, mv[sent:])
            except OSError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                proc.stdin = None
        while monotonic() < deadline:
            guard()
            rc = proc.poll()
            if rc is not None:
                _close_job_tree(proc, job_ctx)
                job_ctx = None
                t_out.join(timeout=0.5)
                t_err.join(timeout=0.5)
                out_txt = _merge_head_tail(out_chunks, out_tail, 6000, 6000)
                err_txt = _merge_head_tail(err_chunks, err_tail, 3000, 5000)
                return rc, out_txt, err_txt
            sleep(0.05)
        raise TimeoutError("脚本或命令执行超时")
    finally:
        _close_job_tree(proc, job_ctx)
        try:
            proc.wait(timeout=1.0)
        except (OSError, subprocess.SubprocessError):
            pass
        t_out.join(timeout=0.4)
        t_err.join(timeout=0.4)
        # Only close raw FileIO handles AFTER job tree is dead and reader threads joined (never deadlocks!)
        if not t_out.is_alive() and proc.stdout is not None:
            try:
                proc.stdout.close()
            except (OSError, ValueError):
                pass
        if not t_err.is_alive() and proc.stderr is not None:
            try:
                proc.stderr.close()
            except (OSError, ValueError):
                pass
        if proc.stdin is not None:
            try:
                proc.stdin.close()
            except (OSError, ValueError):
                pass


def _has_masked_ancestor(rel_posix: str, top_dir_keys: set[str]) -> bool:
    parts = [p for p in rel_posix.split("/") if p]
    for idx in range(1, len(parts)):
        if "/".join(parts[:idx]).casefold() in top_dir_keys:
            return True
    return False


def _docker_workspace_mounts(root: Path) -> list[str]:
    """Compute read-only overlay masks for diagnostics/unit tests ONLY (`A5a-P1-2`):
    NEVER bind-mounts host `root` (`root:/workspace` is strictly forbidden; live execution uses `_staged_docker_workspace`)!
    """
    from workbench import hooks, provenance

    root = Path(root).resolve()
    mounts = ["--tmpfs", "/workspace/.sciauto:ro,size=64k"]
    # Case-insensitively mount all existing `raw` and `data/raw` directories read-only inside container
    seen_ro: set[str] = set()
    try:
        for child in root.iterdir():
            if child.is_dir() and child.name.lower() == "raw":
                rel = child.name
                seen_ro.add(rel)
                mounts.extend(["-v", f"{child}:/workspace/{rel}:ro"])
            elif child.is_dir() and child.name.lower() == "data":
                for sub in child.iterdir():
                    if sub.is_dir() and sub.name.lower() == "raw":
                        rel = f"{child.name}/{sub.name}"
                        seen_ro.add(rel)
                        mounts.extend(["-v", f"{sub}:/workspace/{rel}:ro"])
    except OSError:
        pass
    for sub in ("raw", "data/raw"):
        p = root / sub
        if sub not in seen_ro and p.exists():
            mounts.extend(["-v", f"{p}:/workspace/{sub}:ro"])

    # Unconditionally mask `.git` (worktrees, bare repos, `.git` dirs/files) AND all existing host auto-exec persistence paths (`A2b/A5 P1`)!
    shim_dir = Path(_ensure_capability_shim_dir())
    placeholder_host = shim_dir / "blind_placeholder.txt"
    _, in_ws_git_entries, has_unparseable_git = _scan_git_exposure(root)
    if has_unparseable_git:
        raise PermissionError("容器隔离拦截：工程内检测到损坏或无法隔离的 Git 仓库引用，拒绝挂载容器目录")
    persist_files, persist_dirs = hooks._iter_persistence_paths(root)

    try:
        ledger = provenance.ProvenanceLedger(root)
        active_locks = ledger.list_blind_locks()
    except Exception as exc:
        raise PermissionError(f"无法核验工程盲法保护锁状态，拒绝挂载容器目录: {exc}") from exc

    cand_dirs: dict[str, str] = {}
    cand_files: dict[str, str] = {}

    def _queue_mask_path(rel_str: str, target_p: Path) -> None:
        clean_r = rel_str.strip("/")
        if not clean_r or not os.path.lexists(target_p):
            return
        if any(ch in clean_r for ch in (":", "\n", "\r", "\x00")):
            raise PermissionError(f"容器隔离拦截：受保护路径包含非法挂载字符 ({clean_r!r})")
        k = clean_r.casefold()
        if target_p.is_dir() and not target_p.is_symlink():
            cand_dirs.setdefault(k, clean_r)
        else:
            cand_files.setdefault(k, clean_r)

    for gp in in_ws_git_entries:
        if os.path.lexists(gp):
            rel_gp = hooks._rel_under_root_ci_safe(Path(hooks._strip_win32_extended_prefix(str(gp.resolve()))), root)
            if rel_gp:
                _queue_mask_path("/".join(rel_gp), gp)
    for d_rel in sorted(persist_dirs):
        _queue_mask_path(d_rel, root / d_rel)
    for fp in persist_files:
        if os.path.lexists(fp):
            _queue_mask_path(fp.relative_to(root).as_posix(), fp)
    for locked_rel in active_locks:
        clean_rel = locked_rel.strip("/")
        if clean_rel:
            if any(ch in clean_rel for ch in (":", "\n", "\r", "\x00")):
                raise PermissionError(f"盲法保护锁拦截：锁定路径包含非法容器挂载字符 ({clean_rel!r})")
            _queue_mask_path(clean_rel, root / clean_rel)

    top_dir_keys: set[str] = set()
    for d_key in sorted(cand_dirs, key=lambda k: (k.count("/"), k)):
        d_rel = cand_dirs[d_key]
        if _has_masked_ancestor(d_rel, top_dir_keys):
            continue
        top_dir_keys.add(d_key)
        mounts.extend(["--tmpfs", f"/workspace/{d_rel}:ro,size=1k"])

    for f_key in sorted(cand_files, key=lambda k: (k.count("/"), k)):
        f_rel = cand_files[f_key]
        if f_key in top_dir_keys or _has_masked_ancestor(f_rel, top_dir_keys):
            continue
        mounts.extend(["-v", f"{placeholder_host}:/workspace/{f_rel}:ro"])
    return mounts

