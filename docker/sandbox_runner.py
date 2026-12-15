#!/usr/bin/env python3
"""HMAC-authenticated isolated container sandbox daemon (`docker/sandbox_runner.py`).

Replaces placeholder `sleep infinity` sidecars in `docker-compose.yml` with real,
non-root, air-gapped execution daemons for:
  - `role="science"` (`sciauto-science-runner`, port 8765): isolated Python (`-I -B`) & R (`Rscript`) execution
  - `role="typesetter"` (`sciauto-typesetter`, port 8767): isolated Typst & Tectonic / XeLaTeX compilation

Security invariants:
  - Constant-time HMAC comparison on `X-SCIAuto-Internal-Secret` (`403` on mismatch).
  - Strict containment inside `workspace_root` (rejecting `..`, absolute paths, drive letters,
    symlinks/reparse points, `.sciauto`, and VCS metadata directories).
  - Scrubbed child environment (`NO_PROXY=*`, `PYTHONDONTWRITEBYTECODE=1`, `HOME=/tmp`).
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

if __package__:
    from . import project_packages
else:
    import project_packages

_FORBIDDEN_SEGMENTS = frozenset(
    {
        ".",
        "..",
        ".sciauto",
        ".git",
        ".hg",
        ".svn",
        ".jj",
        ".sl",
        ".bzr",
    }
)
_ALLOWED_SANDBOX_COMMANDS = frozenset(
    {
        "python",
        "python3",
        "rscript",
        "tectonic",
        "typst",
        "pytest",
        "xelatex",
        "pdflatex",
        "lualatex",
        "latexmk",
        "bibtex",
        "biber",
        "snakemake",
        "cmake",
        "make",
        "ruff",
        "mypy",
        "uv",
    }
)
_MAX_BODY_BYTES = 4 * 1024 * 1024
SANDBOX_EXEC_USER = "sandbox-exec"
SANDBOX_EXEC_UID = 10001
SANDBOX_EXEC_GID = 10001
WORKBENCH_OWNER_UID = 1000
WORKBENCH_OWNER_GID = 1000


def _resolve_sandbox_exec_identity() -> tuple[int, int] | None:
    """Return `(uid, gid)` (`10001, 10001`) when running as root in POSIX container with `sandbox-exec`."""
    if os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return None
    try:
        import pwd

        pw = pwd.getpwnam(SANDBOX_EXEC_USER)
        return int(pw.pw_uid), int(pw.pw_gid)
    except (ImportError, KeyError):
        return None


def _child_subprocess_ugid_kwargs() -> dict:
    ident = _resolve_sandbox_exec_identity()
    if ident is None:
        return {}
    uid, gid = ident
    return {"user": uid, "group": gid, "extra_groups": []}


def _prepare_project_for_unprivileged_exec(proj_dir: Path, ident: tuple[int, int] | None) -> None:
    """Keep `.sciauto/` private to the workbench inside the sticky project root
    while allowing `sandbox-exec` (`gid=10001`) to read/write normal project working files."""
    if ident is None or os.name == "nt":
        return
    _exec_uid, exec_gid = ident
    try:
        os.chown(proj_dir, WORKBENCH_OWNER_UID, exec_gid)
        os.chmod(proj_dir, 0o1775)
    except OSError:
        return
    for root_str, dirnames, filenames in os.walk(proj_dir, followlinks=False):
        cur_root = Path(root_str)
        if cur_root == proj_dir and ".sciauto" in dirnames:
            # The payload needs working files only. Keep ledger contents and file modes intact.
            dirnames.remove(".sciauto")
            fd = os.open(cur_root / ".sciauto", os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if os.fstat(fd).st_uid != WORKBENCH_OWNER_UID:
                    raise PermissionError("Unexpected project control owner")
                os.fchmod(fd, 0o700)
            finally:
                os.close(fd)
        for dn in dirnames:
            dp = cur_root / dn
            if dp.is_symlink():
                continue
            try:
                os.chown(dp, WORKBENCH_OWNER_UID, exec_gid)
                os.chmod(dp, 0o2775)
            except OSError:
                pass
        for fn in filenames:
            fp = cur_root / fn
            if not fp.is_symlink():
                try:
                    st_mode = fp.stat().st_mode & 0o777
                    exec_bits = 0o110 if (st_mode & 0o111) else 0
                    os.chown(fp, WORKBENCH_OWNER_UID, exec_gid)
                    os.chmod(fp, 0o664 | exec_bits)
                except OSError:
                    pass


def _normalize_project_after_exec(proj_dir: Path, ident: tuple[int, int] | None) -> None:
    """Ensure files newly created by `sandbox-exec` (`10001`) remain owned/writable by `sciauto` (`1000`)."""
    if ident is None or os.name == "nt":
        return
    exec_uid, exec_gid = ident
    for root_str, dirnames, filenames in os.walk(proj_dir, followlinks=False):
        cur_root = Path(root_str)
        rel_parts = cur_root.relative_to(proj_dir).parts if cur_root != proj_dir else ()
        if rel_parts and rel_parts[0] == ".sciauto":
            dirnames[:] = []
            continue
        for dn in dirnames:
            if cur_root == proj_dir and dn == ".sciauto":
                continue
            dp = cur_root / dn
            if not dp.is_symlink():
                try:
                    if dp.stat().st_uid == exec_uid:
                        os.chown(dp, WORKBENCH_OWNER_UID, exec_gid)
                        os.chmod(dp, 0o2775)
                except OSError:
                    pass
        for fn in filenames:
            fp = cur_root / fn
            if not fp.is_symlink():
                try:
                    st = fp.stat()
                    if st.st_uid == exec_uid:
                        exec_bits = 0o110 if (st.st_mode & 0o111) else 0
                        os.chown(fp, WORKBENCH_OWNER_UID, exec_gid)
                        os.chmod(fp, 0o664 | exec_bits)
                except OSError:
                    pass


@contextmanager
def _batch_lease(project, document):
    token = document.get("checkpointLease") if isinstance(document, dict) else None
    if token is None:
        yield {}
        return
    if not isinstance(token, str) or not re.fullmatch("[a-f0-9]{32}", token):
        raise ValueError("Invalid batch lease")
    import fcntl
    directory = os.open(project / ".sciauto-progress", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    name = ".worker-" + token
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size or info.st_nlink != 1:
                raise ValueError("Invalid batch marker")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                # A worker outliving the RPC handler must still block duplicate work.
                yield {"pass_fds": (fd,)}
            finally:
                # A completed run, ordinary failure or timeout is never an interruption.
                if os.path.samestat(info, os.stat(name, dir_fd=directory, follow_symlinks=False)):
                    os.unlink(name, dir_fd=directory)
        finally:
            os.close(fd)
    finally:
        os.close(directory)


def _run_child_subprocess(cmd: list[str], *, cwd: Path, env: dict[str, str], timeout_sec: int,
                          input_bytes: bytes | None = None, **options):
    return subprocess.run(
        cmd,
        input=input_bytes,
        cwd=cwd,
        env=env,
        capture_output=True,
        timeout=timeout_sec,
        **options,
        **_child_subprocess_ugid_kwargs(),
    )


def ensure_shared_secret(secret_file: Path | str, *, wait_seconds: float = 0.0) -> str:
    """Load or atomically initialize a >=32-char shared RPC secret (`0600` on POSIX)."""
    env_secret = os.environ.get("SCIAUTO_INTERNAL_RPC_SECRET", "").strip()
    target = Path(secret_file)
    if len(env_secret) >= 32:
        if not target.is_file():
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if os.name != "nt":
                    os.chmod(target.parent, 0o700)
                target.write_text(env_secret + "\n", encoding="utf-8")
                if os.name != "nt":
                    os.chmod(target, 0o600)
            except OSError:
                pass
        return env_secret

    deadline = time.monotonic() + max(0.0, float(wait_seconds))
    while True:
        if target.is_file():
            existing = target.read_text(encoding="utf-8").strip()
            if len(existing) >= 32:
                return existing
        if time.monotonic() >= deadline:
            break
        time.sleep(0.2)

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            try:
                os.chmod(target.parent, 0o700)
            except OSError:
                pass
        generated = secrets.token_hex(32)
        tmp_file = target.with_name(f".rpc-secret-{uuid4().hex[:8]}.tmp")
        try:
            tmp_file.write_text(generated + "\n", encoding="utf-8")
            if os.name != "nt":
                os.chmod(tmp_file, 0o600)
            if not target.is_file():
                tmp_file.replace(target)
            else:
                tmp_file.unlink(missing_ok=True)
                raced = target.read_text(encoding="utf-8").strip()
                if len(raced) >= 32:
                    return raced
        finally:
            tmp_file.unlink(missing_ok=True)
        return generated
    except OSError:
        # Read-only `/run/sciauto-ipc` mount before init finishes: return ephemeral placeholder until disk secret appears
        return secrets.token_hex(32)


def _validate_rel_segments(raw_rel: str, *, allow_empty: bool = False) -> list[str]:
    if not isinstance(raw_rel, str) or "\x00" in raw_rel or len(raw_rel) > 512:
        raise PermissionError("Invalid relative path")
    cleaned = raw_rel.replace("\\", "/").strip()
    if cleaned in ("", "."):
        if allow_empty:
            return []
        raise PermissionError("Relative path must not be empty")
    if cleaned.startswith("/") or ":" in cleaned:
        raise PermissionError("Absolute or drive-prefixed paths are forbidden")
    segs = [s for s in cleaned.split("/") if s != ""]
    if not segs or len(segs) > 24:
        raise PermissionError("Invalid path depth")
    for seg in segs:
        if seg.casefold() in _FORBIDDEN_SEGMENTS or seg != seg.rstrip(". ") or any(ord(c) < 32 for c in seg):
            raise PermissionError(f"Path segment `{seg}` rejected by sandbox containment policy")
    return segs


def _resolve_contained_dir(workspace_root: Path, project_rel: str) -> Path:
    ws_root = workspace_root.resolve()
    if not ws_root.is_dir() or ws_root.is_symlink():
        raise PermissionError("Sandbox workspace root is missing or is a symlink")
    segs = _validate_rel_segments(project_rel, allow_empty=False)
    cur = ws_root
    for seg in segs:
        cur = cur / seg
        if cur.is_symlink():
            raise PermissionError("Symlink traversal inside workspace is forbidden")
    resolved = cur.resolve()
    if not resolved.is_relative_to(ws_root) or resolved == ws_root:
        raise PermissionError("Path escapes sandbox workspace root")
    if not resolved.is_dir():
        raise FileNotFoundError(f"Project directory does not exist inside workspace: {project_rel}")
    return resolved


def _resolve_contained_file(proj_dir: Path, file_rel: str) -> Path:
    segs = _validate_rel_segments(file_rel, allow_empty=False)
    cur = proj_dir
    for seg in segs:
        cur = cur / seg
        if cur.is_symlink():
            raise PermissionError("Symlink file target is forbidden")
    resolved = cur.resolve()
    if not resolved.is_relative_to(proj_dir) or resolved == proj_dir:
        raise PermissionError("Target file escapes project directory")
    return resolved


def _scrubbed_env() -> dict[str, str]:
    keep_path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    return {
        "PATH": keep_path,
        "HOME": "/tmp",
        "XDG_CACHE_HOME": "/tmp/.cache",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "NO_PROXY": "*",
        "no_proxy": "*",
    }


def _ensure_tmp_cache_dir() -> None:
    if os.name == "nt":
        return
    cache_dir = Path("/tmp/.cache")
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(cache_dir, 0o1777)
    except OSError:
        pass


def _build_file(path, limit):
    """Never follow a compiler-created link or read a device as the sandbox supervisor."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    if path.is_symlink():
        raise ValueError("Invalid typesetter output")
    with os.fdopen(os.open(path, flags), "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:
            raise ValueError("Invalid typesetter output")
        raw = stream.read(st.st_size + 1)
        if len(raw) != st.st_size:
            raise ValueError("Typesetter output changed")
        return raw


def _run_xelatex(run, binary, source, out):
    # A unique job name also prevents TeX from picking up an obsolete .bbl in the source tree.
    job = "sciauto-" + uuid4().hex
    pdf = out / (job + ".pdf")
    cmd = [binary, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error",
           "-jobname=" + job, "-output-directory", str(out), str(source)]
    cp = run(cmd)
    if cp.returncode:
        return cp, pdf
    backend = None
    if (out / (job + ".bcf")).is_file():
        backend = "biber"
    elif any(b"\\bibdata{" in _build_file(aux, 16 << 20) for aux in out.glob("*.aux")):
        backend = "bibtex"
    if backend:
        executable = shutil.which(backend)
        if not executable:
            return subprocess.CompletedProcess(cmd, 127, b"", f"Missing bibliography tool: {backend}".encode()), pdf
        cp = run([executable, job], cwd=out)
        if cp.returncode:
            return cp, pdf
        if not (out / (job + ".bbl")).is_file():
            return subprocess.CompletedProcess(cmd, 1, b"", b"Missing bibliography output"), pdf
        cp = run(cmd)
    if not cp.returncode and (backend or b"Rerun to get" in cp.stdout):
        cp = run(cmd)
    return cp, pdf


def _typeset_result(cp, path, role, steps):
    result = dict(ok=False, exitCode=cp.returncode, stdout=cp.stdout.decode("utf-8", "replace"),
                  stderr=cp.stderr.decode("utf-8", "replace"), pdfBase64="", role=role, steps=steps)
    if cp.returncode:
        return result
    issue = re.search(r"(?im)^(?:LaTeX|Package (?:natbib|biblatex)) Warning: [^\n]*(?:undefined|multiply defined|rerun Biber)[^\n]*", result["stdout"])
    if issue:
        return {**result, "exitCode": 1, "stderr": issue[0][:500]}
    try:
        raw = _build_file(path, 128 << 20)
    except (OSError, ValueError):
        raw = b""
    if not raw.startswith(b"%PDF-") or not raw.rstrip().endswith(b"%%EOF"):
        return {**result, "exitCode": 1, "stderr": "No complete PDF from this compile"}
    return {**result, "ok": True, "pdfBase64": base64.b64encode(raw).decode("ascii")}


def _compile_document(run, source, out, is_typ):
    pdf = out / source.with_suffix(".pdf").name
    if is_typ:
        binary = shutil.which("typst")
        cmd = [binary, "compile"] if binary else [sys.executable, "-I", "-B", "-c",
            "import pathlib, sys, typst; pathlib.Path(sys.argv[2]).write_bytes(typst.compile(sys.argv[1]))"]
        return run([*cmd, str(source), str(pdf)]), pdf
    tectonic = shutil.which("tectonic")
    xelatex = shutil.which("xelatex")
    if tectonic and not (xelatex and os.environ.get("NO_PROXY", "").strip() == "*"):
        cp = run([tectonic, "-X", "compile", "--outdir", str(out), str(source)])
        if not cp.returncode or not xelatex:
            return cp, pdf
    if xelatex:
        return _run_xelatex(run, xelatex, source, out)
    return subprocess.CompletedProcess([], 127, b"", b"Neither tectonic nor xelatex is installed"), pdf


def _run_typeset(proj_dir: Path, file_rel: str, kind: str, timeout_sec: int, role: str) -> dict:
    source = _resolve_contained_file(proj_dir, file_rel)
    if not source.is_file():
        return {"ok": False, "exitCode": 2, "stdout": "", "stderr": f"Source manuscript not found: {file_rel}", "role": role}
    is_typ = kind == "typeset_typ" or (kind == "typeset" and source.suffix.lower() == ".typ")
    _ensure_tmp_cache_dir()
    env = _scrubbed_env()
    steps = []
    deadline = time.monotonic() + timeout_sec

    def run(cmd, *, cwd=source.parent):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(cmd, timeout_sec)
        steps.append(Path(cmd[0]).stem.lower())
        return _run_child_subprocess(cmd, cwd=cwd, env=env, timeout_sec=remaining)

    # Only the requesting workbench may publish a new edition to the project.
    with tempfile.TemporaryDirectory(prefix="sciauto-typeset-") as tmp:
        ident = _resolve_sandbox_exec_identity()
        if ident:
            os.chown(tmp, -1, ident[1])
            os.chmod(tmp, 0o770)
        if not is_typ:
            search = os.pathsep.join(dict.fromkeys((str(source.parent), str(proj_dir), "")))
            env.update(BIBINPUTS=search, BSTINPUTS=search, TEXINPUTS=search)
        cp, pdf = _compile_document(run, source, Path(tmp), is_typ)
        return _typeset_result(cp, pdf, role, steps)


def _snapshot_control_plane(proj_dir: Path) -> dict[str, bytes]:
    ctrl = proj_dir / ".sciauto"
    if not ctrl.is_dir():
        return {}
    snap: dict[str, bytes] = {}
    for p in sorted(ctrl.rglob("*")):
        if p.is_file() and not p.is_symlink() and p.stat().st_size <= 16 * 1024 * 1024:
            snap[p.relative_to(ctrl).as_posix()] = p.read_bytes()
    return snap


def _verify_and_restore_control_plane(proj_dir: Path, before: dict[str, bytes]) -> str | None:
    ctrl = proj_dir / ".sciauto"
    if not before and not ctrl.exists():
        return None
    after = _snapshot_control_plane(proj_dir)
    if after == before:
        return None
    # Restore `.sciauto` control plane immediately on unauthorized child tampering!
    if ctrl.exists():
        for p in sorted(ctrl.rglob("*"), reverse=True):
            if p.is_file() or p.is_symlink():
                rel = p.relative_to(ctrl).as_posix() if not p.is_symlink() else None
                if rel is None or rel not in before:
                    p.unlink(missing_ok=True)
    for rel, raw in before.items():
        dest = ctrl / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    return "Sandbox security violation: unauthorized modification of `.sciauto/` control plane rolled back"


def _bound_typst(payload, timeout):
    request = json.loads(payload["code"])
    raw = base64.b64decode(request["source"], validate=True)
    driver = Path(__file__).resolve().parent.parent / "workbench" / "manuscript_driver.py"
    child = _resolve_sandbox_exec_identity()
    if not child:
        raise RuntimeError("排版角色缺少受限执行用户")
    with tempfile.TemporaryDirectory() as tmp:
        os.chown(tmp, *child)
        def invoke(method, args):
            env = _scrubbed_env()
            env["SCIAUTO_MANUSCRIPT_WORK"] = str(Path(tmp) / method)
            body = json.dumps([method, args]).encode()
            cp = _run_child_subprocess([sys.executable, "-IB", str(driver)], cwd=Path(tmp), env=env,
                                       input_bytes=body, timeout_sec=timeout)
            if cp.returncode:
                raise ValueError("排版角色子进程退出 " + str(cp.returncode))
            value = json.loads(cp.stdout)
            if value.get("failure") or value.get("ok") is False:
                raise ValueError(value.get("failure") or value.get("error"))
            return value
        built = invoke("compile", {"kind":"typ", "source":raw.decode("utf-8-sig")})
        parsed = invoke("pages", {"data":built["pdf"], "allowScan":True})
        return dict(built, action=request["action"], sourceSha256=hashlib.sha256(raw).hexdigest(),
                    verifiedPages=len(parsed["pages"]), pdfSha256=hashlib.sha256(base64.b64decode(built["pdf"])).hexdigest(),
                    sandbox={"backend":"container","role":"manuscript_compiler","container":os.uname().nodename,
                             "image":os.environ.get("SCIAUTO_ROLE_IMAGE"),"transport":"typesetter-rpc"})


def execute_sandbox_payload(workspace_root: Path, payload: dict, default_role: str = "science") -> dict:
    kind = str(payload.get("kind") or "").strip().lower()
    project_rel = str(payload.get("project_rel") or "")
    try:
        timeout_sec = max(1, min(int(payload.get("timeout_sec") or 60), 600))
    except (ValueError, TypeError, OverflowError):
        return {"ok": False, "error": "invalid_timeout"}
    try:
        proj_dir = _resolve_contained_dir(workspace_root, project_rel)
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        return {"ok": False, "exitCode": 126, "stdout": "", "stderr": str(exc), "error": str(exc), "role": default_role}

    if kind == "project_packages":
        if default_role != "science":
            return {"ok":False,"error":"请使用计算沙箱管理依赖"}
        try:
            return project_packages.manage(proj_dir, payload.get("document"))
        except subprocess.TimeoutExpired:
            return {"ok":False,"error":"依赖安装超时，未切换项目环境。"}
        except (OSError, ValueError, RuntimeError) as exc:
            return {"ok":False,"error":str(exc)}

    if kind == "benchmark_case":
        if default_role != "science":
            return {"ok":False,"error":"需要科研角色"}
        try:
            if __package__:
                from .benchmark_case import execute
            else:
                from benchmark_case import execute
            return execute(payload["document"], _resolve_sandbox_exec_identity(), _scrubbed_env(), timeout_sec)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
            return {"ok":False,"error":str(exc)}
    if kind == "bound_typst":
        if default_role != "typesetter":
            return {"ok":False,"error":"需要排版角色"}
        try:
            return _bound_typst(payload, timeout_sec)
        except subprocess.TimeoutExpired:
            return {"ok":False,"effectUnknown":True,"error":"排版角色响应超时"}
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            return {"ok":False,"error":str(exc)}
    ident = _resolve_sandbox_exec_identity()
    _prepare_project_for_unprivileged_exec(proj_dir, ident)
    ctrl_before = _snapshot_control_plane(proj_dir)
    try:
        res = _execute_sandbox_inner(proj_dir, kind, payload, timeout_sec, default_role)
    finally:
        _normalize_project_after_exec(proj_dir, ident)
    tamper_err = _verify_and_restore_control_plane(proj_dir, ctrl_before)
    if tamper_err:
        return {
            "ok": False,
            "exitCode": 126,
            "stdout": res.get("stdout", ""),
            "stderr": f"{res.get('stderr', '')}\n{tamper_err}".strip(),
            "error": tamper_err,
            "role": default_role,
        }
    return res


def _execute_sandbox_inner(proj_dir: Path, kind: str, payload: dict, timeout_sec: int, default_role: str) -> dict:
    env = _scrubbed_env()
    argv = payload.get("argv")
    cmd = Path(str(argv[0]).strip()).stem.casefold() if kind == "command" and isinstance(argv, list) and argv else kind
    if default_role == "science" and cmd in ("r", "rscript", "python", "python3"):
        language = "r" if cmd in ("r", "rscript") else "python"
        with project_packages.runtime_snapshot(proj_dir, language) as (runtime, revision):
            python = sys.executable
            if runtime:
                if not runtime.is_dir() or (language == "python" and not (runtime / "bin/python").is_file()):
                    return {"ok": False, "error": "项目依赖版本已缺失，请检查项目包或回退。", "exitCode": 126}
                if language == "r":
                    env["R_LIBS"] = env["R_LIBS_USER"] = str(runtime)
                else:
                    python = str(runtime / "bin/python")
            result = _execute_program(proj_dir, kind, payload, timeout_sec, default_role, env, python)
            facts = dict(language=language, packageRevision=revision, projectPackages=runtime is not None)
            if language == "python" and runtime is None:
                facts["version"] = sys.version.split()[0]
            return {**result, "runtime": facts}
    return _execute_program(proj_dir, kind, payload, timeout_sec, default_role, env, sys.executable)


def _execute_program(proj_dir, kind, payload, timeout_sec, default_role, env, python):
    try:
        if kind == "python":
            code = str(payload.get("code") or "")
            if not code.strip() or len(code) > 250_000:
                return {"ok": False, "exitCode": 2, "stdout": "", "stderr": "Invalid Python code payload", "role": default_role}
            with _batch_lease(proj_dir, payload.get("document")) as options:
                cp = _run_child_subprocess(
                    [python, "-I", "-B", "-"], input_bytes=code.encode("utf-8"),
                    cwd=proj_dir, env=env, timeout_sec=timeout_sec, **options)
            return {
                "ok": cp.returncode == 0,
                "exitCode": cp.returncode,
                "stdout": cp.stdout.decode("utf-8", "replace"),
                "stderr": cp.stderr.decode("utf-8", "replace"),
                "role": default_role,
            }

        if kind == "r":
            code = str(payload.get("code") or "")
            # Keep room for the cooperative checkpoint prelude on a full-length user script.
            if not code.strip() or len(code) > 500_000 + 12_288:
                return {"ok": False, "exitCode": 2, "stdout": "", "stderr": "Invalid R code payload", "role": default_role}
            rscript = shutil.which("Rscript")
            if not rscript:
                return {"ok": False, "exitCode": 127, "stdout": "", "stderr": "Rscript not installed in sandbox", "role": default_role}
            with _batch_lease(proj_dir, payload.get("document")) as options:
                cp = _run_child_subprocess(
                    [rscript, "--no-restore-data", "--no-save", "-"], input_bytes=code.encode("utf-8"),
                    cwd=proj_dir, env=env, timeout_sec=timeout_sec, **options)
            return {
                "ok": cp.returncode == 0,
                "exitCode": cp.returncode,
                "stdout": cp.stdout.decode("utf-8", "replace"),
                "stderr": cp.stderr.decode("utf-8", "replace"),
                "role": default_role,
            }

        if kind in ("typeset", "typeset_typ", "typeset_tex"):
            return _run_typeset(proj_dir, str(payload.get("path") or ""), kind, timeout_sec, default_role)

        if kind == "command":
            raw_argv = payload.get("argv")
            if not isinstance(raw_argv, list) or not 1 <= len(raw_argv) <= 256 or not all(isinstance(x, str) and x for x in raw_argv):
                return {"ok": False, "exitCode": 2, "stdout": "", "stderr": "Invalid command argv payload", "role": default_role}
            raw_cmd = raw_argv[0].strip()
            if "/" in raw_cmd or "\\" in raw_cmd or ":" in raw_cmd or Path(raw_cmd).name != raw_cmd:
                return {"ok": False, "exitCode": 126, "stdout": "", "stderr": "Path separators in command name are forbidden", "role": default_role}
            prog = Path(raw_cmd).stem.casefold()
            if prog not in _ALLOWED_SANDBOX_COMMANDS:
                return {"ok": False, "exitCode": 126, "stdout": "", "stderr": f"Command `{raw_cmd}` not allowlisted in sandbox", "role": default_role}
            if prog in ("python", "python3"):
                exe = python
            elif prog == "rscript":
                exe = shutil.which("Rscript") or shutil.which("rscript")
            else:
                exe = shutil.which(raw_cmd) or shutil.which(prog)
            if not exe:
                return {"ok": False, "exitCode": 127, "stdout": "", "stderr": f"Executable not installed in sandbox: {raw_cmd}", "role": default_role}
            cp = _run_child_subprocess(
                [exe, *raw_argv[1:]],
                cwd=proj_dir,
                env=env,
                timeout_sec=timeout_sec,
            )
            return {
                "ok": cp.returncode == 0,
                "exitCode": cp.returncode,
                "stdout": cp.stdout.decode("utf-8", "replace"),
                "stderr": cp.stderr.decode("utf-8", "replace"),
                "role": default_role,
            }

        return {"ok": False, "exitCode": 2, "stdout": "", "stderr": f"Unsupported execution kind: {kind}", "role": default_role}
    except subprocess.TimeoutExpired:
        return {"ok": False, "exitCode": 124, "stdout": "", "stderr": f"Sandbox execution timed out after {timeout_sec}s", "role": default_role}
    except (PermissionError, ValueError, OSError) as exc:
        return {"ok": False, "exitCode": 126, "stdout": "", "stderr": str(exc), "error": str(exc), "role": default_role}


def _probe_output(argv: list[str]) -> str:
    """Use the worker identity and environment, without opening any project."""
    try:
        cp = _run_child_subprocess(argv, cwd=Path(tempfile.gettempdir()),
                                   env=_scrubbed_env(), timeout_sec=2)
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return cp.stdout.decode("utf8", "replace").strip() if cp.returncode == 0 else ""


def _sandbox_capabilities(role: str) -> dict:
    # Caller input never becomes probe code or an executable name.
    source = (
        "import importlib.util,json,statistics; values=(2,4,6); "
        "names='numpy scipy pandas matplotlib sklearn sympy pypdf pyreadstat typst onnxruntime'.split(); "
        "report={m:importlib.util.find_spec(m) is not None for m in names}; "
        "report['sample']=dict(mean=statistics.mean(values),stdev=statistics.stdev(values)); "
        "print(json.dumps(report))"
    )
    raw = _probe_output([sys.executable, "-I", "-B", "-c", source])
    try:
        modules = json.loads(raw)
    except ValueError:
        modules = {}
    if not isinstance(modules, dict):
        modules = {}
    sample = modules.pop("sample", None)
    tools = {"python": bool(modules)}
    result = {"ok": True, "role": role, "tools": tools, "pythonModules": modules,
              "pythonVersion": sys.version.split()[0]}
    if sample is not None:
        result["sample"] = sample
    if role == "science":
        exe = shutil.which("Rscript")
        version = _probe_output([exe, "--vanilla", "-e", "cat(as.character(getRversion()))"]) if exe else ""
        tools["Rscript"] = bool(re.fullmatch(r"\d+\.\d+\.\d+", version))
        if tools["Rscript"]:
            result["rVersion"] = version
    elif role == "typesetter":
        for key in ("xelatex", "tectonic", "typst"):
            exe = shutil.which(key)
            tools[key] = bool(exe and _probe_output([exe, "--version"]))
        if not shutil.which("typst") and modules.get("typst"):
            tools["typst"] = bool(_probe_output([sys.executable, "-I", "-B", "-c",
                                                 "from typst import compile; print('ok')"]))
    return result


def create_sandbox_server(
    host: str,
    port: int,
    role: str,
    workspace_root: Path | str,
    secret: str,
) -> ThreadingHTTPServer:
    ws_path = Path(workspace_root)
    ws_path.mkdir(parents=True, exist_ok=True)
    expected_secret = str(secret or "").strip()
    if len(expected_secret) < 16:
        raise ValueError("Sandbox server requires a shared secret of at least 16 characters")

    if __package__:
        from .rpc_http import RpcHandler
    else:
        from rpc_http import RpcHandler

    class SandboxHandler(RpcHandler):
        secret = expected_secret
        limits = {"/exec": _MAX_BODY_BYTES, "/exec/snapshot": 32 * 1024 * 1024, "/capabilities": 32}

        def health(self):
            ident = _resolve_sandbox_exec_identity()
            return {
                "ok": True,
                "role": role,
                "service": f"sciauto-{role}-sandbox",
                "python": sys.version.split()[0],
                "execUid": ident[0] if ident else (os.geteuid() if hasattr(os, "geteuid") else None),
            }

        def dispatch(self, payload):
            if not isinstance(payload, dict):
                return self.reject(400, "expected_object")
            if self.path == "/capabilities":
                if payload:
                    return self.reject(400, "expected_empty_object")
                return self._send_json(200, _sandbox_capabilities(role))
            if self.path == "/exec/snapshot" and payload.get("kind") not in ("benchmark_case", "bound_typst"):
                return self.reject(400, "invalid_snapshot_operation")
            result = execute_sandbox_payload(ws_path, payload, default_role=role)
            self._send_json(400 if result.get("error") == "invalid_timeout" else 200, result)

    return ThreadingHTTPServer((host, port), SandboxHandler)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("SCIAUTO_SANDBOX_BIND", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("SCIAUTO_SANDBOX_PORT", "8765")))
    parser.add_argument("--role", choices=("science", "typesetter"), default=os.environ.get("SCIAUTO_SANDBOX_ROLE", "science"))
    parser.add_argument("--workspace", default=os.environ.get("SCIAUTO_SANDBOX_WORKSPACE", "/workspace"))
    parser.add_argument("--secret-file", default=os.environ.get("SCIAUTO_INTERNAL_RPC_SECRET_FILE", "/run/sciauto-ipc/rpc.secret"))
    args = parser.parse_args(argv)

    secret = ensure_shared_secret(Path(args.secret_file), wait_seconds=10.0)
    srv = create_sandbox_server(
        host=args.host,
        port=args.port,
        role=args.role,
        workspace_root=Path(args.workspace),
        secret=secret,
    )

    def _graceful_stop(signum, frame):
        Thread_stop = srv.shutdown
        import threading

        threading.Thread(target=Thread_stop, daemon=True).start()

    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _graceful_stop)
            except ValueError:
                pass

    try:
        srv.serve_forever()
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
