"""Preflight Scientific Runtime & Sidecar Capability Matrix (`workbench/capability_matrix.py`)."""
from __future__ import annotations

from contextlib import closing
import importlib.util
import json
import os
import subprocess
import statistics
import re
import sqlite3
import sys

from . import runtime_paths

_MODULES = ("numpy", "scipy", "pandas", "matplotlib", "pypdf", "onnxruntime",
            "sklearn", "sympy", "pyreadstat", "typst")
_DETAILS = {"ready": "就绪", "offline": "离线", "legacy": "需要更新容器后复检",
            "unauthorized": "容器授权失败，请重新配置", "wrong_role": "服务与配置不符"}
_ROLES = {"science-runner": "science", "typesetter": "typesetter", "paper-mcp": "sciauto-research-mcp"}


def _sample(raw):
    if raw.get("mean") == 4 and raw.get("stdev") == 2:
        return {"mean":4, "stdev":2}
    return None


def _host_report(python):
    if not python or not os.path.isfile(python):
        return {}
    if os.path.normcase(python) == os.path.normcase(sys.executable):
        values = (2, 4, 6)
        return dict(version=sys.version.split()[0], mean=statistics.mean(values), stdev=statistics.stdev(values),
                    **{m: importlib.util.find_spec(m) is not None for m in _MODULES})
    source = (
        "import sys,json,statistics,importlib.util; values=(2,4,6); "
        "report=dict(version=sys.version.split()[0],mean=statistics.mean(values),stdev=statistics.stdev(values)); "
        f"report.update({{m:importlib.util.find_spec(m) is not None for m in {_MODULES!r}}}); "
        "print(json.dumps(report))"
    )
    try:
        result = subprocess.run([python, "-I", "-B", "-c", source], capture_output=True, text=True,
                                timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        raw = json.loads(result.stdout) if result.returncode == 0 else {}
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def _module_checks(reported):
    """Omitted or malformed observations must remain distinct from confirmed absence."""
    if not isinstance(reported, dict):
        return {}
    return {key: reported[key] for key in ("numpy","scipy","pandas","matplotlib","pyreadstat")
            if type(reported.get(key)) is bool}


def science_capabilities(python):
    if python["ok"] is not True:
        return dict(sample="failed",modules={})
    return dict(sample="verified" if python.get("sample") else "unverified",
                modules=_module_checks(python.get("moduleChecks")))


def _sandbox_python(science):
    ok = science.get("ok") is True and science.get("capabilities", {}).get("python") is True
    modules = science.get("pythonModules", {}) if ok else {}
    return dict(ok=ok, version=science.get("pythonVersion") if ok else None,
                moduleChecks=science.get("moduleChecks",{}) if ok else {},
                modules={m: modules.get(m) is True for m in _MODULES}, sample=science.get("sample") if ok else None)


def python_report(science=None):
    """The doctor, lab and tools must describe the interpreter that will run the job."""
    if science is not None:
        return _sandbox_python(science)
    python = runtime_paths.locate_science_python()
    raw = _host_report(python)
    version = str(raw.get("version") or "")
    valid = re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){2}",version)
    sample = _sample(raw)
    ok = bool(valid and tuple(map(int,version.split("."))) >= (3,11,0) and sample)
    return dict(ok=ok, version=version if valid else None, path=python, sample=sample, moduleChecks=_module_checks(raw),
                modules={m:raw.get(m) is True for m in _MODULES})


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
    result = _service_result(name, "ready", capabilities=capabilities, pythonModules=present,
                             moduleChecks=_module_checks(modules))
    if isinstance(response.get("sample"),dict) and capabilities["python"]:
        result["sample"] = _sample(response["sample"])
        if result["sample"] is None:
            capabilities["python"] = False
    result.update(_verified_versions(response, capabilities))
    return result


def _verified_versions(response, capabilities):
    versions = {}
    for key, binary in (("rVersion", "Rscript"), ("pythonVersion", "python")):
        version = response.get(key)
        if capabilities.get(binary) and isinstance(version, str) and re.fullmatch(r"[0-9]{1,3}(\.[0-9]{1,3}){2}", version):
            versions[key] = version
    return versions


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

    _, services = diagnostic_runtime()
    reports = inspect_services(services)
    science = reports.get("science-runner")
    python = python_report(science)
    typesetter = reports.get("typesetter", {})
    binaries = {}
    for cmd in ("python", "node", "git", "tectonic", "typst", "xelatex", "Rscript", "docker"):
        found = runtime_paths.find_tool(cmd)
        if cmd == "python":
            available = python["ok"]
        elif cmd == "Rscript" and science is not None:
            available = science.get("capabilities", {}).get(cmd, False)
        else:
            available = typesetter.get("capabilities", {}).get(cmd, bool(found))
        binaries[cmd] = {"available": available, "located": bool(found)}

    fts5_ok = False
    try:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE _t USING fts5(body)")
            fts5_ok = True
    except sqlite3.Error:
        fts5_ok = False

    return {
        "ok": True,
        "pythonVersion": python["version"],
        "services": reports,
        "sqliteVersion": sqlite3.sqlite_version,
        "sqliteFts5": fts5_ok,
        "binaries": binaries,
        "pythonModules": python["modules"],
    }
