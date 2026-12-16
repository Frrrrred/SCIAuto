#!/usr/bin/env python3
"""R22 static reference and registry checks. Passing does not prove a runtime path.

Reads `tools/r22_plan_manifest.json` and verifies for every plan item:
1) Target symbol genuinely exists at runtime via `importlib.import_module` + attribute resolution.
2) A named caller directly references the target or has verified declared intermediate edges, OR
   registered `agentTools` exist in core/toolpack schemas & handlers AND pass `tool_capabilities.check`.
3) Optional frontend token check looks for the literal in source, without rendering any UI.

Exits 0 iff EVERY item is `wired` (`已接线`); exits 1 otherwise.
"""
from __future__ import annotations

import argparse
import ast
import importlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT), str(REPO_ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _verify_symbol(spec: str) -> tuple[bool, str]:
    mod_name, _, attr_chain = spec.partition(":")
    if not mod_name or not attr_chain:
        return False, f"invalid symbol spec `{spec}`"
    try:
        _symbol(spec)
        return True, spec
    except Exception as exc:
        return False, f"{spec} ({type(exc).__name__}: {exc})"


def _collect_all_agent_tools() -> tuple[set[str], set[str]]:
    from workbench import agent_tools, interactive_controls, research_turn, skill_router, toolpack_router

    schema_names = {s["name"] for s in agent_tools.SCHEMAS if isinstance(s, dict) and s.get("name")}
    schema_names.update(
        {
            research_turn.READ["name"],
            research_turn.MCP["name"],
            interactive_controls.ASK_QUESTION_SCHEMA["name"],
            toolpack_router.ACTIVATE_TOOL_SCHEMA["name"],
        }
    )
    for extra in (
        getattr(skill_router, "ACTIVATE_SKILL_SCHEMA", None),
        getattr(toolpack_router, "FIND_TOOLS_SCHEMA", None),
        getattr(toolpack_router, "CALL_TOOL_SCHEMA", None),
    ):
        if isinstance(extra, dict) and extra.get("name"):
            schema_names.add(extra["name"])
    handler_names = {name for name, fn in agent_tools._HANDLERS.items() if callable(fn)}
    # Resolve built-in activation handlers without loading any user MCP bridges.
    handler_names.update(name for name in schema_names if name.startswith("sciauto_activate")
                         and callable(toolpack_router.find_optional_handler(name, modules={})))
    for pack in toolpack_router.OPTIONAL_PACKS:
        for mod_path in pack.get("modules", ()):
            mod = importlib.import_module(mod_path)
            for s in getattr(mod, "SCHEMAS", ()):
                if isinstance(s, dict) and s.get("name"):
                    schema_names.add(s["name"])
            handler_names.update(name for name, fn in getattr(mod, "HANDLERS", {}).items() if callable(fn))
    return schema_names, handler_names


_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_DEFAULT = REPO_ROOT / "tools/r22_plan_manifest.json"


def _symbol(spec):
    module, path = spec.split(":")
    value = importlib.import_module(module)
    for part in path.split("."):
        value = getattr(value, part)
    return value


def _statements(nodes):
    # Ignore nested declarations, including functions never called by the caller.
    for node in nodes:
        if not isinstance(node, (*_SCOPES, ast.Lambda)):
            yield node
            yield from _statements(ast.iter_child_nodes(node))


def _imports(nodes, package):
    for node in nodes:
        if isinstance(node, ast.ImportFrom):
            base = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield alias.asname or alias.name, base + "." + alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.partition(".")[0]
                yield alias.asname or root, alias.name if alias.asname else root


def _scope(spec):
    file, _, chain = spec.partition(":")
    rel = Path(file)
    if rel.is_absolute() or ".." in rel.parts or rel.suffix != ".py":
        raise ValueError(f"invalid caller file {file}")
    if rel.name.startswith("test_") or ("tests" in rel.parts and file != "frontend/tests/__init__.py"):
        raise ValueError(f"test caller {file}")
    module = ".".join(rel.with_suffix("").parts)
    package = module.rpartition(".")[0]
    tree = scope = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
    bindings = {n.name: module + "." + n.name for n in tree.body if isinstance(n, _SCOPES)}
    bindings.update(_imports(tree.body, package))
    for name in chain.split(".") if chain else ():
        scope = next((n for n in scope.body if isinstance(n, _SCOPES) and n.name == name), None)
        if scope is None:
            raise ValueError(f"unknown caller {spec}")
    nodes = list(_statements(scope.body))
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        bindings.update(_imports(nodes, package))
        for node in ast.walk(scope.args):
            if isinstance(node, ast.arg):
                bindings.pop(node.arg, None)
        if "." in chain:
            bindings["self"] = module + "." + chain.rpartition(".")[0]
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            bindings.pop(node.id, None)
    return nodes, bindings


def _qualified(node, bindings):
    if isinstance(node, ast.Name):
        return bindings.get(node.id, "")
    if isinstance(node, ast.Attribute):
        base = node.value.func if isinstance(node.value, ast.Call) else node.value
        return _qualified(base, bindings) + "." + node.attr
    return ""


def _matches(name, target):
    if name == target.replace(":", "."):
        return True
    # Facades rebind functions into a public namespace, preserving the code object.
    module, _, leaf = name.rpartition(".")
    if not module or leaf != target.partition(":")[2] or not module.startswith("workbench."):
        return False
    source = getattr(_symbol(target), "__code__", None)
    return source is not None and getattr(_symbol(module + ":" + leaf), "__code__", None) is source


def _calls(nodes, bindings, target):
    return (n for n in nodes if isinstance(n, ast.Call) and _matches(_qualified(n.func, bindings), target))


def _reference(nodes, bindings, target, initializer):
    path = target.replace(":", ".")
    if initializer and path in bindings.values():
        return "import"
    if target.partition(":")[2].isupper():
        for expr in nodes:
            if isinstance(getattr(expr, "ctx", None), ast.Load) and _qualified(expr, bindings) == path:
                return f"read L{expr.lineno}"
    call = next(_calls(nodes, bindings, target), None)
    return f"call L{call.lineno}" if call else None


def _registry(nodes, caller, registry, target):
    module = caller.partition(":")[0].removesuffix(".py").replace("/", ".")
    table, key = registry["name"], registry["entry"]
    if _symbol(module + ":" + table).get(key) is not _symbol(target):
        return None
    for node in nodes:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        if ast.unparse(node.value.func) != table + ".get":
            continue
        handle = ast.unparse(node.targets[0])
        if any(isinstance(n, ast.Call) and ast.unparse(n.func) == handle and n.lineno > node.lineno for n in nodes):
            return f"{table}[{key}] L{node.lineno}"
    return None


def _caller_path(symbol):
    module, function = symbol.split(":")
    return module.replace(".", "/") + ".py:" + function


def _result_flow(nodes, bindings, flow, target):
    # This edge transfers a result through the reply object, not a direct call.
    handlers = _symbol(target.partition(":")[0] + ":HANDLERS")
    if handlers.get(flow["tool"]) is not _symbol(target):
        return None
    producer, _ = _scope(_caller_path(target))
    field = flow["field"]
    if not any(isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
               and ast.unparse(n) == field for n in producer):
        return None
    for call in _calls(nodes, bindings, flow["consumer"]):
        for kw in call.keywords:
            if kw.arg == flow["argument"] and any(isinstance(n, ast.Attribute) and ast.unparse(n) == field
                                                  for n in ast.walk(kw.value)):
                return f"{field} → {flow['consumer']}({kw.arg}) L{call.lineno}"
    return None


def _edge(caller, target, route):
    nodes, bindings = _scope(caller)
    if "registry" in route:
        return _registry(nodes, caller, route["registry"], target)
    if "resultFlow" in route:
        return _result_flow(nodes, bindings, route["resultFlow"], target)
    return _reference(nodes, bindings, target, caller.endswith("/__init__.py"))


def _verify_caller(caller_spec: str, target_symbol: str, route=None) -> tuple[bool, str]:
    try:
        if route is None:
            items = json.loads(_DEFAULT.read_text(encoding="utf8"))["items"]
            route = next((i for i in items if i.get("caller") == caller_spec and i["symbol"] == target_symbol), {})
        trace = [caller_spec]
        caller = caller_spec
        for target in [*route.get("via", ()), target_symbol]:
            evidence = _edge(caller, target, route)
            if not evidence:
                return False, f"unverified edge {caller} → {target}"
            trace.append(f"{target} ({evidence})")
            caller, route = _caller_path(target), {}
        return True, " → ".join(trace)
    except (OSError, SyntaxError, ValueError, ImportError, AttributeError, KeyError, TypeError) as exc:
        return False, f"{caller_spec}: {exc}"


def run_audit(manifest_path: Path | None = None) -> dict:
    from workbench import tool_capabilities

    mpath = manifest_path or _DEFAULT
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    schema_names, handler_names = _collect_all_agent_tools()

    rows: list[dict] = []
    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp)
        for item in manifest.get("items", ()):
            sym_ok, sym_detail = _verify_symbol(item["symbol"])
            evidences: list[str] = []
            errs: list[str] = []
            if not sym_ok:
                errs.append(f"symbol: {sym_detail}")

            if item.get("caller"):
                c_ok, c_det = _verify_caller(item["caller"], item["symbol"], item)
                if c_ok:
                    evidences.append(c_det)
                else:
                    errs.append(c_det)

            for tname in item.get("agentTools") or ():
                if tname not in schema_names or tname not in handler_names:
                    errs.append(f"unregistered tool `{tname}`")
                    continue
                try:
                    tool_capabilities.check(tname, ws)
                    evidences.append(f"tool:{tname}")
                except Exception as exc:
                    errs.append(f"capability rejected `{tname}`: {exc}")

            fe = item.get("frontendCheck")
            if isinstance(fe, dict):
                fe_file = REPO_ROOT / fe["file"]
                tok = fe["token"]
                if fe_file.is_file() and tok in fe_file.read_text(encoding="utf-8", errors="replace"):
                    evidences.append(f"{fe['file']} ({tok})")
                else:
                    errs.append(f"missing frontend token `{tok}` in `{fe.get('file')}`")

            wired = sym_ok and bool(evidences) and not errs
            rows.append(
                {
                    "id": item["id"],
                    "stage": item["stage"],
                    "title": item["title"],
                    "symbol": item["symbol"],
                    "wiring": " · ".join(evidences) if wired else "; ".join(errs),
                    "status": "wired" if wired else "missing",
                    "statusZh": "已接线" if wired else "未接线",
                }
            )

    all_wired = bool(rows) and all(r["status"] == "wired" for r in rows)
    return {
        "ok": all_wired,
        "planId": manifest.get("planId"),
        "revision": manifest.get("revision"),
        "total": len(rows),
        "wiredCount": sum(1 for r in rows if r["status"] == "wired"),
        "rows": rows,
    }


def format_markdown_table(report: dict) -> str:
    header = [
        "| 编号 | 阶段 / 来源 | 机制与工程指标 | 核验符号 | 生产调用方 / Agent 工具注册 | 状态 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    body = [
        f"| `{r['id']}` | {r['stage']} | {r['title']} | `{r['symbol']}` | `{r['wiring']}` | **{r['statusZh']}** (`{r['status']}`) |"
        for r in report["rows"]
    ]
    return "\n".join([*header, *body])


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)
    report = run_audit()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"# Plan Coverage Audit: {report['planId']} (rev {report['revision']}) — {report['wiredCount']}/{report['total']} wired\n")
        print(format_markdown_table(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
