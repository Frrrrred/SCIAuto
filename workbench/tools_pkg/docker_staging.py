"""Isolated staged Docker workspace & blind holdout placeholder management."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import unicodedata
from uuid import uuid4

from sciauto.contracts import DOCKER_WINDOWS_PIPE
from workbench import runtime_paths
from workbench.identity import current_sid, is_reparse_or_link

_MAX_DOCKER_STAGE_BYTES = 256 * 1024 * 1024
_MAX_DOCKER_STAGE_FILES = 10000


def _is_excluded_rel_key(rel_key: str, excluded_keys: set[str]) -> bool:
    clean_k = rel_key.strip("/")
    if clean_k in excluded_keys:
        return True
    parts = [p for p in clean_k.split("/") if p]
    for idx in range(1, len(parts)):
        if "/".join(parts[:idx]) in excluded_keys:
            return True
    return False


_DOCKER_STAGE_SKIP_DIRS = frozenset(
    {".sciauto", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", "__pycache__"}
)


def _read_regular_file_nofollow(p: Path, max_bytes: int) -> tuple[bytes, str]:
    """Open `p` with `O_RDONLY | O_NOFOLLOW`, verify `S_ISREG` via `fstat(fd)`, and stream-hash from that single fd."""
    from workbench.event_log import is_reparse_or_link

    if is_reparse_or_link(p):
        raise PermissionError(f"检测到符号链接或重解析点: {p}")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(p, flags)
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise PermissionError(f"非常规普通文件: {p}")
        if fst.st_size > max_bytes:
            raise PermissionError("容器产出文件超出安全容量上限")
        chunks: list[bytes] = []
        h = hashlib.sha256()
        total = 0
        while True:
            buf = os.read(fd, 1024 * 1024)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise PermissionError("容器产出文件读取期间超出安全容量上限")
            h.update(buf)
            chunks.append(buf)
    finally:
        os.close(fd)
    if is_reparse_or_link(p):
        raise PermissionError(f"文件读取期间变为符号链接或重解析点: {p}")
    return b"".join(chunks), h.hexdigest()


def _probe_fs_case_insensitive(dir_p: Path) -> bool:
    """Probe whether `dir_p` resides on a case-insensitive filesystem (True on standard NTFS/APFS, False on ext4/xfs)."""
    name = dir_p.name
    swapped = name.swapcase()
    if swapped != name and dir_p.parent != dir_p:
        alt = dir_p.parent / swapped
        try:
            return os.path.lexists(alt) and os.path.samefile(dir_p, alt)
        except OSError:
            return False
    return os.name == "nt" or sys.platform == "darwin"


def _stage_fs_key(rel_posix: str, *, is_ci: bool) -> str:
    """1-to-1 single-codepoint casefold key (+ D145 NFD->casefold->NFC on Darwin/APFS) when `is_ci=True` (`A5b P1`)!"""
    if not is_ci:
        return rel_posix
    base_rel = unicodedata.normalize("NFD", rel_posix) if sys.platform == "darwin" else rel_posix
    out_segs: list[str] = []
    for seg in base_rel.split("/"):
        if not seg:
            continue
        s_trim = seg.rstrip(". ") if os.name == "nt" else seg
        folded_seg = "".join(fc if len(fc := ch.casefold()) == 1 else ch.lower() for ch in s_trim)
        out_segs.append(unicodedata.normalize("NFC", folded_seg) if sys.platform == "darwin" else folded_seg)
    return "/".join(out_segs)


_DIRECT_RAW_MOUNT_THRESHOLD = 16 * 1024 * 1024


def _raw_dirs_exceed_threshold(root_p: Path, threshold: int = _DIRECT_RAW_MOUNT_THRESHOLD) -> bool:
    """Return True only when raw/ or data/raw exceeds `threshold` so small raw fixtures remain temp-staged."""
    from workbench.event_log import is_reparse_or_link

    accum = 0
    for sub in ("raw", "data/raw"):
        cand = root_p / sub
        if not cand.is_dir() or is_reparse_or_link(cand):
            continue
        stack = [cand]
        while stack:
            cur = stack.pop()
            if is_reparse_or_link(cur):
                continue
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if is_reparse_or_link(Path(entry.path)):
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            accum += entry.stat(follow_symlinks=False).st_size
                            if accum > threshold:
                                return True
            except OSError:
                return False
    return False


def _staged_docker_workspace(root: Path, *, ctx=None, scoped_target_rel: str | None = None, progress=None):
    """Air-gapped staging directory for Docker execution (`A2b P1`, `A5a P1-1` & `A5b P1-1`):
    NEVER bind-mounts `root` into the container! Uses `0o700`/`0o600` owner-only private staging on POSIX
    (paired with `--user uid:gid`), `os.lstat(p).st_nlink` on Windows to exclude hardlink aliases to protected inodes,
    single-fd `O_NOFOLLOW` verification on sync-back, authorization-scoped pre-existing file write gating, and 2-phase atomic writes.
    """
    from contextlib import contextmanager
    import tempfile

    from workbench import hooks, provenance
    from workbench.event_log import is_reparse_or_link

    @contextmanager
    def _ctx():
        root_p = Path(root).resolve()
        host_is_ci = _probe_fs_case_insensitive(root_p)
        scoped_canon_rel = resolve_workspace_path(root_p, scoped_target_rel)[1] if scoped_target_rel else None
        _, in_ws_git_entries, has_unparseable_git = _scan_git_exposure(root_p)
        if has_unparseable_git:
            raise PermissionError("容器隔离拦截：工程内检测到损坏或无法隔离的 Git 仓库引用，拒绝准备容器暂存目录")
        try:
            active_locks = provenance.ProvenanceLedger(root_p).list_blind_locks()
        except Exception as exc:
            raise PermissionError(f"无法核验工程盲法保护锁状态，拒绝准备容器暂存目录: {exc}") from exc

        git_skip_set = {Path(hooks._strip_win32_extended_prefix(str(gp.resolve()))) for gp in in_ws_git_entries}
        excluded_rel_keys: set[str] = {".sciauto", *hooks.VCS_METADATA_DIRS}
        for gp in git_skip_set:
            rel_gp = hooks._rel_under_root_ci_safe(gp, root_p)
            if rel_gp:
                excluded_rel_keys.add(provenance._match_key(_d145_fold("/".join(rel_gp))).strip("/"))
        for lk_r in active_locks:
            excluded_rel_keys.add(provenance._match_key(_d145_fold(lk_r)).strip("/"))
        for sk_d in _DOCKER_STAGE_SKIP_DIRS:
            excluded_rel_keys.add(provenance._match_key(_d145_fold(sk_d)).strip("/"))

        stage_base_dir = None
        if os.name != "nt":
            priv_base = Path.home() / ".cache" / "sciauto-dstage"
            priv_base.mkdir(parents=True, exist_ok=True)
            os.chmod(priv_base, 0o700)
            stage_base_dir = str(priv_base)

        with tempfile.TemporaryDirectory(
            prefix="sciauto-dstage-", dir=stage_base_dir, ignore_cleanup_errors=True
        ) as stage_parent_str:
            stage_parent = Path(stage_parent_str)
            if os.name == "nt":
                # Docker Desktop may own new bind-mount outputs. Preserve access for this user on descendants.
                icacls = Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe"
                subprocess.run(
                    [str(icacls), str(stage_parent), "/grant", f"*{current_sid()}:(OI)(CI)(M)"],
                    check=True, capture_output=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                os.chmod(stage_parent, 0o700)
            stage_ws = stage_parent / "ws"
            stage_ws.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                os.chmod(stage_ws, 0o700)
            staged_raw_digests: dict[str, str] = {}
            host_raw_stat: dict[str, tuple[Path, int, int, str]] = {}
            staged_ord_digests: dict[str, tuple[str, str]] = {}
            direct_ro_raw = (not bool(active_locks)) and _raw_dirs_exceed_threshold(root_p)
            total_bytes = 0
            total_files = 0
            stack = [root_p]
            while stack:
                cur = stack.pop()
                if is_reparse_or_link(cur):
                    continue
                try:
                    with os.scandir(cur) as it:
                        entries = sorted(it, key=lambda e: e.name)
                except OSError as exc:
                    raise PermissionError(f"容器暂存扫描工程目录失败: {exc}") from exc
                dirs_next: list[Path] = []
                for entry in entries:
                    p = Path(entry.path)
                    rel_parts = p.relative_to(root_p).parts
                    rparts = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in rel_parts]
                    rel_posix = "/".join(rel_parts)
                    rkey = provenance._match_key(unicodedata.normalize("NFC", rel_posix))
                    fs_key = _stage_fs_key(rel_posix, is_ci=host_is_ci)
                    if is_reparse_or_link(p):
                        excluded_rel_keys.add(rkey)
                        continue
                    if (
                        rparts[0] == ".sciauto"
                        or any(s in hooks.VCS_METADATA_DIRS for s in rparts)
                        or p in git_skip_set
                        or (entry.is_dir(follow_symlinks=False) and _is_git_object_dir(p))
                        or _is_blind_locked_nfc_nfd(rel_posix, active_locks)
                        or hooks._matches_persistence_rparts(rparts)
                        or hooks._is_host_exec_persistence_rel(rel_posix, root_p)
                    ):
                        excluded_rel_keys.add(rkey)
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if rparts[-1] in _DOCKER_STAGE_SKIP_DIRS:
                            excluded_rel_keys.add(rkey)
                            continue
                        dirs_next.append(p)
                    elif entry.is_file(follow_symlinks=False):
                        # A5a-P1-A & P2-2/P2-3: MUST use `os.lstat(p)` on Windows, and exclude ALL `st_nlink > 1` hardlinked files!
                        st_in = os.lstat(p)
                        if st_in.st_nlink > 1:
                            excluded_rel_keys.add(rkey)
                            continue
                        sz = st_in.st_size
                        is_raw_file = hooks._is_raw_protected_rel(rel_posix, root_p)
                        if is_raw_file and direct_ro_raw and rparts[0] in ("raw", "data"):
                            if fs_key in host_raw_stat or fs_key in staged_ord_digests:
                                raise PermissionError(f"工程内存在仅大小写不同的同名路径冲突 (`{rel_posix}`)，拒绝执行容器暂存")
                            raw_sha = hooks._sha256_file(p) if sz <= 64 * 1024 * 1024 else ""
                            host_raw_stat[fs_key] = (p, sz, st_in.st_mtime_ns, raw_sha)
                            continue
                        total_files += 1
                        total_bytes += sz
                        if total_files > _MAX_DOCKER_STAGE_FILES or total_bytes > _MAX_DOCKER_STAGE_BYTES:
                            raise PermissionError("工程可暂存文件总量超出容器隔离暂存上限 (256 MiB / 10000 文件)，按失败关闭策略拒绝执行")
                        if fs_key in staged_raw_digests or fs_key in staged_ord_digests or fs_key in host_raw_stat:
                            raise PermissionError(f"工程内存在仅大小写不同的同名路径冲突 (`{rel_posix}`)，拒绝执行容器暂存")
                        dst_p = stage_ws / rel_posix
                        dst_p.parent.mkdir(parents=True, exist_ok=True)
                        if os.name != "nt":
                            os.chmod(dst_p.parent, 0o700)
                        shutil.copyfile(p, dst_p)
                        if os.name != "nt":
                            os.chmod(dst_p, 0o600)
                        f_sha = hooks._sha256_file(dst_p)
                        if is_raw_file:
                            staged_raw_digests[fs_key] = f_sha
                        else:
                            staged_ord_digests[fs_key] = (rel_posix, f_sha)
                stack.extend(reversed(dirs_next))

            if progress:
                progress.attach(stage_ws)
            stage_mounts = ["-v", f"{stage_ws}:/workspace"]
            for raw_sub in ("raw", "data/raw"):
                host_raw_dir = root_p / raw_sub
                if direct_ro_raw and host_raw_dir.is_dir() and not is_reparse_or_link(host_raw_dir):
                    (stage_ws / raw_sub).mkdir(parents=True, exist_ok=True)
                    stage_mounts.extend(["-v", f"{host_raw_dir}:/workspace/{raw_sub}:ro"])
                else:
                    sr = stage_ws / raw_sub
                    if sr.is_dir():
                        stage_mounts.extend(["-v", f"{sr}:/workspace/{raw_sub}:ro"])

            def _sync_verified_stage_outputs(*, progress=None, only_checkpoint=False) -> list[tuple[str, Path, bool, bytes, bytes]]:
                after_raw: dict[str, str] = {}
                after_ord: dict[str, tuple[str, Path, bytes, str]] = {}
                out_files = 0
                out_bytes = 0
                s_stack = [stage_ws]
                while s_stack:
                    scur = s_stack.pop()
                    if is_reparse_or_link(scur):
                        raise PermissionError("确定性科研钩子回滚拦截（host_exec_persistence_immutable）：暂存工作目录被替换为符号链接或重解析点，拒绝同步。")
                    with os.scandir(scur) as sit:
                        sentries = sorted(sit, key=lambda e: e.name)
                    s_dirs: list[Path] = []
                    for se in sentries:
                        sp = Path(se.path)
                        s_parts = sp.relative_to(stage_ws).parts
                        s_rparts = [_d145_fold(s).rstrip(". ") for s in s_parts]
                        s_rel = "/".join(s_parts)
                        skey = provenance._match_key(_d145_fold(s_rel))
                        s_fs_key = _stage_fs_key(s_rel, is_ci=host_is_ci)
                        if is_reparse_or_link(sp):
                            raise PermissionError(
                                f"确定性科研钩子回滚拦截（host_exec_persistence_immutable）：容器输出包含符号链接或重解析点 `{s_rel}`，已拒绝同步。"
                            )
                        if hooks._is_control_plane_protected_rel(s_rel, root_p):
                            raise PermissionError(
                                f"确定性科研钩子回滚拦截（control_plane_immutable）：容器尝试写入控制面路径 `{s_rel}`，已拒绝同步。"
                            )
                        if se.is_dir(follow_symlinks=False) and s_rparts[-1] == "__pycache__":
                            with os.scandir(sp) as pyc_it:
                                for pyc_e in pyc_it:
                                    pyc_cf = pyc_e.name.casefold()
                                    if is_reparse_or_link(Path(pyc_e.path)) or pyc_cf.startswith(("conftest.", "sitecustomize.", "usercustomize.", "__editable__")):
                                        raise PermissionError(
                                            f"确定性科研钩子回滚拦截（host_exec_persistence_immutable）：容器尝试植入 pytest 缓存 `{s_rel}/{pyc_e.name}`，已拒绝同步。"
                                        )
                            continue
                        if (
                            any(s in hooks.VCS_METADATA_DIRS for s in s_rparts)
                            or (se.is_dir(follow_symlinks=False) and _is_git_object_dir(sp))
                            or _is_excluded_rel_key(skey, excluded_rel_keys)
                            or hooks._matches_persistence_rparts(s_rparts)
                            or hooks._is_host_exec_persistence_rel(s_rel, root_p)
                        ):
                            raise PermissionError(
                                f"确定性科研钩子回滚拦截（host_exec_persistence_immutable）：容器尝试写入宿主持久化或受隔离路径 `{s_rel}`，已丢弃暂存副本并拒绝同步。"
                            )
                        if _is_blind_locked_nfc_nfd(s_rel, active_locks):
                            raise PermissionError(f"盲法保护锁拦截：容器尝试写入未揭盲锁定路径 `{s_rel}`，已拒绝同步。")
                        if se.is_dir(follow_symlinks=False):
                            s_dirs.append(sp)
                        elif se.is_file(follow_symlinks=False):
                            out_files += 1
                            if out_files > _MAX_DOCKER_STAGE_FILES:
                                raise PermissionError("容器产出文件数量超出安全上限 (10000 文件)，已丢弃暂存副本并拒绝同步。")
                            raw_data, cur_sha = _read_regular_file_nofollow(sp, _MAX_DOCKER_STAGE_BYTES - out_bytes)
                            out_bytes += len(raw_data)
                            if hooks._is_raw_protected_rel(s_rel, root_p):
                                after_raw[s_fs_key] = cur_sha
                            else:
                                if s_fs_key in after_ord:
                                    raise PermissionError(f"容器输出包含仅大小写不同的同名文件冲突 (`{s_rel}`)，已拒绝同步。")
                                prev_entry = staged_ord_digests.get(s_fs_key)
                                if prev_entry is not None and prev_entry[1] == cur_sha:
                                    after_ord[s_fs_key] = (s_rel, sp, b"", cur_sha)
                                else:
                                    after_ord[s_fs_key] = (s_rel, sp, raw_data, cur_sha)
                        else:
                            raise PermissionError(
                                f"确定性科研钩子回滚拦截（host_exec_persistence_immutable）：容器产生非常规特殊文件 `{s_rel}`，已拒绝同步。"
                            )
                    s_stack.extend(reversed(s_dirs))

                if _is_git_object_dir(stage_ws):
                    raise PermissionError(
                        "确定性科研钩子回滚拦截（host_exec_persistence_immutable）：容器尝试在工作区根目录伪造裸 Git 仓库结构，已丢弃暂存副本并拒绝采信。"
                    )
                if after_raw != staged_raw_digests:
                    raise PermissionError(
                        "确定性科研钩子回滚拦截（raw_data_immutable）：检测到容器尝试修改、大小写覆写或删除原始数据目录文件，已丢弃暂存副本并拒绝采信。"
                    )
                for _rk, (hp, exp_sz, exp_mt, exp_sha) in host_raw_stat.items():
                    try:
                        cur_st = os.lstat(hp)
                    except OSError as exc:
                        raise PermissionError("确定性科研钩子回滚拦截（raw_data_immutable）：宿主原始数据文件缺失或不可读，拒绝同步。") from exc
                    if cur_st.st_size != exp_sz or (exp_sha and hooks._sha256_file(hp) != exp_sha) or (not exp_sha and cur_st.st_mtime_ns != exp_mt):
                        raise PermissionError("确定性科研钩子回滚拦截（raw_data_immutable）：宿主原始数据目录文件发生漂移，拒绝同步。")

                # Phase 1: Pure validation & write-plan construction BEFORE touching a single byte on `root_p` (`A2b P1`, `A5a/A5b P1`)!
                # Note: `allow_delete` is intentionally False for pre-existing host files so `rm -rf /workspace/*` inside a container
                # can NEVER wipe host workspace files!
                planned_writes: list[tuple[str, Path, bool, bytes, bytes]] = []
                if progress:
                    progress.check_inputs(root_p)
                for s_fs_key, (new_rel, _src_p, raw_data, new_sha) in after_ord.items():
                    if only_checkpoint and new_rel != progress.relative:
                        continue
                    prev = staged_ord_digests.get(s_fs_key)
                    if prev is not None and new_rel != prev[0]:
                        # Verify OS-kernel truth on untouched `root_p` before redirecting `new_rel -> prev[0]` (`A5b-P1-1`)!
                        cand_new_host = root_p / new_rel
                        cand_prev_host = root_p / prev[0]
                        try:
                            is_same_host_file = os.path.lexists(cand_new_host) and os.path.samefile(cand_new_host, cand_prev_host)
                        except OSError:
                            is_same_host_file = False
                        if not is_same_host_file:
                            prev = None
                    if prev is not None and prev[1] == new_sha:
                        continue
                    if progress and new_rel == progress.relative:
                        if progress.verify(raw_data) <= progress.sequence():
                            raise ValueError("容器断点未前进，已保留工程原文件。")
                    elif progress and prev is not None:
                        raise PermissionError(f"断点模式拒绝覆盖已有文件：{new_rel}。请使用新的输出路径。")
                    dest_rel = prev[0] if prev is not None else new_rel
                    dest_p, canon_rel = resolve_workspace_path(root_p, dest_rel)
                    canon_key = provenance._match_key(unicodedata.normalize("NFC", canon_rel))
                    if (
                        hooks._is_raw_protected_rel(canon_rel, root_p)
                        or hooks._is_control_plane_protected_rel(canon_rel, root_p)
                        or hooks._is_host_exec_persistence_rel(canon_rel, root_p)
                        or _is_excluded_rel_key(canon_key, excluded_rel_keys)
                        or _is_blind_locked_nfc_nfd(canon_rel, active_locks)
                    ):
                        raise PermissionError(
                            f"确定性科研钩子回滚拦截（host_exec_persistence_immutable）：解析后目标路径 `{canon_rel}` 属于受保护或暂存排除范围，已拒绝同步。"
                        )
                    alias_guard = hooks._aliases_protected_inode(canon_rel, root_p)
                    if alias_guard:
                        raise PermissionError(
                            f"确定性科研钩子回滚拦截（{alias_guard}）：目标路径 `{canon_rel}` 关联受保护 inode，拒绝同步。"
                        )
                    existed_now = os.path.lexists(dest_p)
                    if prev is None and existed_now:
                        # Invariant (`A2b P1` & `A5a P1-1`): an unstaged file MUST NEVER overwrite an existing host entry!
                        raise PermissionError(
                            f"确定性科研钩子回滚拦截（host_exec_persistence_immutable）：未暂存路径 `{canon_rel}` 在宿主已存在，严禁覆写。"
                        )
                    if existed_now:
                        _check_not_reparse(dest_p)
                        if not dest_p.is_file():
                            raise PermissionError(f"目标路径 `{canon_rel}` 在宿主上为非普通文件目录，拒绝覆写。")
                        if ctx is not None:
                            active_ids = {str(ctx.job_id or "")} if getattr(ctx, "job_id", None) else set()
                            is_owned = bool(active_ids) and provenance.ProvenanceLedger(root_p).is_session_owned(canon_rel, active_ids)
                            if not is_owned:
                                eff_mode = str(getattr(ctx, "_last_eff_static_mode", None) or getattr(ctx, "static_mode", "project") or "project")
                                has_ticket = bool(getattr(ctx, "_last_has_approved_ticket", False))
                                c_src = str(getattr(ctx, "consent_source", "none") or "none")
                                if eff_mode == "project" and not has_ticket and c_src != "human_named":
                                    raise PermissionError(
                                        f"工程默认免确认模式下严禁容器静默覆写非本会话新建的既有宿主文件 `{canon_rel}`，请先经人工点名确认。"
                                    )
                                if scoped_canon_rel and eff_mode != "allow" and _stage_fs_key(canon_rel, is_ci=host_is_ci) != _stage_fs_key(scoped_canon_rel, is_ci=host_is_ci):
                                    named_s = set(getattr(ctx, "named_targets", ()) or ()) if c_src == "human_named" else set()
                                    if "sciauto_notebook_cell" not in named_s and canon_rel not in named_s:
                                        raise PermissionError(
                                            f"点名文件作用域拦截：Notebook 容器仅获准修改 `{scoped_target_rel}`，严禁跨文件覆写既有宿主文件 `{canon_rel}`。"
                                        )
                        before_b = dest_p.read_bytes()
                        if prev is not None and hashlib.sha256(before_b).hexdigest() != prev[1]:
                            raise PermissionError(f"容器运行期间宿主文件 `{canon_rel}` 已被外部并发修改，拒绝覆盖并发改动。")
                    else:
                        before_b = b""
                    planned_writes.append((canon_rel, dest_p, existed_now, before_b, raw_data))

                # Phase 2: Atomic commit with full rollback on any OS failure!
                committed_rollbacks: list[tuple[Path, bool, bytes]] = []
                try:
                    for canon_rel, dest_p, existed_now, before_b, after_b in planned_writes:
                        dest_p.parent.mkdir(parents=True, exist_ok=True)
                        _check_not_reparse(dest_p.parent)
                        if os.path.lexists(dest_p):
                            _check_not_reparse(dest_p)
                        tmp_out = dest_p.with_name(f".sciauto-dsync-{uuid4().hex[:8]}.tmp")
                        try:
                            tmp_out.write_bytes(after_b)
                            tmp_out.replace(dest_p)
                        except BaseException:
                            tmp_out.unlink(missing_ok=True)
                            raise
                        committed_rollbacks.append((dest_p, existed_now, before_b))
                    checked_dirs: set[Path] = {root_p}
                    for dp, _, _ in committed_rollbacks:
                        for anc in dp.parents:
                            if anc == root_p or root_p in anc.parents:
                                checked_dirs.add(anc)
                            if anc == root_p:
                                break
                    if any(_is_git_object_dir(cd) for cd in checked_dirs if cd.is_dir()):
                        raise PermissionError(
                            "确定性科研钩子回滚拦截（host_exec_persistence_immutable）：同步后检测到裸 Git 仓库结构，已原子回滚并拒绝采信。"
                        )
                except BaseException:
                    for rb_dest, rb_existed, rb_before in reversed(committed_rollbacks):
                        try:
                            if not rb_existed:
                                rb_dest.unlink(missing_ok=True)
                            else:
                                rb_tmp = rb_dest.with_name(f".sciauto-drb-{uuid4().hex[:8]}.tmp")
                                rb_tmp.write_bytes(rb_before)
                                rb_tmp.replace(rb_dest)
                        except OSError:
                            pass
                    raise
                return planned_writes

            yield stage_mounts, _sync_verified_stage_outputs

    return _ctx()


def _local_docker_env(environment):
    env = dict(environment)
    env.pop("DOCKER_CONTEXT", None)
    env["DOCKER_HOST"] = DOCKER_WINDOWS_PIPE if os.name == "nt" else "unix:///var/run/docker.sock"
    return env


def _kill_docker_container(cname: str) -> None:
    try:
        subprocess.run(
            [runtime_paths.docker_command(), "rm", "-f", cname],
            env=_local_docker_env(os.environ),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _assert_docker_container_gone(cname: str) -> None:
    """Fail-closed container destruction check (`A2b P2-1`, `A5a P2`, `A5b P2-1`):
    ONLY succeeds when `docker inspect` explicitly confirms `No such object` / `No such container`.
    """
    try:
        cp = subprocess.run(
            [runtime_paths.docker_command(), "inspect", "--format", "{{.State.Running}}", cname],
            env=_local_docker_env(os.environ),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        raise PermissionError(f"无法确认容器 `{cname}` 已完全终止销毁 ({exc})，按失败关闭策略拒绝同步暂存目录") from exc
    if cp.returncode == 0:
        raise PermissionError(f"容器 `{cname}` 仍未移除 (running={cp.stdout.strip()})，按失败关闭策略拒绝同步暂存目录")
    err_low = (cp.stderr or "").lower()
    if "no such object" not in err_low and "no such container" not in err_low:
        raise PermissionError(
            f"容器销毁核验返回非预期错误 (rc={cp.returncode}: {(cp.stderr or '').strip()[:160]})，按失败关闭策略拒绝同步暂存目录"
        )


def _run_staged_docker_exec(
    root: Path,
    cname: str,
    image: str,
    inner_argv: list[str],
    guard,
    timeout_sec: int,
    *,
    ctx=None,
    stdin_bytes: bytes | None = None,
    allowed_slurm_job_ids: tuple[str, ...] = (),
    scoped_target_rel: str | None = None,
    progress=None,
):
    from workbench import execution_policy, provenance
    from workbench.program_staging import StageProgress

    control = execution_policy.directory(root)
    guard = execution_policy.live_guard(control, execution_policy.generation(control), guard)
    monitor = StageProgress(progress, control, cname, guard) if progress else None
    docker_user = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "65534:65534"
    with _staged_docker_workspace(root, ctx=ctx, scoped_target_rel=scoped_target_rel,
                                  progress=monitor) as (stage_mounts, sync_fn):
        docker_cmd = [
            "docker",
            "run",
            "--rm",
            "--name",
            cname,
            "--pull",
            "never",
            *(["-i"] if stdin_bytes is not None else []),
            "--cap-drop",
            "ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit",
            "256",
            "--memory",
            "2g",
            "--user",
            docker_user,
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=128m",
            *stage_mounts,
            "-w",
            "/workspace",
            image,
            *inner_argv,
        ]
        marker = execution_policy.staged_registration(control, cname)
        marker.touch(exist_ok=False)
        timeout = None
        try:
            rc, stdout, stderr = _run_guarded_process(
                docker_cmd,
                root,
                monitor or guard,
                timeout_sec,
                staged_container=True,
                stdin_bytes=stdin_bytes,
                allowed_slurm_job_ids=allowed_slurm_job_ids,
            )
        except TimeoutError as exc:
            if not progress:
                raise
            rc, timeout = -1, exc
        finally:
            if monitor:
                monitor.close()
            try:
                _kill_docker_container(cname)
                _assert_docker_container_gone(cname)
            except BaseException:
                marker.replace(execution_policy.staged_registration(control, cname, "unconfirmed-"))
                raise
            marker.unlink()
        guard()
        synced_changes = sync_fn(progress=progress, only_checkpoint=rc != 0) if progress else sync_fn()
        if ctx is not None and synced_changes:
            try:
                led = provenance.ProvenanceLedger(root) if getattr(ctx, "job_id", None) else None
                for canon_rel, dest_p, existed_before, before_b, after_b in synced_changes:
                    _record_file_change(
                        ctx, canon_rel, dest_p, before_b, after_b, existed_before=existed_before
                    )
                    if not existed_before and led is not None and ctx.job_id:
                        led.record_session_creation(
                            canon_rel, run_id=str(ctx.job_id), sha256=hashlib.sha256(after_b).hexdigest()
                        )
            except BaseException:
                for _, rb_dest, rb_existed, rb_before, _ in reversed(synced_changes):
                    try:
                        if not rb_existed:
                            rb_dest.unlink(missing_ok=True)
                        else:
                            rb_tmp = rb_dest.with_name(f".sciauto-drb-{uuid4().hex[:8]}.tmp")
                            rb_tmp.write_bytes(rb_before)
                            rb_tmp.replace(rb_dest)
                    except OSError:
                        pass
                raise
        if timeout is not None:
            raise timeout
        return rc, stdout, stderr


def _guard_blind_placeholders(root: Path):
    """Snapshot and restore blind-locked placeholder files across shared-volume sidecar RPC calls."""
    from workbench import provenance

    led = provenance.ProvenanceLedger(root)
    locks = led.list_blind_locks()
    snaps: list[tuple[Path, bytes]] = []
    for rel in locks:
        p = root / rel
        if p.is_file() and not is_reparse_or_link(p):
            snaps.append((p, p.read_bytes()))
    return snaps


def _restore_blind_placeholders(snaps: list[tuple[Path, bytes]]) -> None:
    for p, raw_b in snaps:
        try:
            if not p.is_file() or is_reparse_or_link(p) or p.read_bytes() != raw_b:
                if is_reparse_or_link(p):
                    p.unlink(missing_ok=True)
                p.write_bytes(raw_b)
        except OSError:
            pass

