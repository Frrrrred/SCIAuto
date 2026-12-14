"""Preflight Scientific Runtime & Sidecar Capability Matrix (`workbench/capability_matrix.py`)."""
from __future__ import annotations

import importlib.util
import sqlite3
import sys

from . import runtime_paths


def inspect_capability_matrix() -> dict:
    binaries = {}
    for cmd in ("python", "node", "git", "tectonic", "typst", "Rscript", "docker"):
        found = runtime_paths.find_tool(cmd)
        binaries[cmd] = {"available": bool(found), "located": bool(found)}

    py_libs = {}
    for mod_name in ("numpy", "scipy", "pandas", "matplotlib", "pypdf", "onnxruntime"):
        py_libs[mod_name] = importlib.util.find_spec(mod_name) is not None

    fts5_ok = False
    try:
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE VIRTUAL TABLE _t USING fts5(body)")
            fts5_ok = True
    except sqlite3.Error:
        fts5_ok = False

    return {
        "ok": True,
        "pythonVersion": sys.version.split()[0],
        "sqliteVersion": sqlite3.sqlite_version,
        "sqliteFts5": fts5_ok,
        "binaries": binaries,
        "pythonModules": py_libs,
    }
