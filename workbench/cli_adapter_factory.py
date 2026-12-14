"""Clean-Room MIT `CLIAdapterFactory` (`workbench/cli_adapter_factory.py`).

Inspired by `HKUDS/CLI-Anything` (Apache-2.0; clean-room MIT implementation):
1. Inspects Python modules via AST (`FunctionDef`, `AsyncFunctionDef`, `ClassDef` public methods,
   `argparse.add_argument`, `click.option`, `typer.Option`) and optional `--help` output.
2. Synthesizes deterministic JSON-first MCP/Agent Tool Schemas plus a runnable `--dry-run` CLI wrapper
   under `.sciauto/cli_wrappers/<stem>_cli.py` (`host_control_write_scope`).
3. Provides `verify_artifact_substance` checking magic bytes & non-empty payload (never trusting `exit 0` alone!).
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import re

from sciauto import fs_atomic
from workbench import agent_tools
from workbench.event_log import host_control_write_scope, record_host_file_digest

_ANNOTATION_MAP = {
    "int": "integer",
    "float": "number",
    "bool": "boolean",
    "str": "string",
    "list": "array",
    "dict": "object",
}


def _ast_type_to_json_type(ann: ast.AST | None, default_node: ast.AST | None) -> str:
    if ann is not None and hasattr(ast, "unparse"):
        raw_t = ast.unparse(ann).split("[", 1)[0].strip().lower()
        for k, jt in _ANNOTATION_MAP.items():
            if raw_t == k or raw_t.endswith(f".{k}"):
                return jt
    if isinstance(default_node, ast.Constant):
        if isinstance(default_node.value, bool):
            return "boolean"
        if isinstance(default_node.value, int):
            return "integer"
        if isinstance(default_node.value, float):
            return "number"
    return "string"


def _schema_from_callable(qual_name: str, fn: ast.FunctionDef | ast.AsyncFunctionDef, *, is_method: bool = False) -> dict:
    args_list = list(fn.args.args)
    if is_method and args_list and args_list[0].arg in ("self", "cls"):
        args_list = args_list[1:]
    defaults = list(fn.args.defaults)
    pad = len(args_list) - len(defaults)
    aligned_defaults = [None] * pad + defaults

    props: dict[str, dict] = {}
    required: list[str] = []
    for arg_node, def_node in zip(args_list, aligned_defaults):
        jtype = _ast_type_to_json_type(arg_node.annotation, def_node)
        prop_spec: dict = {"type": jtype}
        if isinstance(def_node, ast.Constant) and isinstance(def_node.value, (bool, int, float, str)):
            prop_spec["default"] = def_node.value
        else:
            required.append(arg_node.arg)
        props[arg_node.arg] = prop_spec

    doc = (ast.get_docstring(fn) or f"Invoke {qual_name}").strip().splitlines()[0][:240]
    safe_tool = "cli_" + re.sub(r"[^a-z0-9_]+", "_", qual_name.lower()).strip("_")[:56]
    return {
        "name": safe_tool,
        "qualName": qual_name,
        "isAsync": isinstance(fn, ast.AsyncFunctionDef),
        "description": doc,
        "input_schema": {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
    }


def _schemas_from_cli_decorators_and_argparse(tree: ast.Module, stem: str) -> list[dict]:
    props: dict[str, dict] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and hasattr(ast, "unparse"):
            fn_txt = ast.unparse(node.func)
            if fn_txt.endswith("add_argument") and node.args:
                first_s = node.args[0].value if isinstance(node.args[0], ast.Constant) else ""
                opt_name = re.sub(r"^-+", "", str(first_s)).replace("-", "_")
                if opt_name:
                    props[opt_name] = {"type": "string"}
            elif ("option" in fn_txt.lower() or "argument" in fn_txt.lower()) and node.args:
                first_s = node.args[0].value if isinstance(node.args[0], ast.Constant) else ""
                if isinstance(first_s, str) and first_s.startswith("-"):
                    opt_name = re.sub(r"^-+", "", first_s).replace("-", "_")
                    if opt_name:
                        props[opt_name] = {"type": "string"}
    if not props:
        return []
    return [
        {
            "name": f"cli_{re.sub(r'[^a-z0-9_]+', '_', stem.lower())}_main",
            "qualName": f"{stem}.__cli__",
            "isAsync": False,
            "description": f"CLI flag wrapper extracted from {stem}",
            "input_schema": {"type": "object", "properties": props, "required": [], "additionalProperties": True},
        }
    ]


def verify_artifact_substance(path: str | Path) -> dict:
    p = Path(path)
    if not p.is_file():
        return {"ok": False, "exists": False, "reason": "file_missing"}
    raw = p.read_bytes()
    if len(raw) == 0:
        return {"ok": False, "exists": True, "bytes": 0, "reason": "zero_byte_file"}
    ext = p.suffix.lower()
    if ext == ".pdf" and not raw.startswith(b"%PDF-"):
        return {"ok": False, "exists": True, "bytes": len(raw), "reason": "invalid_pdf_magic"}
    if ext == ".png" and not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return {"ok": False, "exists": True, "bytes": len(raw), "reason": "invalid_png_magic"}
    if ext == ".json":
        try:
            json.loads(raw.decode("utf-8"))
        except ValueError:
            return {"ok": False, "exists": True, "bytes": len(raw), "reason": "invalid_json"}
    return {
        "ok": True,
        "exists": True,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def build_cli_adapter_bundle(workspace_path: str | Path, *, source_path: str) -> dict:
    ws = Path(workspace_path).resolve()
    src_file, rel_posix = agent_tools.resolve_workspace_path(ws, source_path)
    if not src_file.is_file():
        raise FileNotFoundError(f"未找到待封装脚本: {rel_posix}")
    code = src_file.read_text(encoding="utf-8", errors="replace")
    from .bound_cli import TYPST
    typed = src_file.suffix.lower()==TYPST["sourceExtension"]
    tree = ast.Module(body=[],type_ignores=[]) if typed else ast.parse(code)

    schemas: list[dict] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            schemas.append(_schema_from_callable(node.name, node, is_method=False))
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            for m in node.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith("_"):
                    schemas.append(_schema_from_callable(f"{node.name}.{m.name}", m, is_method=True))
    schemas.extend(_schemas_from_cli_decorators_and_argparse(tree, src_file.stem))

    digest=hashlib.sha256(src_file.read_bytes()).hexdigest()
    identity=hashlib.sha256((rel_posix+"\\0"+digest).encode()).hexdigest()[:20]
    wrapper_rel = f".sciauto/cli_wrappers/{src_file.stem}_{identity}_cli.py"
    wrapper_dest = ws / wrapper_rel
    wrapper_code = (
        "#!/usr/bin/env python3\n"
        "\"\"\"Auto-generated SCIAuto JSON-first CLI wrapper with --dry-run support.\"\"\"\n"
        "import argparse, json, sys\n"
        f"SCHEMAS = {schemas!r}\n"
        "def main():\n"
        "    p = argparse.ArgumentParser()\n"
        "    p.add_argument('--list-schemas', action='store_true')\n"
        "    p.add_argument('--dry-run', action='store_true')\n"
        "    p.add_argument('--tool', type=str, default='')\n"
        "    p.add_argument('--args', type=str, default='{}')\n"
        "    ns = p.parse_args()\n"
        "    if ns.list_schemas:\n"
        "        print(json.dumps({'ok': True, 'schemas': SCHEMAS}, ensure_ascii=False))\n"
        "        return 0\n"
        "    if ns.dry_run:\n"
        "        print(json.dumps({'ok': True, 'dryRun': True, 'tool': ns.tool, 'args': json.loads(ns.args)}, ensure_ascii=False))\n"
        "        return 0\n"
        "    print(json.dumps({'ok': False, 'status': 'unbound', 'tool': ns.tool}, ensure_ascii=False))\n"
        "    return 1\n"
        "if __name__ == '__main__':\n"
        "    raise SystemExit(main())\n"
    ).encode("utf-8")

    if typed:
        schemas=[TYPST]
        wrapper_code=("from workbench.bound_cli import main\n"
                      f"if __name__ == '__main__': raise SystemExit(main(binding={(rel_posix,digest)!r}))\n").encode()

    def _rec(dest: Path, raw: bytes) -> None:
        record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)

    with host_control_write_scope(wrapper_dest):
        fs_atomic.atomic_write_bytes(wrapper_dest, wrapper_code)
        _rec(wrapper_dest, wrapper_code)

    return {
        "ok": True,
        "sourcePath": rel_posix,
        "wrapperPath": wrapper_rel,
        "toolCount": len(schemas),
        "toolSchemas": schemas,
    }
