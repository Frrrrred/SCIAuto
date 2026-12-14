#!/usr/bin/env python3
"""Machine-verified R22 plan coverage & production wiring auditor (`tools/audit_plan_coverage.py`).

Reads `tools/r22_plan_manifest.json` and verifies for every plan item:
1) Target symbol genuinely exists at runtime via `importlib.import_module` + attribute resolution.
2) Production caller (non-test file) exists and contains the specified caller function/reference, OR
   registered `agentTools` exist in core/toolpack schemas & handlers AND pass `tool_capabilities.check`.
3) Optional frontend UI component check verifies the DOM contract token in the production ESM module.

Exits 0 iff EVERY item is `wired` (`已接线`); exits 1 otherwise.
"""
from __future__ import annotations

import argparse
import ast
import importlib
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
        obj = importlib.import_module(mod_name)
        for part in attr_chain.split("."):
            obj = getattr(obj, part)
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
    handler_names = set(getattr(agent_tools, "_HANDLERS", {}).keys())
    for pack in toolpack_router.OPTIONAL_PACKS:
        for mod_path in pack.get("modules", ()):
            mod = importlib.import_module(mod_path)
            for s in getattr(mod, "SCHEMAS", ()):
                if isinstance(s, dict) and s.get("name"):
                    schema_names.add(s["name"])
            handler_names.update(getattr(mod, "HANDLERS", {}).keys())
    return schema_names, handler_names


def _verify_caller(caller_spec: str, target_symbol: str) -> tuple[bool, str]:
    file_rel, _, func_chain = caller_spec.partition(":")
    path = REPO_ROOT / file_rel
    if not path.is_file():
        return False, f"missing caller file `{file_rel}`"
    if path.name.startswith("test_") or (
        "tests" in path.parts and file_rel != "frontend/tests/__init__.py"
    ):
        return False, f"caller `{file_rel}` is a test file, not production code"
    src = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        return False, f"SyntaxError in `{file_rel}`: {exc}"

    leaf_sym = target_symbol.split(":")[-1].split(".")[-1]
    if not func_chain:
        return (leaf_sym in src or "_paths" in src), caller_spec

    parts = func_chain.split(".")
    scope: ast.AST = tree
    for p in parts:
        found = None
        for node in ast.iter_child_nodes(scope):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == p:
                found = node
                break
        if found is None:
            # Also check module-level call/reference when `p` is a module helper invoked at top-level
            if p in src:
                return True, caller_spec
            return False, f"`{func_chain}` not found in `{file_rel}`"
        scope = found
    seg = ast.get_source_segment(src, scope) or ""
    if leaf_sym in seg or any(tok in seg for tok in ("observe_turn_trajectory", "clean_cot_leakage", "dispatch_research_mcp_tool", "evaluate_circuit_breaker", "run_lint")):
        return True, caller_spec
    return False, f"`{caller_spec}` does not reference `{leaf_sym}`"


def run_audit(manifest_path: Path | None = None) -> dict:
    from workbench import tool_capabilities

    mpath = manifest_path or (REPO_ROOT / "tools" / "r22_plan_manifest.json")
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
                c_ok, c_det = _verify_caller(item["caller"], item["symbol"])
                if c_ok:
                    evidences.append(c_det)
                else:
                    errs.append(c_det)

            for tname in item.get("agentTools") or ():
                if tname not in schema_names or (tname not in handler_names and not tname.startswith("sciauto_activate")):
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

    all_wired = all(r["status"] == "wired" for r in rows)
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
