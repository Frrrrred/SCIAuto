"""Host execution persistence filename, IDE, conda, and `.pth` rules."""
from __future__ import annotations

import ast
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import unicodedata

from workbench.event_log import _ctrl_key, is_reparse_or_link

_HOST_EXEC_PERSIST_FILES = frozenset(
    {
        ".envrc",
        ".bashrc",
        ".bash_profile",
        ".zshrc",
        ".profile",
        ".gitmodules",
        ".gitattributes",
        ".rprofile",
        ".renviron",
        ".rdata",
        ".rda",
        ".rhistory",
        ".devcontainer.json",
        ".latexmkrc",
        "latexmkrc",
        ".yarnrc.yml",
        ".yarnrc",
        ".npmrc",
        ".pnpmfile.cjs",
        ".pnpmfile.mjs",
        ".pdbrc",
        "pdbrc",
        "matplotlibrc",
        ".condarc",
        "condarc",
        "conda-meta",
        "head",
        "commondir",
        "gitdir",
        "packed-refs",
        "sitecustomize.py",
        "usercustomize.py",
        "pyvenv.cfg",
        ".pre-commit-config.yaml",
        ".pre-commit-config.yml",
        "conftest.py",
    }
)
_PY_STARTUP_STDLIB_STEMS = frozenset(
    {
        "site",
        "sitecustomize",
        "usercustomize",
        "os",
        "sys",
        "codecs",
        "encodings",
        "importlib",
        "abc",
        "io",
        "stat",
        "ntpath",
        "posixpath",
        "genericpath",
        "types",
        "warnings",
        "linecache",
        "tokenize",
        "token",
        "keyword",
        "sre_compile",
        "sre_parse",
        "sre_constants",
        "re",
        "enum",
        "functools",
        "operator",
        "collections",
        "_collections_abc",
        "heapq",
        "reprlib",
        "zipimport",
        "runpy",
        "_sitebuiltins",
        "sysconfig",
        "_sysconfigdata",
    }
)
_PERSIST_WALK_SKIP_DIRS = frozenset(
    {".sciauto", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
)
_GIT_NON_EXEC_SUBDIRS = frozenset({"objects", "refs", "logs", "lfs"})
_IDEA_BENIGN_VIEW_COMPONENTS = frozenset(
    {
        "FileEditorManager",
        "ProjectView",
        "ToolWindowManager",
        "editorHistoryManager",
        "TimeTrackingManager",
        "FindInProjectRecents",
        "IdeDocumentHistory",
        "ProjectFrameBounds",
        "WindowStateProjectService",
        "RecentsManager",
        "ChangeListManager",
        "VcsManagerConfiguration",
    }
)


def _idea_workspace_exec_fingerprint(raw_bytes: bytes) -> str | None:
    """Whitelist-based canonical SHA-256 fingerprint for `.idea/workspace.xml` (`A1a-P1-2` & `A1b P1-B`):
    strips ONLY pure UI view-state components (`_IDEA_BENIGN_VIEW_COMPONENTS`) and hashes EVERYTHING else
    (`RunManager`, `PropertiesComponent`, `PyConsoleOptionsProvider`, `CompilerWorkspaceConfiguration`, etc.),
    rejecting DTD/ENTITY declarations via `xml.parsers.expat.ParserCreate()` and full-buffer check fail-closed.
    """
    import xml.etree.ElementTree as ET
    import xml.parsers.expat as expat

    if len(raw_bytes) > 8 * 1024 * 1024:
        return None
    low_all = raw_bytes.lower()
    if b"<!doctype" in low_all or b"<!entity" in low_all:
        return None
    try:
        ep = expat.ParserCreate()

        def _forbid_dtd(*_args):
            raise ValueError("DTD/ENTITY forbidden in workspace.xml")

        ep.StartDoctypeDeclHandler = _forbid_dtd
        ep.EntityDeclHandler = _forbid_dtd
        ep.Parse(raw_bytes, True)
        root_el = ET.fromstring(raw_bytes.decode("utf-8"))
    except Exception:
        return None
    if root_el.tag != "project":
        return None

    def _canon_el(el: ET.Element) -> dict:
        return {
            "t": el.tag,
            "a": sorted((str(k), str(v)) for k, v in el.attrib.items()),
            "x": (el.text or "").strip(),
            "c": [_canon_el(ch) for ch in list(el)],
        }

    captured = []
    for ch in list(root_el):
        if ch.tag != "component" or ch.attrib.get("name") not in _IDEA_BENIGN_VIEW_COMPONENTS:
            captured.append(_canon_el(ch))
        else:
            for tag_n in ("beforeRunTask", "method"):
                for node in ch.iter(tag_n):
                    captured.append(_canon_el(node))
    blob = json.dumps(captured, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


_IDEA_EMPTY_EXEC_FP = hashlib.sha256(b"[]").hexdigest()


def _is_benign_new_idea_workspace(rel: str, fp: Path, persist_dirs_pre: set[str] | None) -> bool:
    """Allow an existing `.idea/` directory to flush a benign non-executable `workspace.xml` (`[]` exec fingerprint)."""
    low = rel.lower()
    if low != ".idea/workspace.xml" and not low.endswith("/.idea/workspace.xml"):
        return False
    parent_rel = rel.rsplit("/", 1)[0]
    if persist_dirs_pre is None or parent_rel not in persist_dirs_pre:
        return False
    try:
        if is_reparse_or_link(fp) or not fp.is_file() or fp.lstat().st_nlink != 1:
            return False
        return _idea_workspace_exec_fingerprint(fp.read_bytes()) == _IDEA_EMPTY_EXEC_FP
    except OSError:
        return False


def _is_gitdir_dir(p: Path) -> bool:
    """True iff `p` is an actual gitdir root (`.git` dir, a submodule/worktree gitdir, or an in-workspace bare/separate
    gitdir carrying `HEAD` + `config`/`commondir`/`objects`/`refs`), excluding `worktrees`/`modules` (`A1b-1`).
    """
    low = p.name.rstrip(". ").lower()
    if low == ".git":
        return True
    if low in ("worktrees", "modules"):
        return False
    return os.path.lexists(p / "HEAD") and (
        os.path.lexists(p / "config")
        or os.path.lexists(p / "commondir")
        or os.path.lexists(p / "objects")
        or os.path.lexists(p / "refs")
    )


def _resolve_in_ws_gitfile_dir(root: Path) -> Path | None:
    """If `root / '.git'` is a plain gitfile (`gitdir: <target>`), return its resolved in-workspace target directory."""
    dot_git = root / ".git"
    try:
        if os.path.lexists(dot_git) and not is_reparse_or_link(dot_git) and dot_git.is_file():
            txt = dot_git.read_text(encoding="utf-8", errors="replace").strip()
            if txt.lower().startswith("gitdir:"):
                raw_t = txt[7:].strip()
                if raw_t:
                    tp = Path(raw_t)
                    res_raw = tp.resolve() if tp.is_absolute() else (root / tp).resolve()
                    res = Path(_strip_win32_extended_prefix(str(res_raw)))
                    if _rel_under_root_ci_safe(res, root) and res.is_dir():
                        return res
    except OSError:
        pass
    return None


def _is_pth_in_env_rparts(rparts: list[str] | tuple[str, ...]) -> bool:
    if not rparts or not rparts[-1].endswith(".pth"):
        return False
    if len(rparts) == 1:
        return True
    anc = [p.casefold() for p in rparts[:-1]]
    return any(
        p in ("site-packages", "dist-packages", ".venv", "venv", ".conda", ".pixi", "conda-meta")
        or p.startswith("python3")
        for p in anc
    )


def _matches_core_persistence_rparts(rparts: list[str] | tuple[str, ...]) -> bool:
    if not rparts:
        return False
    return bool(
        any(p in VCS_METADATA_DIRS or p in (".vscode", ".husky", ".idea", ".devcontainer") for p in rparts)
        or any(
            p.split(".", 1)[0] in ("sitecustomize", "usercustomize") or p.split(".", 1)[0].startswith("__editable__")
            for p in rparts
        )
        or rparts[-1] in _HOST_EXEC_PERSIST_FILES
        or rparts[-1].endswith((".code-workspace", "._pth"))
        or _is_pth_in_env_rparts(rparts)
        or bool(re.fullmatch(r"python\d{2,4}\.zip", rparts[-1]))
        or (len(rparts) >= 2 and rparts[-2] == "renv" and rparts[-1] == "activate.r")
        or (len(rparts) >= 2 and rparts[-2] == "conda-meta" and rparts[-1] in ("history", "pinned"))
        or (
            len(rparts) >= 2
            and rparts[-2] == "__pycache__"
            and rparts[-1].startswith(("conftest.", "sitecustomize.", "usercustomize.", "__editable__"))
            and rparts[-1].endswith(".pyc")
        )
        or any(
            rparts[i] == ".github" and rparts[i + 1] in ("workflows", "actions")
            for i in range(len(rparts) - 1)
        )
    )


def _matches_persistence_rparts(rparts: list[str] | tuple[str, ...]) -> bool:
    if not rparts:
        return False
    return bool(
        any(p in _HOST_EXEC_PERSIST_DIRS or p in ("node_modules",) for p in rparts)
        or _matches_core_persistence_rparts(rparts)
    )


def _matches_gitdir_tail(tail: list[str] | tuple[str, ...], *, is_dir: bool) -> bool:
    if not tail:
        return not is_dir
    if tail[0] in ("hooks", "config", "config.worktree", "commondir", "gitdir"):
        return True
    if len(tail) >= 2 and tail[0] == "info" and tail[1] in ("attributes", "exclude"):
        return True
    if tail[0] == "worktrees":
        if len(tail) == 2 and not is_dir:
            return True
        if len(tail) >= 3 and tail[2] in ("config.worktree", "commondir", "gitdir", "config"):
            return True
    if len(tail) >= 2 and tail[0] == "modules":
        if "hooks" in tail[2:]:
            return True
        if tail[-1] in ("config", "config.worktree", "commondir", "gitdir"):
            return True
        if len(tail) >= 4 and tail[-2] == "info" and tail[-1] in ("attributes", "exclude"):
            return True
    return False


def _matches_stage1b_persistence_rparts(rparts: list[str] | tuple[str, ...], *, is_dir: bool) -> bool:
    """Scoped Stage 1b persistence matcher (`A1a/A1b` & `A5b-P1-N`): freezes auto-execution hooks/configs inside
    `.git` (including `config.worktree`, `worktrees/*` & fake marker files, and `modules/**` with `/` in submodule names),
    `.hg`/`.svn`/other VCS metadata (skipping `.hg/store` & `.svn/pristine` bulk history), `.idea` (`workspace.xml`),
    and root environment/conda-meta containers while relying on `_scan_venv_exec_surface` + core matchers inside envs.
    """
    if not rparts or any(p == ".rproj.user" for p in rparts):
        return False
    git_idx = next((i for i, p in enumerate(rparts) if p == ".git"), -1)
    if git_idx >= 0:
        return _matches_gitdir_tail(rparts[git_idx + 1 :], is_dir=is_dir)
    hg_idx = next((i for i, p in enumerate(rparts) if p == ".hg"), -1)
    if hg_idx >= 0 and len(rparts) > hg_idx + 1 and rparts[hg_idx + 1] == "store":
        return False
    svn_idx = next((i for i, p in enumerate(rparts) if p == ".svn"), -1)
    if svn_idx >= 0 and len(rparts) > svn_idx + 1 and rparts[svn_idx + 1] == "pristine":
        return False
    if is_dir and rparts[-1] in (_ENV_CONTAINER_DIRS | {"conda-meta"}):
        return True
    return _matches_core_persistence_rparts(rparts)


_PTH_IMPORT_RE = re.compile(
    r"(?:^|[\s;\"'(])(?:import\s+|from\s+|__import__\s*\(\s*['\"]|import_module\s*\(\s*['\"])([A-Za-z_][A-Za-z0-9_]*)"
)


def _extract_pth_import_stems(line: str) -> set[str]:
    norm_line = unicodedata.normalize("NFC", str(line or ""))
    stems: set[str] = {unicodedata.normalize("NFC", m).rstrip(". ").casefold() for m in _PTH_IMPORT_RE.findall(norm_line)}
    try:
        tree = ast.parse(norm_line)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for al in node.names:
                    stems.add(unicodedata.normalize("NFC", al.name).split(".", 1)[0].rstrip(". ").casefold())
            elif isinstance(node, ast.ImportFrom) and node.module:
                stems.add(unicodedata.normalize("NFC", node.module).split(".", 1)[0].rstrip(". ").casefold())
            elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                fn = node.func
                fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if fn_name in ("__import__", "import_module"):
                    stems.add(unicodedata.normalize("NFC", node.args[0].value).split(".", 1)[0].rstrip(". ").casefold())
    except SyntaxError:
        pass
    return stems


def _is_py_or_conda_prefix_dir(d: Path) -> bool:
    """True iff `d` is a Python venv, Conda/Pixi prefix, or Windows Embeddable Python root (`A1a-2`)."""
    if not os.path.lexists(d) or is_reparse_or_link(d) or not d.is_dir():
        return False
    low = d.name.rstrip(". ").lower()
    if low in (".venv", "venv", ".conda"):
        return True
    cm = d / "conda-meta"
    if os.path.lexists(cm) and not is_reparse_or_link(cm) and cm.is_dir() and any(
        os.path.lexists(d / sub)
        for sub in (
            "python.exe",
            "pythonw.exe",
            "Scripts",
            "bin",
            "Lib",
            "lib",
            "lib64",
            "etc",
            "Library",
            "Library/bin",
            "condabin",
            "DLLs",
            "conda-meta/history",
            "conda-meta/pinned",
        )
    ):
        return True
    if os.path.lexists(d / "pyvenv.cfg") and any(
        os.path.lexists(d / sub) for sub in ("Scripts", "bin", "Lib", "lib", "lib64")
    ):
        return True
    has_interp = any(
        os.path.lexists(d / exe_r)
        for exe_r in ("python.exe", "pythonw.exe", "Scripts/python.exe", "bin/python", "bin/python3")
    )
    if not has_interp:
        return False
    if any(os.path.lexists(d / sub) for sub in ("Lib", "lib", "lib64")):
        return True
    try:
        with os.scandir(d) as eit:
            for ee in eit:
                elow = ee.name.rstrip(". ").lower()
                if elow.endswith("._pth") or (elow.startswith("python") and elow.endswith((".dll", ".zip"))):
                    return True
    except OSError:
        return False
    return False


def _discover_env_stdlib_and_sp(venv_dir: Path) -> tuple[list[Path], list[Path], list[Path]]:
    """Enumerate `Lib`/`lib`/`lib64` via `os.scandir` (avoiding Windows `WindowsPath('lib') == WindowsPath('Lib')`
    skip bugs!) and return `(stdlib_dirs, sp_candidates, reparse_hits)`.
    """
    stdlib_dirs: list[Path] = []
    sp_candidates: list[Path] = []
    reparse_hits: list[Path] = []
    try:
        with os.scandir(venv_dir) as vit:
            entries = sorted(vit, key=lambda x: x.name)
    except OSError:
        return stdlib_dirs, sp_candidates, reparse_hits
    for ve in entries:
        vlow = ve.name.rstrip(". ").casefold()
        if vlow not in ("lib", "lib64"):
            continue
        vp = Path(ve.path)
        if is_reparse_or_link(vp):
            reparse_hits.append(vp)
            continue
        if not ve.is_dir(follow_symlinks=False):
            continue
        stdlib_dirs.append(vp)
        try:
            with os.scandir(vp) as lit:
                l_entries = sorted(lit, key=lambda x: x.name)
        except OSError:
            continue
        for le in l_entries:
            lp = Path(le.path)
            llow = le.name.rstrip(". ").casefold()
            if llow == "site-packages":
                sp_candidates.append(lp)
            elif llow.startswith("python"):
                if is_reparse_or_link(lp):
                    reparse_hits.append(lp)
                elif le.is_dir(follow_symlinks=False):
                    stdlib_dirs.append(lp)
                    sp_candidates.append(lp / "site-packages")
    return stdlib_dirs, sp_candidates, reparse_hits


def _matches_workspace_pth_import_target(resolved: Path, root: Path) -> bool:
    """Block direct writes to in-workspace module/package/bytecode targets imported by any existing `*.pth` file (`A1a P1-2`),
    aggregating `exec_stems` & `sys.path` directories across `<env>` root `*.pth` AND all `site-packages` (including not-yet-created & APFS case-folded dirs!).
    """
    res_rel_parts = _rel_under_root_ci_safe(resolved, root)
    if not res_rel_parts:
        return False
    res_cf = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in res_rel_parts]
    stk: list[Path] = [root]
    while stk:
        cur = stk.pop()
        if is_reparse_or_link(cur):
            continue
        if cur != root and _is_py_or_conda_prefix_dir(cur):
            _, sp_dirs, _ = _discover_env_stdlib_and_sp(cur)
            pth_containers = [
                cur,
                *[sp_d for sp_d in sp_dirs if os.path.lexists(sp_d) and not is_reparse_or_link(sp_d) and sp_d.is_dir()],
            ]
            exec_stems: set[str] = {"sitecustomize", "usercustomize"}
            ext_rel_tuples: list[tuple[str, ...]] = [
                tuple(unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in (_rel_under_root_ci_safe(d, root) or ()))
                for d in pth_containers
            ]
            for pth_c in pth_containers:
                try:
                    with os.scandir(pth_c) as pit:
                        p_entries = sorted(pit, key=lambda x: x.name)
                except OSError:
                    continue
                for pe in p_entries:
                    pp = Path(pe.path)
                    if is_reparse_or_link(pp) or not pe.is_file(follow_symlinks=False) or not pe.name.rstrip(". ").casefold().endswith((".pth", "._pth")):
                        continue
                    try:
                        if pe.stat(follow_symlinks=False).st_size <= 256 * 1024:
                            for raw_ln in pp.read_text(encoding="utf-8", errors="replace").splitlines():
                                s_ln = raw_ln.strip()
                                if not s_ln or s_ln.startswith("#"):
                                    continue
                                if s_ln.startswith(("import ", "import\t")):
                                    exec_stems.update(_extract_pth_import_stems(s_ln))
                                else:
                                    raw_pth_p = Path(s_ln.replace("/", os.sep).replace("\\", os.sep))
                                    cand_raw = raw_pth_p if raw_pth_p.is_absolute() else (pth_c / raw_pth_p)
                                    c_sub = Path(_strip_win32_extended_prefix(str(cand_raw.resolve())))
                                    c_rel = _rel_under_root_ci_safe(c_sub, root)
                                    if c_rel is not None:
                                        ext_rel_tuples.append(
                                            tuple(unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in c_rel)
                                        )
                    except OSError:
                        pass
            pth_stems = exec_stems | _PY_STARTUP_STDLIB_STEMS
            for ext_cf in ext_rel_tuples:
                if len(res_cf) > len(ext_cf) and tuple(res_cf[: len(ext_cf)]) == ext_cf:
                    rp_ext = res_cf[len(ext_cf) :]
                    if rp_ext[0].split(".", 1)[0] in pth_stems:
                        return True
                    if len(rp_ext) >= 2 and rp_ext[0] == "__pycache__" and rp_ext[1].split(".", 1)[0] in pth_stems:
                        return True
        try:
            with os.scandir(cur) as dit:
                d_entries = sorted(dit, key=lambda x: x.name)
        except OSError:
            continue
        for de in d_entries:
            low_n = de.name.rstrip(". ").casefold()
            if low_n in (_PERSIST_WALK_SKIP_DIRS | VCS_METADATA_DIRS | {"node_modules", "__pycache__", "site-packages", "pkgs", "raw", ".rproj.user"}):
                continue
            dp = Path(de.path)
            if not is_reparse_or_link(dp) and de.is_dir(follow_symlinks=False):
                stk.append(dp)
    return False


def _is_host_exec_persistence_rel(rel_posix: str, workspace_path: str | Path | None = None) -> bool:
    """Hard-deny agent writes to host auto-execution persistence targets (`.git/*`, `.hg/*`, `.svn/*`, `.vscode/*`,
    `.devcontainer/*`, `.github/workflows/*`, `.conda/*`, `.pixi/*`, custom Conda/venv prefixes, `sitecustomize*`,
    `*._pth`/`*.pth`/`.pth` external stems, `__editable__*`, `.condarc`, `.envrc`, `.npmrc`, `.yarnrc.yml`, `.pdbrc`,
    `.Rprofile`, `.RData`, in-workspace bare/separate gitdirs, `conftest.py`) AND Win32 ADS/8.3/trailing-dot/device bypasses.
    """
    raw_str = str(rel_posix or "")
    if not raw_str:
        return False
    if "\x00" in raw_str or _has_win32_device_or_ads_syntax(raw_str):
        return True
    raw_segs = [s for s in raw_str.replace("\\", "/").split("/") if s and s != "."]
    for seg in raw_segs:
        if "~" in seg or seg != seg.rstrip(". "):
            return True
    cleaned_segs = [unicodedata.normalize("NFC", s).rstrip(". ").casefold() for s in raw_segs if s not in (".", "..")]
    if _matches_persistence_rparts(cleaned_segs):
        return True
    if workspace_path is not None:
        try:
            root = Path(_strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
            cand = Path(raw_str)
            res_raw = cand.resolve() if cand.is_absolute() else (root / cand).resolve()
            resolved = Path(_strip_win32_extended_prefix(str(res_raw)))
            rel_under = _rel_under_root_ci_safe(resolved, root)
            if rel_under:
                rparts = [unicodedata.normalize("NFC", p).rstrip(". ").casefold() for p in rel_under]
                if _matches_persistence_rparts(rparts):
                    return True
                # Reject writes anywhere inside an existing in-workspace bare/separate gitdir OR custom Python/Conda prefix!
                sep_gd = _resolve_in_ws_gitfile_dir(root)
                cur_a = root
                for seg_u in rel_under[:-1]:
                    cur_a = cur_a / seg_u
                    if _is_gitdir_dir(cur_a) or (sep_gd is not None and os.path.lexists(cur_a) and os.path.samefile(cur_a, sep_gd)):
                        return True
                    if _is_py_or_conda_prefix_dir(cur_a) or (
                        os.path.lexists(cur_a / "conda-meta")
                        and not is_reparse_or_link(cur_a / "conda-meta")
                        and (cur_a / "conda-meta").is_dir()
                    ):
                        return True
                if _matches_workspace_pth_import_target(resolved, root):
                    return True
        except OSError:
            return True
    return False


def _repair_dir_rwx(cur: Path, root: Path | None, repair_into: list[str] | None) -> None:
    if repair_into is None:
        return
    try:
        vp = _nt_verbatim_path(cur)
        st_c = vp.lstat()
        if (st_c.st_mode & stat.S_IRWXU) != stat.S_IRWXU:
            if root is not None and cur != root:
                rel_s = cur.relative_to(root).as_posix()
                if rel_s not in repair_into:
                    repair_into.append(rel_s)
            os.chmod(vp, (st_c.st_mode & 0o777) | stat.S_IRWXU)
    except OSError:
        pass


def _list_blind_locks_readonly(root: Path, *, strict=False) -> list[str]:
    try:
        from workbench import provenance

        with provenance._BLIND_MEM_LOCK:
            b_rules = set((provenance._INPROC_BLIND_LOCKS.get(_ctrl_key(root)) or {}).keys())
        prov_db = root / ".sciauto" / "provenance.sqlite3"
        if strict and os.path.lexists(prov_db) and (is_reparse_or_link(prov_db) or not prov_db.is_file()):
            raise PermissionError("无法核对工程盲法锁")
        if os.path.lexists(prov_db) and not is_reparse_or_link(prov_db) and prov_db.is_file():
            with closing(sqlite3.connect(prov_db.as_uri()+"?mode=ro",uri=True,timeout=2.0)) as pdb:
                pdb.execute("PRAGMA trusted_schema=OFF")
                if pdb.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='blind_locks'").fetchone():
                    b_rules.update(str(r[0]) for r in pdb.execute("SELECT path FROM blind_locks WHERE locked=1").fetchall())
        return [unicodedata.normalize("NFC", r) for r in sorted(b_rules)]
    except Exception as error:
        if strict:
            raise PermissionError("无法核对工程盲法锁") from error
        return []


def _walk_exec_pkg_tree(
    pkg_dir: Path,
    root: Path,
    found_files: list[Path],
    persist_dirs: set[str],
    *,
    strict: bool = True,
    repair_dir_perms_into: list[str] | None = None,
) -> None:
    """Recursively freeze an auto-imported package directory inside `site-packages` (e.g. `sitecustomize/` or `_distutils_hack/`)."""
    stk = [pkg_dir]
    while stk:
        d = stk.pop()
        if is_reparse_or_link(_nt_verbatim_path(d)):
            found_files.append(d)
            continue
        persist_dirs.add(d.relative_to(root).as_posix())
        _repair_dir_rwx(d, root, repair_dir_perms_into)
        try:
            with os.scandir(_nt_verbatim_path(d)) as dit:
                d_entries = sorted(dit, key=lambda x: x.name)
        except OSError as exc:
            if strict:
                raise PermissionError(f"无法枚举自动导入包目录 `{d}`: {exc}") from exc
            continue
        sub_d: list[Path] = []
        for de in d_entries:
            dp = Path(_strip_win32_extended_prefix(de.path))
            if is_reparse_or_link(_nt_verbatim_path(dp)):
                found_files.append(dp)
            elif de.is_dir(follow_symlinks=False):
                sub_d.append(dp)
            else:
                found_files.append(dp)
        stk.extend(reversed(sub_d))


