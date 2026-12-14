"""Preflight Scientific Runtime & Sidecar Capability Matrix (`workbench/capability_matrix.py`)."""
from __future__ import annotations

import importlib.util
import re
import sqlite3
import sys

from . import runtime_paths

_MODULES = ("numpy", "scipy", "pandas", "matplotlib", "pypdf", "onnxruntime",
            "sklearn", "sympy", "pyreadstat", "typst")
_DETAILS = {"ready": "就绪", "offline": "离线", "legacy": "需要更新容器后复检",
            "unauthorized": "容器授权失败，请重新配置", "wrong_role": "服务与配置不符"}
_ROLES = {"science-runner": "science", "typesetter": "typesetter", "paper-mcp": "sciauto-research-mcp"}


def _service_result(name, state, **extra):
    return {"id": name, "label": name, "ok": state == "ready", "state": state,
            "detail": _DETAILS[state], **extra}


def _tool_report(name, response):
    if response.get("role") != _ROLES[name]:
        return _service_result(name, "wrong_role")
    tools = response.get("tools")
    if not isinstance(tools, dict) or type(tools.get("python")) is not bool:
        return _service_result(name, "legacy")
    keys = ("python", "Rscript") if name == "science-runner" else ("python", "xelatex", "typst", "tectonic")
    capabilities = {k: tools.get(k) is True for k in keys}
    modules = response.get("pythonModules")
    present = {k: modules.get(k) is True for k in _MODULES} if isinstance(modules, dict) else {}
    result = _service_result(name, "ready", capabilities=capabilities, pythonModules=present)
    for key, binary in (("rVersion", "Rscript"), ("pythonVersion", "python")):
        version = response.get(key)
        if capabilities.get(binary) and isinstance(version, str) and re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){2}", version):
            result[key] = version
    return result


def _observe(name, url):
    from . import container_rpc

    paper = name == "paper-mcp"
    if paper:
        url = url.rstrip("/").removesuffix("/mcp")
    health = container_rpc.check_service_health(url, timeout=2.0)
    if not isinstance(health, dict) or health.get("ok") is not True:
        return _service_result(name, "offline")
    if health.get("service" if paper else "role") != _ROLES[name]:
        return _service_result(name, "wrong_role")
    probe = container_rpc.check_paper_tools if paper else container_rpc.check_sandbox_capabilities
    reply = probe(url)
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        reason = reply.get("state") if isinstance(reply, dict) else None
        return _service_result(name, reason if reason in ("legacy", "unauthorized") else "offline")
    if paper:
        count = reply.get("toolCount")
        if type(count) is not int or count < 1:
            return _service_result(name, "offline")
        return _service_result(name, "ready", toolCount=count)
    return _tool_report(name, reply)


def inspect_services(services) -> dict:
    """Share sanitized, executor-specific checks across the doctor, lab and tool matrix."""
    result = {}
    for name, url in services:
        try:
            result[name] = _observe(name, url)
        except (ValueError, OSError):
            result[name] = _service_result(name, "offline")
    return result


def inspect_capability_matrix() -> dict:
    from .process_monitor import diagnostic_runtime

    mode, services = diagnostic_runtime()
    reports = inspect_services(services) if mode else {}
    science = reports.get("science-runner", {})
    typesetter = reports.get("typesetter", {})
    binaries = {}
    for cmd in ("python", "node", "git", "tectonic", "typst", "xelatex", "Rscript", "docker"):
        found = runtime_paths.find_tool(cmd)
        executor = science if cmd in ("python", "Rscript") else typesetter
        present = executor.get("capabilities", {}).get(cmd)
        available = bool(found) if present is None else present
        binaries[cmd] = {"available": available, "located": bool(found)}

    py_libs = science.get("pythonModules") or {k: importlib.util.find_spec(k) is not None for k in _MODULES}

    fts5_ok = False
    try:
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE VIRTUAL TABLE _t USING fts5(body)")
            fts5_ok = True
    except sqlite3.Error:
        fts5_ok = False

    return {
        "ok": True,
        "pythonVersion": science.get("pythonVersion", sys.version.split()[0]),
        "services": reports,
        "sqliteVersion": sqlite3.sqlite_version,
        "sqliteFts5": fts5_ok,
        "binaries": binaries,
        "pythonModules": py_libs,
    }
