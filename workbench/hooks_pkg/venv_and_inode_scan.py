"""Virtualenv executable surface scanner, reparse-safe walker, and protected inode aliasing."""
from __future__ import annotations

import os
from pathlib import Path
import unicodedata

from workbench.event_log import is_reparse_or_link


def _scan_venv_exec_surface(
    venv_dir: Path,
    root: Path,
    found_files: list[Path],
    persist_dirs: set[str],
    *,
    strict: bool = True,
    repair_dir_perms_into: list[str] | None = None,
) -> set[Path]:
    """Targeted scan of ALL Python/Conda/Pixi startup auto-execution surfaces (`A1a/A1b-P1`):
    - Root `pyvenv.cfg`, `.condarc`/`condarc`, `*._pth`/`*.pth`, `*.exe`/`*.dll`/`*.so`/`*.dylib`/`*.pyd` (`vcruntime140.dll`!),
      root `sys.prefix` startup modules/packages (`site*`, `sitecustomize*`, `usercustomize*`, `__editable__*`), and root `__pycache__`
    - Stdlib directories (`<prefix>/Lib`, `<prefix>/lib`, `<prefix>/lib*/pythonX.Y` via `os.scandir`, immune to Windows `WindowsPath`
      case-folding!): top-level files (`site.py`, `os.py`, `sitecustomize.py`, `*.pth`, etc.), `__pycache__`, and startup packages
    - `site-packages` (`*.pth` + AST comma imports + external in-workspace `.pth` `sys.path` dirs + `__editable__*` + `__pycache__`)
    - Binary/activation dirs (`Scripts`, `bin`, `condabin`, `DLLs`, `Library/bin`, `etc/conda/{activate,deactivate}.d`).
    Returns the set of already-exhaustively-scanned subtrees (`site-packages` & binary/activation dirs) so `_iter_persistence_paths`
    continues walking non-`site-packages` subtrees without ever truncating traversal on fake `conda-meta`!
    """
    seen_files: set[Path] = set(found_files)
    skip_subtrees: set[Path] = set()

    def _add_file(fp: Path) -> None:
        if fp not in seen_files:
            seen_files.add(fp)
            found_files.append(fp)

    persist_dirs.add(venv_dir.relative_to(root).as_posix())
    root_pyc = venv_dir / "__pycache__"
    if os.path.lexists(root_pyc):
        if is_reparse_or_link(root_pyc):
            _add_file(root_pyc)
        elif root_pyc.is_dir():
            persist_dirs.add(root_pyc.relative_to(root).as_posix())
            with os.scandir(root_pyc) as rpyc_it:
                for pe in sorted(rpyc_it, key=lambda x: x.name):
                    _add_file(Path(pe.path))

    stdlib_dirs, sp_candidates, rep_hits = _discover_env_stdlib_and_sp(venv_dir)
    for rh in rep_hits:
        _add_file(rh)

    # First pass (`A1a P1-2`): aggregate `exec_stems`, `extra_sp_dirs`, and `external_ws_sys_dirs` across `venv_dir` root `*.pth`
    # AND ALL `site-packages` (`Lib/site-packages`, `lib/pythonX.Y/site-packages`, `lib64/pythonX.Y/site-packages`)!
    exec_stems: set[str] = {"sitecustomize", "usercustomize"}
    valid_sp_dirs: list[Path] = []
    extra_sp_dirs: list[Path] = []
    external_ws_sys_dirs: list[Path] = []
    for sp_dir in sp_candidates:
        if not os.path.lexists(sp_dir):
            continue
        if is_reparse_or_link(sp_dir):
            _add_file(sp_dir)
            continue
        if sp_dir.is_dir():
            skip_subtrees.add(sp_dir)
            persist_dirs.add(sp_dir.relative_to(root).as_posix())
            valid_sp_dirs.append(sp_dir)

    for pth_host in [venv_dir, *valid_sp_dirs]:
        is_sp_host = pth_host != venv_dir
        host_resolved = Path(_strip_win32_extended_prefix(str(pth_host.resolve())))
        try:
            with os.scandir(pth_host) as pth_it:
                pth_entries = sorted(pth_it, key=lambda x: x.name)
        except OSError as exc:
            if strict:
                raise PermissionError(f"无法完整核对环境目录 {pth_host.relative_to(root)}") from exc
            continue
        for se in pth_entries:
            sp_item = Path(se.path)
            low_n = se.name.rstrip(". ").casefold()
            if not is_reparse_or_link(sp_item) and se.is_file(follow_symlinks=False) and low_n.endswith((".pth", "._pth")):
                _add_file(sp_item)
                try:
                    size = se.stat(follow_symlinks=False).st_size
                    if strict and size > 256 * 1024:
                        raise ValueError(f"环境依赖声明超出可核验的字节上限: {sp_item.relative_to(root)}")
                    if size <= 256 * 1024:
                        pth_txt = sp_item.read_text(encoding="utf-8", errors="replace")
                        for raw_ln in pth_txt.splitlines():
                            s_ln = raw_ln.strip()
                            if not s_ln or s_ln.startswith("#"):
                                continue
                            if s_ln.startswith(("import ", "import\t")):
                                exec_stems.update(_extract_pth_import_stems(s_ln))
                            else:
                                raw_pth_p = Path(s_ln.replace("/", os.sep).replace("\\", os.sep))
                                cand_raw = raw_pth_p if raw_pth_p.is_absolute() else (pth_host / raw_pth_p)
                                norm_cand = Path(_strip_win32_extended_prefix(os.path.normpath(str(cand_raw))))
                                if norm_cand == root or root in norm_cand.parents:
                                    bad_pth_rep = _first_reparse_between(root, norm_cand)
                                    if bad_pth_rep is not None:
                                        _add_file(bad_pth_rep)
                                # Do NOT `continue` after recording `bad_pth_rep`: ALSO scan resolved `cand_sub` inside `root` (`A1a P1-1`)!
                                cand_sub = Path(_strip_win32_extended_prefix(str(cand_raw.resolve())))
                                cand_sp_rel = _rel_under_root_ci_safe(cand_sub, host_resolved) if is_sp_host else None
                                cand_ws_rel = _rel_under_root_ci_safe(cand_sub, root)
                                if cand_sp_rel and cand_sub.is_dir():
                                    actual_sp_sub = host_resolved.joinpath(*cand_sp_rel)
                                    extra_sp_dirs.append(actual_sp_sub)
                                    cur_sp_anc = actual_sp_sub
                                    while cur_sp_anc != host_resolved and host_resolved in cur_sp_anc.parents:
                                        if _first_reparse_between(root, cur_sp_anc) is None:
                                            persist_dirs.add(cur_sp_anc.relative_to(root).as_posix())
                                        cur_sp_anc = cur_sp_anc.parent
                                elif cand_ws_rel is not None and cand_sub.is_dir():
                                    external_ws_sys_dirs.append(root.joinpath(*cand_ws_rel) if cand_ws_rel else root)
                except OSError as exc:
                    if strict:
                        raise PermissionError(f"无法完整读取环境依赖声明 {sp_item.relative_to(root)}") from exc

    with os.scandir(venv_dir) as vit:
        for ve in sorted(vit, key=lambda x: x.name):
            vp = Path(ve.path)
            vlow = unicodedata.normalize("NFC", ve.name).rstrip(". ").casefold()
            vstem = vlow.split(".", 1)[0]
            if is_reparse_or_link(vp):
                _add_file(vp)
            elif ve.is_file(follow_symlinks=False):
                if (
                    vlow in ("pyvenv.cfg", ".condarc", "condarc", "conda-meta")
                    or vlow.endswith((".exe", ".dll", ".so", ".dylib", ".pyd", ".zip", "._pth", ".pth", ".bat", ".cmd", ".ps1", ".sh"))
                    or vstem in _PY_STARTUP_STDLIB_STEMS
                    or vstem in exec_stems
                    or vstem.startswith("__editable__")
                ):
                    _add_file(vp)
            elif ve.is_dir(follow_symlinks=False) and vlow not in ("lib", "lib64", "__pycache__"):
                if vstem in exec_stems or vstem.startswith("__editable__"):
                    _walk_exec_pkg_tree(vp, root, found_files, persist_dirs, strict=strict)
                    seen_files.update(found_files)
                    skip_subtrees.add(vp)

    for std_d in stdlib_dirs:
        if is_reparse_or_link(std_d) or not std_d.is_dir():
            continue
        persist_dirs.add(std_d.relative_to(root).as_posix())
        std_is_outer_posix = unicodedata.normalize("NFC", std_d.name).rstrip(". ").casefold() in ("lib", "lib64")
        std_pyc = std_d / "__pycache__"
        if os.path.lexists(std_pyc):
            if is_reparse_or_link(std_pyc):
                _add_file(std_pyc)
            elif std_pyc.is_dir():
                persist_dirs.add(std_pyc.relative_to(root).as_posix())
                with os.scandir(std_pyc) as spyc_it:
                    for pe in sorted(spyc_it, key=lambda x: x.name):
                        _add_file(Path(pe.path))
        with os.scandir(std_d) as std_it:
            std_entries = sorted(std_it, key=lambda x: x.name)
        for se in std_entries:
            sp_item = Path(se.path)
            slow = unicodedata.normalize("NFC", se.name).rstrip(". ").casefold()
            if slow in ("site-packages", "__pycache__"):
                continue
            if is_reparse_or_link(sp_item):
                _add_file(sp_item)
            elif se.is_file(follow_symlinks=False):
                _add_file(sp_item)
            elif se.is_dir(follow_symlinks=False):
                if std_is_outer_posix and slow.startswith("python"):
                    continue
                sstem = slow.split(".", 1)[0]
                if sstem in _PY_STARTUP_STDLIB_STEMS or sstem in exec_stems or sstem.startswith("__editable__") or slow == "lib-dynload":
                    _walk_exec_pkg_tree(sp_item, root, found_files, persist_dirs, strict=strict)
                    seen_files.update(found_files)
                    skip_subtrees.add(sp_item)

    for scan_d in [*valid_sp_dirs, *extra_sp_dirs]:
        if is_reparse_or_link(scan_d) or not scan_d.is_dir():
            continue
        persist_dirs.add(scan_d.relative_to(root).as_posix())
        pyc_d = scan_d / "__pycache__"
        if os.path.lexists(pyc_d):
            if is_reparse_or_link(pyc_d):
                _add_file(pyc_d)
            elif pyc_d.is_dir():
                persist_dirs.add(pyc_d.relative_to(root).as_posix())
                with os.scandir(pyc_d) as pyc_it:
                    for pyc_e in sorted(pyc_it, key=lambda x: x.name):
                        _add_file(Path(pyc_e.path))
        with os.scandir(scan_d) as s_it:
            cur_entries = sorted(s_it, key=lambda x: x.name)
        for se in cur_entries:
            sp_item = Path(se.path)
            low_n = unicodedata.normalize("NFC", se.name).rstrip(". ").casefold()
            if low_n == "__pycache__":
                continue
            stem = low_n.split(".", 1)[0]
            if is_reparse_or_link(sp_item):
                _add_file(sp_item)
            elif low_n.endswith((".pth", "._pth")):
                _add_file(sp_item)
            elif stem in exec_stems or stem.startswith("__editable__"):
                if se.is_dir(follow_symlinks=False):
                    _walk_exec_pkg_tree(
                        sp_item, root, found_files, persist_dirs, strict=strict, repair_dir_perms_into=repair_dir_perms_into
                    )
                    seen_files.update(found_files)
                elif se.is_file(follow_symlinks=False):
                    _add_file(sp_item)

    # Also scan out-of-site-packages in-workspace `.pth`/`._pth` `sys.path` dirs (e.g. `<root>` or `<root>/src`) WITHOUT adding `ext_d` itself to `persist_dirs`!
    pth_ext_stems = exec_stems | _PY_STARTUP_STDLIB_STEMS
    for ext_d in external_ws_sys_dirs:
        bad_ext_rep = _first_reparse_between(root, ext_d)
        if bad_ext_rep is not None:
            _add_file(bad_ext_rep)
            continue
        if is_reparse_or_link(ext_d) or not ext_d.is_dir():
            continue
        _repair_dir_rwx(ext_d, root, repair_dir_perms_into)
        ext_pyc = ext_d / "__pycache__"
        if os.path.lexists(ext_pyc):
            if is_reparse_or_link(ext_pyc):
                _add_file(ext_pyc)
            elif ext_pyc.is_dir():
                _repair_dir_rwx(ext_pyc, root, repair_dir_perms_into)
                with os.scandir(ext_pyc) as epyc_it:
                    for pyc_e in sorted(epyc_it, key=lambda x: x.name):
                        if unicodedata.normalize("NFC", pyc_e.name).split(".", 1)[0].rstrip(". ").casefold() in pth_ext_stems:
                            _add_file(Path(pyc_e.path))
        with os.scandir(ext_d) as ext_it:
            for ee in sorted(ext_it, key=lambda x: x.name):
                ep_item = Path(ee.path)
                elow = unicodedata.normalize("NFC", ee.name).rstrip(". ").casefold()
                if elow in (".sciauto", "raw") or elow in VCS_METADATA_DIRS:
                    continue
                estem = elow.split(".", 1)[0]
                if estem in pth_ext_stems or estem.startswith("__editable__"):
                    if is_reparse_or_link(ep_item) or ee.is_file(follow_symlinks=False):
                        _add_file(ep_item)
                    elif ee.is_dir(follow_symlinks=False):
                        _walk_exec_pkg_tree(
                            ep_item, root, found_files, persist_dirs, strict=strict, repair_dir_perms_into=repair_dir_perms_into
                        )
                        seen_files.update(found_files)

    for rel_exec_dir in ("Scripts", "bin", "condabin", "DLLs", "Library/bin", "etc/conda/activate.d", "etc/conda/deactivate.d"):
        bd = venv_dir / rel_exec_dir
        bad_mid = _first_reparse_between(venv_dir, bd)
        if bad_mid is not None:
            _add_file(bad_mid)
            continue
        if not os.path.lexists(bd):
            continue
        if bd.is_dir():
            _walk_exec_pkg_tree(
                bd, root, found_files, persist_dirs, strict=strict, repair_dir_perms_into=repair_dir_perms_into
            )
            seen_files.update(found_files)
            skip_subtrees.add(bd)
    return skip_subtrees


def _iter_persistence_paths(
    root: Path, *, strict: bool = True, repair_dir_perms_into: list[str] | None = None
) -> tuple[list[Path], set[str]]:
    """Walk `root` WITHOUT following reparse points and return `(persist_files_or_links, persist_dir_rels)`,
    failing closed (`PermissionError`) on `os.scandir` `OSError` when `strict=True` (`A1a/A1b` & `A5a`).
    """
    from workbench import provenance

    found_files: list[Path] = []
    seen_found: set[Path] = set()
    persist_dirs: set[str] = set()
    scanned_skip_dirs: set[Path] = set()
    norm_blind_rules = _list_blind_locks_readonly(root)

    def _record_found(fp: Path) -> None:
        if fp not in seen_found:
            seen_found.add(fp)
            found_files.append(fp)

    if not os.path.lexists(root) or is_reparse_or_link(root) or not root.is_dir():
        return found_files, persist_dirs
    raw_roots = {root / "raw", root / "data" / "raw"}
    protected_ancestors = {root / "raw", root / "data", root / "data" / "raw"}
    sep_gd = _resolve_in_ws_gitfile_dir(root)
    gitdir_roots: list[Path] = [sep_gd] if sep_gd is not None else []
    stack: list[Path] = [root]
    while stack:
        cur = stack.pop()
        if is_reparse_or_link(_nt_verbatim_path(cur)):
            continue
        if cur != root and (_is_gitdir_dir(cur) or (sep_gd is not None and cur == sep_gd)) and cur not in gitdir_roots:
            gitdir_roots.append(cur)
        _repair_dir_rwx(cur, root, repair_dir_perms_into)
        try:
            with os.scandir(_nt_verbatim_path(cur)) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            if strict:
                raise PermissionError(f"无法枚举宿主持久化保护目录 `{cur}`: {exc}") from exc
            continue
        cur_is_dotgit = unicodedata.normalize("NFC", cur.name).rstrip(". ").casefold() == ".git"
        active_gd = next((gd for gd in reversed(gitdir_roots) if cur == gd or gd in cur.parents), None)
        dirs_to_visit: list[Path] = []
        for entry in entries:
            p = Path(_strip_win32_extended_prefix(entry.path))
            if p in raw_roots or p in scanned_skip_dirs:
                continue
            rel_parts = p.relative_to(root).parts
            rparts = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in rel_parts]
            rel_posix = "/".join(rel_parts)
            gd_tail = (
                [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in p.relative_to(active_gd).parts]
                if active_gd is not None
                else None
            )
            if is_reparse_or_link(_nt_verbatim_path(p)):
                low_rn = rparts[-1] if rparts else ""
                if (
                    low_rn in (".github", "renv", "etc", "__pycache__", ".rproj.user")
                    or _matches_persistence_rparts(rparts)
                    or _matches_stage1b_persistence_rparts(rparts, is_dir=False)
                    or active_gd is not None
                ):
                    _record_found(p)
                else:
                    try:
                        res_p = Path(_strip_win32_extended_prefix(str(p.resolve())))
                        res_rel_u = _rel_under_root_ci_safe(res_p, root)
                        if res_rel_u is None or not res_rel_u:
                            _record_found(p)
                        else:
                            res_nfc = unicodedata.normalize("NFC", "/".join(res_rel_u))
                            res_cf_prefix = res_nfc.rstrip("/").casefold() + "/"
                            res_rp = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in res_rel_u]
                            if (
                                res_rp[0] in (".sciauto", "raw")
                                or res_rp[:2] == ["data", "raw"]
                                or _matches_persistence_rparts(res_rp)
                                or (
                                    norm_blind_rules
                                    and (
                                        provenance._is_rel_covered_by_rules(res_nfc, norm_blind_rules)
                                        or any(rk.rstrip("/").casefold().startswith(res_cf_prefix) for rk in norm_blind_rules)
                                    )
                                )
                            ):
                                _record_found(p)
                            if res_p.is_dir() and p not in seen_found:
                                for sub_t in _walk_no_reparse(res_p, workspace_root=root, include_dirs=True):
                                    sub_parts = sub_t.relative_to(res_p).parts
                                    sub_rp = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in sub_parts]
                                    full_sub_nfc = unicodedata.normalize("NFC", "/".join([*res_rel_u, *sub_parts]))
                                    if (
                                        (sub_rp and sub_rp[0] in (".sciauto", "raw"))
                                        or sub_rp[:2] == ["data", "raw"]
                                        or _matches_persistence_rparts([*rparts, *sub_rp])
                                        or (norm_blind_rules and provenance._is_rel_covered_by_rules(full_sub_nfc, norm_blind_rules))
                                    ):
                                        _record_found(p)
                                        break
                    except OSError:
                        _record_found(p)
                continue
            if entry.is_dir(follow_symlinks=False):
                low_name = unicodedata.normalize("NFC", entry.name).rstrip(". ").casefold()
                if (low_name in _PERSIST_WALK_SKIP_DIRS or low_name == ".rproj.user") and entry.name == entry.name.rstrip(". "):
                    continue
                if cur_is_dotgit and low_name in _GIT_NON_EXEC_SUBDIRS:
                    continue
                if ".hg" in rparts[:-1] and low_name == "store":
                    continue
                if ".svn" in rparts[:-1] and low_name == "pristine":
                    continue
                if low_name == "pkgs" and any(seg in (".conda", ".pixi") for seg in rparts[:-1]):
                    continue
                if low_name == "node_modules":
                    persist_dirs.add(rel_posix)
                    nm_bin = p / ".bin"
                    if os.path.lexists(nm_bin):
                        if is_reparse_or_link(nm_bin):
                            _record_found(nm_bin)
                        elif nm_bin.is_dir():
                            _walk_exec_pkg_tree(nm_bin, root, found_files, persist_dirs, strict=strict)
                            seen_found.update(found_files)
                    continue
                p_is_gitdir = _is_gitdir_dir(p) or (sep_gd is not None and p == sep_gd)
                if p_is_gitdir and p not in gitdir_roots:
                    gitdir_roots.append(p)
                in_vcs_or_ide = any(
                    seg in VCS_METADATA_DIRS or seg in (".github", ".vscode", ".idea", ".husky", ".devcontainer")
                    for seg in rparts
                )
                if not in_vcs_or_ide and p not in protected_ancestors and _is_py_or_conda_prefix_dir(p):
                    try:
                        skip_set = _scan_venv_exec_surface(
                            p, root, found_files, persist_dirs, strict=strict, repair_dir_perms_into=repair_dir_perms_into
                        )
                        scanned_skip_dirs.update(skip_set)
                        seen_found.update(found_files)
                    except OSError as exc:
                        if strict:
                            raise PermissionError(f"无法枚举虚拟环境持久化目录 `{p}`: {exc}") from exc
                if _matches_stage1b_persistence_rparts(rparts, is_dir=True) or (
                    gd_tail is not None and _matches_gitdir_tail(gd_tail, is_dir=True)
                ):
                    persist_dirs.add(rel_posix)
                if low_name == "__pycache__" and entry.name == entry.name.rstrip(". "):
                    _repair_dir_rwx(p, root, repair_dir_perms_into)
                    try:
                        with os.scandir(p) as pyc_it:
                            for pyc_e in sorted(pyc_it, key=lambda x: x.name):
                                pyc_low = pyc_e.name.casefold()
                                if pyc_low.startswith(("conftest.", "sitecustomize.", "usercustomize.", "__editable__")) and pyc_low.endswith(".pyc"):
                                    _record_found(Path(pyc_e.path))
                    except OSError as exc:
                        if strict:
                            raise PermissionError(f"无法枚举 `__pycache__` `{p}`: {exc}") from exc
                    continue
                dirs_to_visit.append(p)
            else:
                if _matches_stage1b_persistence_rparts(rparts, is_dir=False) or (
                    gd_tail is not None and _matches_gitdir_tail(gd_tail, is_dir=False)
                ):
                    _record_found(p)
        stack.extend(reversed(dirs_to_visit))
    return found_files, persist_dirs


def _nt_win32_equiv_path(p: Path) -> Path:
    """Return the Win32 normal-path equivalent of `p` (collapsing `.`/`..` and stripping non-drive segment trailing `. `)."""
    if os.name != "nt":
        return p
    s_raw = _strip_win32_extended_prefix(str(p)).replace("/", "\\")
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
            stripped = seg.rstrip(". ")
            collapsed.append(stripped if stripped else seg)
    return Path(drv + ("\\" if has_root else "") + "\\".join(collapsed))


def _node_is_reparse_or_eacces(node_vp: Path) -> bool:
    """True if `node_vp` is a symlink/junction OR if `os.lstat` raises `PermissionError` (`EACCES` fail-closed!)."""
    try:
        os.lstat(node_vp)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return is_reparse_or_link(node_vp)


def _first_reparse_between(workspace_root: Path, target: Path) -> Path | None:
    """Inspect every path component from `workspace_root` through `target` (collapsing `..` only AFTER checking each step!) and return the first symlink/junction."""
    ws_vp = _nt_verbatim_path(workspace_root)
    if _node_is_reparse_or_eacces(ws_vp):
        return workspace_root
    ws_exists = os.path.lexists(ws_vp)
    raw_t = _strip_win32_extended_prefix(str(target))
    t_path = Path(raw_t)
    if t_path.is_absolute():
        cur = Path(t_path.anchor)
        raw_segs = [s for s in raw_t[len(t_path.anchor) :].replace("\\", "/").split("/") if s]
    else:
        cur = workspace_root
        raw_segs = [s for s in raw_t.replace("\\", "/").split("/") if s]
    steps: list[Path] = [cur]
    root_idx: int | None = 0 if cur == workspace_root else None
    if root_idx is None and ws_exists and os.path.lexists(_nt_verbatim_path(cur)) and not is_reparse_or_link(_nt_verbatim_path(cur)):
        try:
            if os.path.samefile(_nt_verbatim_path(cur), ws_vp):
                root_idx = 0
        except OSError:
            pass
    for seg in raw_segs:
        if seg == ".":
            continue
        if seg == "..":
            cur = cur.parent
        else:
            cur = cur / seg
        steps.append(cur)
        cur_vp = _nt_verbatim_path(cur)
        cur_is_rep = _node_is_reparse_or_eacces(cur_vp)
        if not cur_is_rep and (cur == workspace_root or (ws_exists and os.path.lexists(cur_vp))):
            try:
                if cur == workspace_root or os.path.samefile(cur_vp, ws_vp):
                    if root_idx is None:
                        root_idx = len(steps) - 1
            except OSError:
                pass
    check_slice = steps[root_idx + 1 :] if root_idx is not None else steps[1:]
    for node in check_slice:
        node_vp = _nt_verbatim_path(node)
        if _node_is_reparse_or_eacces(node_vp):
            return node
        if os.name == "nt":
            node_w32 = _nt_verbatim_path(_nt_win32_equiv_path(node))
            if node_w32 != node_vp and _node_is_reparse_or_eacces(node_w32):
                return _nt_win32_equiv_path(node)
    return None


def _walk_no_reparse(
    base_path: Path,
    workspace_root: Path | None = None,
    *,
    include_dirs: bool = False,
    repair_dir_perms_into: list[str] | None = None,
) -> list[Path]:
    """Recursively enumerate entries under `base_path` WITHOUT EVER traversing symlinks or Windows junctions (`0x400`)."""
    if workspace_root is not None:
        if repair_dir_perms_into is not None:
            try:
                anc_parts = base_path.relative_to(workspace_root).parts
                cur_a = workspace_root
                for seg_a in anc_parts:
                    cur_a = cur_a / seg_a
                    if os.path.lexists(_nt_verbatim_path(cur_a)) and is_reparse_or_link(_nt_verbatim_path(cur_a)):
                        break
                    _repair_dir_rwx(cur_a, workspace_root, repair_dir_perms_into)
            except ValueError:
                pass
        bad_anc = _first_reparse_between(workspace_root, base_path)
        if bad_anc is not None:
            return [bad_anc] if (bad_anc == base_path or workspace_root in bad_anc.parents) else []
    base_vp = _nt_verbatim_path(base_path)
    if not os.path.lexists(base_vp):
        return []
    if is_reparse_or_link(base_vp) or base_vp.is_file():
        return [base_path]
    found: list[Path] = []
    stack = [base_path]
    while stack:
        cur = stack.pop()
        if is_reparse_or_link(_nt_verbatim_path(cur)):
            found.append(cur)
            continue
        _repair_dir_rwx(cur, workspace_root, repair_dir_perms_into)
        with os.scandir(_nt_verbatim_path(cur)) as it:
            entries = sorted(it, key=lambda e: e.name)
        dirs_to_visit: list[Path] = []
        for entry in entries:
            p = Path(_strip_win32_extended_prefix(entry.path))
            if is_reparse_or_link(_nt_verbatim_path(p)):
                found.append(p)
            elif entry.is_dir(follow_symlinks=False):
                if include_dirs:
                    found.append(p)
                dirs_to_visit.append(p)
            else:
                found.append(p)
        stack.extend(reversed(dirs_to_visit))
    return found


def _expand_nfc_rule_targets(root: Path, rule_str: str) -> list[Path]:
    segs = [s for s in str(rule_str or "").replace("\\", "/").strip("/").split("/") if s and s != "."]
    if not segs:
        return []
    frontier: list[Path] = [root]
    for seg in segs:
        seg_k = unicodedata.normalize("NFC", seg).rstrip(". ").casefold()
        nxt: list[Path] = []
        for cur in frontier:
            if not os.path.lexists(cur) or is_reparse_or_link(cur) or not cur.is_dir():
                continue
            try:
                with os.scandir(cur) as it:
                    for ent in it:
                        if unicodedata.normalize("NFC", ent.name).rstrip(". ").casefold() == seg_k:
                            nxt.append(Path(_strip_win32_extended_prefix(ent.path)))
            except OSError:
                continue
        frontier = nxt
    return frontier


def _aliases_protected_inode(
    cand_str: str, workspace_path: str | Path | None, *, only_blind: bool = False
) -> str | None:
    """Detect hardlink, symlink, or junction pointing to a protected or blind-locked inode (`A1a P0` & `A2b P1-2`)."""
    if workspace_path is None:
        return None
    raw_s = str(cand_str or "")
    if not raw_s:
        return None
    if "\x00" in raw_s or _has_win32_device_or_ads_syntax(raw_s):
        return "blind_data_locked" if only_blind else "raw_data_immutable"
    try:
        from workbench import provenance

        root = Path(_strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
        led = provenance.ProvenanceLedger(root)
        blind_rules = led.list_blind_locks()
        norm_blind_rules = [unicodedata.normalize("NFC", r) for r in blind_rules]
        p = Path(raw_s)
        target = p if p.is_absolute() else (root / p)
        norm_target = _nt_verbatim_path(target) if os.name == "nt" else Path(os.path.normpath(str(target)))
        norm_vp = _nt_verbatim_path(norm_target)
        cand_vps: list[Path] = [norm_vp]
        if os.name == "nt":
            w32_vp = _nt_verbatim_path(_nt_win32_equiv_path(target))
            if w32_vp not in cand_vps:
                cand_vps.append(w32_vp)
        has_mid_reparse = _first_reparse_between(root, target) is not None or any(
            os.path.lexists(vp) and is_reparse_or_link(vp) for vp in cand_vps
        )
        stat_vps: list[Path] = [vp for vp in cand_vps if os.path.lexists(vp)]
        if has_mid_reparse:
            res_cands = [target]
            if os.name == "nt":
                w32_t = _nt_win32_equiv_path(target)
                if w32_t != target:
                    res_cands.append(w32_t)
            for rc_t in res_cands:
                res_p = Path(_strip_win32_extended_prefix(str(rc_t.resolve())))
                rvp = _nt_verbatim_path(res_p)
                if os.path.lexists(rvp) and rvp not in stat_vps:
                    stat_vps.append(rvp)
                res_rel_u = _rel_under_root_ci_safe(res_p, root)
                if res_rel_u is not None and norm_blind_rules:
                    res_nfc = unicodedata.normalize("NFC", "/".join(res_rel_u))
                    if provenance._is_rel_covered_by_rules(res_nfc, norm_blind_rules):
                        return "blind_data_locked"
                if not only_blind:
                    res_str = str(res_p)
                    if _is_raw_protected_rel(res_str, root):
                        return "raw_data_immutable"
                    if _is_control_plane_protected_rel(res_str, root):
                        return "control_plane_immutable"
                    if _is_host_exec_persistence_rel(res_str, root):
                        return "host_exec_persistence_immutable"
        if not stat_vps:
            return None
        max_nlink = max(vp.stat().st_nlink for vp in stat_vps)
        if max_nlink <= 1 and not has_mid_reparse:
            return None
        for b_rule in blind_rules:
            for b_cand in _expand_nfc_rule_targets(root, b_rule):
                for bfile in _walk_no_reparse(b_cand, workspace_root=root):
                    try:
                        if not is_reparse_or_link(bfile) and bfile.is_file() and any(os.path.samefile(vp, bfile) for vp in stat_vps):
                            return "blind_data_locked"
                    except OSError:
                        continue
        if only_blind:
            return None
        for guard_name, guard_dirs in (
            ("raw_data_immutable", (root / "raw", root / "data" / "raw")),
            ("control_plane_immutable", (root / ".sciauto",)),
        ):
            for gdir in guard_dirs:
                for gfile in _walk_no_reparse(gdir, workspace_root=root):
                    try:
                        if not is_reparse_or_link(gfile) and gfile.is_file() and any(os.path.samefile(vp, gfile) for vp in stat_vps):
                            return guard_name
                    except OSError:
                        continue
        p_files, _ = _iter_persistence_paths(root)
        for pfile in p_files:
            try:
                if not is_reparse_or_link(pfile) and pfile.is_file() and any(os.path.samefile(vp, pfile) for vp in stat_vps):
                    return "host_exec_persistence_immutable"
            except OSError:
                continue
    except OSError:
        return "blind_data_locked" if only_blind else "raw_data_immutable"
    return None


