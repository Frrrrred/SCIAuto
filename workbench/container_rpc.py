"""HMAC-authenticated internal container RPC client (`workbench/container_rpc.py`).

Connects `sciauto-web` to air-gapped sidecar containers (`sciauto-science-runner`,
`sciauto-typesetter`, and `sciauto-paper-mcp`) over the internal Docker bridge network
without ever mounting `/var/run/docker.sock` inside the workbench container.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
import urllib.request

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
DEFAULT_SECRET_FILE = "/run/sciauto-ipc/rpc.secret"


def resolve_shared_secret(secret_file: Path | str | None = None) -> str:
    env_val = os.environ.get("SCIAUTO_INTERNAL_RPC_SECRET", "").strip()
    if env_val:
        return env_val
    path_str = str(secret_file or os.environ.get("SCIAUTO_INTERNAL_RPC_SECRET_FILE") or DEFAULT_SECRET_FILE)
    cand = Path(path_str)
    if cand.is_file():
        return cand.read_text(encoding="utf-8").strip()
    return ""


def check_service_health(base_url: str, timeout: float = 3.0) -> dict:
    url = str(base_url or "").rstrip("/") + "/healthz"
    req = urllib.request.Request(url, method="GET")
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data if isinstance(data, dict) else {"ok": False, "error": "invalid_health_payload"}
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        if isinstance(exc, HTTPError):
            exc.close()
        return {"ok": False, "error": str(exc)}


def invoke_sandbox_exec(
    base_url: str,
    *,
    secret: str | None = None,
    kind: str,
    project_rel: str,
    code: str = "",
    path: str = "",
    argv: list[str] | None = None,
    timeout_sec: int = 60,
    document: dict | None = None,
) -> dict:
    resolved_secret = secret if secret is not None else resolve_shared_secret()
    route = "/exec/snapshot" if kind in {"benchmark_case","bound_typst"} else "/exec"
    url = str(base_url or "").rstrip("/") + route
    body_obj: dict[str, object] = {
        "kind": kind,
        "project_rel": project_rel,
        "code": code,
        "path": path,
        "timeout_sec": int(timeout_sec),
    }
    if document is not None:
        body_obj["document"] = document
    if argv is not None:
        body_obj["argv"] = list(argv)
    payload = json.dumps(
        body_obj,
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "X-SCIAuto-Internal-Secret": str(resolved_secret or ""),
        },
    )
    try:
        with _NO_PROXY_OPENER.open(req, timeout=max(5.0, float(timeout_sec) + 5.0)) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return body if isinstance(body, dict) else {"ok": False, "exitCode": 1, "stderr": "Invalid JSON response"}
    except HTTPError as exc:
        with exc:
            if exc.code in (401, 403):
                raise PermissionError(f"Container sandbox RPC rejected secret (HTTP {exc.code})") from exc
            raw = exc.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                return {**parsed, "ok": False, "httpStatus": exc.code}
            return {"ok": False, "exitCode": 1, "stdout": "", "stderr": raw or str(exc), "httpStatus": exc.code}
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        return {"ok": False, "exitCode": 1, "stdout": "", "stderr": f"Sandbox RPC unreachable: {exc}",
                "effectUnknown": isinstance(getattr(exc, "reason", exc), (TimeoutError, OSError))}


def can_use_project_sandbox(project_root: Path | str, *, is_typeset: bool = False) -> bool:
    """Return True when the air-gapped sidecar RPC endpoint + secret + workspace mapping are ready."""
    rpc_url = os.environ.get("SCIAUTO_TYPESETTER_RPC_URL" if is_typeset else "SCIAUTO_SCIENCE_RPC_URL", "").strip()
    if not rpc_url or not resolve_shared_secret():
        return False
    try:
        projects_base = Path(os.environ.get("SCIAUTO_PROJECTS_ROOT", "/data/projects")).resolve()
        proj_resolved = Path(project_root).resolve()
        return proj_resolved.is_relative_to(projects_base) and proj_resolved != projects_base
    except OSError:
        return False


def try_project_sandbox_exec(
    project_root: Path | str,
    *,
    kind: str,
    code: str = "",
    path: str = "",
    argv: list[str] | None = None,
    timeout_sec: int = 60,
    document: dict | None = None,
    prefer_typesetter: bool = False,
) -> dict | None:
    """Delegate execution to `sciauto-science-runner` or `sciauto-typesetter` when configured."""
    is_typeset = prefer_typesetter or kind.startswith("typeset")
    rpc_url = os.environ.get("SCIAUTO_TYPESETTER_RPC_URL" if is_typeset else "SCIAUTO_SCIENCE_RPC_URL", "").strip()
    if not rpc_url:
        return None
    projects_base = Path(os.environ.get("SCIAUTO_PROJECTS_ROOT", "/data/projects")).resolve()
    proj_resolved = Path(project_root).resolve()
    if not proj_resolved.is_relative_to(projects_base) or proj_resolved == projects_base:
        return None
    rel_posix = proj_resolved.relative_to(projects_base).as_posix()
    secret = resolve_shared_secret()
    if not secret:
        return None
    return invoke_sandbox_exec(
        rpc_url,
        secret=secret,
        kind=kind,
        project_rel=rel_posix,
        code=code,
        path=path,
        argv=argv,
        timeout_sec=timeout_sec,
        **({"document":document} if document is not None else {}),
    )
