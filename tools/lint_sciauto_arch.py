#!/usr/bin/env python3
"""Executable Ratchet Architectural, Layering & License Invariant Linter (`tools/lint_sciauto_arch.py`).

Enforces repository-wide software engineering standards as executable code:
1. 100% Open-Source Frontend Primitives (zero proprietary chunk/brand tokens across ALL `frontend/` JS/MJS/CSS/HTML).
2. Strict 4-Layer Unidirectional Dependency Graph (`frontend -> workbench -> sciauto`, zero reverse imports, zero `release/` runtime coupling).
3. Zero Top-Level Circular Import SCCs across `sciauto/`, `workbench/`, and `frontend/`.
4. License Firewall (`MIT` / `Apache-2.0` only for bundled skills; zero `AGPL-3.0` / `CC BY-NC` copy markers).
5. Guarded POSIX/Win32 portability, zero hardcoded API secrets, and Docker Compose air-gap network isolation.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
_SKIP_WALK_DIRS = frozenset(
    {
        "node_modules",
        "__pycache__",
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "tests",
        "memory_weights",
    }
)


def _iter_non_test_files(base_dir: Path, suffixes: tuple[str, ...]):
    if not base_dir.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(base_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_WALK_DIRS)
        dp = Path(dirpath)
        for fn in sorted(filenames):
            if fn.startswith("test_") or "test_" in fn and not fn.endswith((".html", ".css")):
                if fn.startswith("test_"):
                    continue
            fp = dp / fn
            if fp.suffix in suffixes and fp.is_file():
                yield fp

PROPRIETARY_TOKENS = (
    "jsx-runtime-DE3RlOCf",
    "button-4oBJJClv",
    "clawsgo",
)

FORBIDDEN_LICENSE_MARKERS = (
    "<<<[TOOL_REQUEST]>>>",  # VCPToolBox CC BY-NC-SA 4.0 proprietary marker
)

SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9]{24,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{36,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{32,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
)

WIN32_ONLY_MODULES = frozenset({"winreg", "msvcrt", "_winapi", "ctypes.wintypes"})

# `@poteto` AGENTS.md ratchet retirement hints: prose rules in AGENTS.md / CLAUDE.md that are ALREADY
# mechanically enforced by this linter can be retired from prompt context to save tokens and drift.
RATCHETED_PROSE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("unidirectional_layer_violation", re.compile(r"(?:unidirectional|reverse\s+import|sciauto.*must\s+not\s+import.*workbench|单向依赖|反向导入)", re.I)),
    ("no_top_level_circular_imports", re.compile(r"(?:circular\s+import|top[- ]level\s+cycle|循环导入|循环依赖)", re.I)),
    ("no_proprietary_chunk_or_brand_leak", re.compile(r"(?:jsx-runtime-DE3RlOCf|button-4oBJJClv|clawsgo|闭源产物残留)", re.I)),
    ("builtin_skill_permissive_license", re.compile(r"(?:CC\s*BY-NC|AGPL[- ]3\.0|license:\s*MIT.*Apache-2\.0)", re.I)),
    ("guarded_posix_win32_imports", re.compile(r"(?:winreg|msvcrt|_winapi).*(?:top[- ]level|顶层导入)", re.I)),
    ("no_hardcoded_api_secrets", re.compile(r"(?:hardcoded\s+(?:api\s+)?secret|硬编码.*(?:密钥|key|token))", re.I)),
    ("no_compose_sleep_placeholder", re.compile(r"sleep\s+infinity", re.I)),
    ("sandbox_airgap_network_isolation", re.compile(r"sciauto_sandbox.*sciauto-paper-mcp|sciauto-paper-mcp.*sciauto_sandbox", re.I)),
)


def audit_agents_md_ratchet_retirement(text_or_path: str | Path) -> list[dict]:
    """Identify lines in an `AGENTS.md` / `CLAUDE.md` file whose constraint is already machine-enforced
    by `lint_sciauto_arch.py`, suggesting prose retirement so prompt tokens stay lean."""
    if isinstance(text_or_path, Path):
        if not text_or_path.is_file():
            return []
        raw = text_or_path.read_text(encoding="utf-8", errors="replace")
        source_name = text_or_path.name
    else:
        raw = str(text_or_path or "")
        source_name = "AGENTS.md"
    hints: list[dict] = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        for rule_id, rx in RATCHETED_PROSE_RULES:
            if rx.search(stripped):
                hints.append(
                    {
                        "file": source_name,
                        "line": lineno,
                        "enforcedByRule": rule_id,
                        "excerpt": stripped[:140],
                        "hint": f"Already mechanically enforced by `lint_sciauto_arch.py` (`{rule_id}`); safe to retire from `{source_name}` to save context tokens.",
                    }
                )
                break
    return hints


def _has_ungated_top_level_win32_import(py_path: Path, tree: ast.AST | None = None) -> list[str]:
    if tree is None:
        try:
            tree = ast.parse(py_path.read_text(encoding="utf-8"))
        except SyntaxError as exc:
            return [f"{py_path.relative_to(REPO_ROOT).as_posix()}: SyntaxError {exc}"]
    issues: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in WIN32_ONLY_MODULES:
                    issues.append(f"{py_path.relative_to(REPO_ROOT).as_posix()}:{node.lineno} unguarded top-level import `{alias.name}`")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod in WIN32_ONLY_MODULES or (mod == "ctypes" and any(a.name == "wintypes" for a in node.names)):
                issues.append(f"{py_path.relative_to(REPO_ROOT).as_posix()}:{node.lineno} unguarded top-level from `{mod}` import")
    return issues


def _audit_unidirectional_layers_and_cycles(root: Path, py_cache: dict[Path, tuple[str, ast.AST | SyntaxError]] | None = None) -> list[dict]:
    violations: list[dict] = []
    frontend_dir = root / "frontend"
    frontend_mods = {p.stem for p in frontend_dir.glob("*.py") if not p.name.startswith("test_")} if frontend_dir.is_dir() else set()

    top_edges: dict[str, set[str]] = {}
    for pkg in ("sciauto", "workbench", "frontend"):
        pkg_dir = root / pkg
        if not pkg_dir.is_dir():
            continue
        for p in _iter_non_test_files(pkg_dir, (".py",)):
            rel = p.relative_to(root).as_posix()
            cached = py_cache.get(p) if py_cache is not None else None
            if cached is not None:
                _, parsed = cached
                if isinstance(parsed, SyntaxError):
                    violations.append({"rule": "python_syntax_valid", "file": rel, "detail": str(parsed)})
                    continue
                tree = parsed
            else:
                try:
                    tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
                except SyntaxError as exc:
                    violations.append({"rule": "python_syntax_valid", "file": rel, "detail": str(exc)})
                    continue

            # Track top-level edges among root package modules for SCC check
            if p.parent == pkg_dir:
                mname = f"{pkg}.{p.stem}" if pkg != "frontend" else p.stem
                top_edges[mname] = set()
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        for a in node.names:
                            top_edges[mname].add(a.name)
                    elif isinstance(node, ast.ImportFrom):
                        if node.level == 1 and pkg in ("sciauto", "workbench"):
                            if node.module:
                                top_edges[mname].add(f"{pkg}.{node.module}")
                            else:
                                for a in node.names:
                                    top_edges[mname].add(f"{pkg}.{a.name}")
                        elif node.level == 0 and node.module:
                            top_edges[mname].add(node.module)

            # Check ALL AST imports (including function-local!) against unidirectional layer rules
            for node in ast.walk(tree):
                imported: list[tuple[str, int]] = []
                if isinstance(node, ast.Import):
                    imported = [(a.name, node.lineno) for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    imported = [(node.module, node.lineno)]
                for mod_name, lineno in imported:
                    top = mod_name.split(".")[0]
                    if pkg == "sciauto" and (top in ("workbench", "frontend", "release", "tools") or top in frontend_mods):
                        violations.append(
                            {
                                "rule": "unidirectional_layer_violation",
                                "file": f"{rel}:{lineno}",
                                "detail": f"[ARCH][ERROR] L0 `sciauto` must never import `{mod_name}` — invert via `sciauto.contracts` Protocol/observer.",
                            }
                        )
                    elif pkg == "workbench" and (top in ("frontend", "release", "tools") or top in frontend_mods):
                        violations.append(
                            {
                                "rule": "unidirectional_layer_violation",
                                "file": f"{rel}:{lineno}",
                                "detail": f"[ARCH][ERROR] L1/L2 `workbench` must never import `{mod_name}` — move shared primitives to `sciauto` or inject via port.",
                            }
                        )
                    elif pkg == "frontend" and top in ("release", "tools"):
                        violations.append(
                            {
                                "rule": "unidirectional_layer_violation",
                                "file": f"{rel}:{lineno}",
                                "detail": f"[ARCH][ERROR] L3 `frontend` must not statically couple to `{mod_name}`.",
                            }
                        )

    # Tarjan SCC on top-level module graph
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    counter = [0]

    def strong(v: str) -> None:
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in top_edges.get(v, ()):
            if w not in top_edges:
                continue
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                violations.append(
                    {
                        "rule": "no_top_level_circular_imports",
                        "file": comp[0],
                        "detail": f"[ARCH][ERROR] Top-level circular import SCC detected: {sorted(comp)}",
                    }
                )

    for v in sorted(top_edges):
        if v not in index:
            strong(v)
    return violations


def run_lint(root: Path = REPO_ROOT, *, strict: bool = True) -> dict:
    violations: list[dict] = []
    py_cache: dict[Path, tuple[str, ast.AST | SyntaxError]] = {}
    for pkg in ("sciauto", "workbench", "frontend", "docker"):
        pkg_dir = root / pkg
        if not pkg_dir.is_dir():
            continue
        for py in _iter_non_test_files(pkg_dir, (".py",)):
            raw_txt = py.read_text(encoding="utf-8", errors="replace")
            try:
                py_cache[py] = (raw_txt, ast.parse(raw_txt))
            except SyntaxError as exc:
                py_cache[py] = (raw_txt, exc)

    # 1. 100% Frontend Open-Primitive Check (all non-test JS/MJS/CSS/HTML under frontend/)
    fe_root = root / "frontend"
    if fe_root.is_dir():
        for f in _iter_non_test_files(fe_root, (".js", ".mjs", ".css", ".html")):
            text = f.read_text(encoding="utf-8", errors="replace")
            for tok in PROPRIETARY_TOKENS:
                if tok.lower() in text.lower():
                    violations.append(
                        {
                            "rule": "no_proprietary_chunk_or_brand_leak",
                            "file": f.relative_to(root).as_posix(),
                            "detail": f"Found forbidden token `{tok}` — replace with `./sciauto-jsx-runtime.js` or `./sciauto-button-primitive.js`",
                        }
                    )

    # 1b. Built-in skills & clean-room license firewall
    builtin_skills_dir = root / "sciauto" / "builtin_skills"
    if builtin_skills_dir.is_dir():
        for skill_md in sorted(builtin_skills_dir.glob("*/SKILL.md")):
            raw_skill = skill_md.read_text(encoding="utf-8", errors="replace")
            if not re.search(r"(?m)^license:\s*(?:MIT|Apache-2\.0)\s*$", raw_skill):
                violations.append(
                    {
                        "rule": "builtin_skill_permissive_license",
                        "file": skill_md.relative_to(root).as_posix(),
                        "detail": "Bundled skill must declare `license: MIT` or `license: Apache-2.0` in YAML frontmatter (AGPL/CC-BY-NC forbidden)",
                    }
                )

    # 2. Strict 4-layer unidirectional dependency graph & zero top-level circular SCCs
    if strict:
        violations.extend(_audit_unidirectional_layers_and_cycles(root, py_cache))

    # 3. Unguarded Win32 top-level imports across workbench/ and sciauto/
    for pkg in ("workbench", "sciauto"):
        pkg_dir = root / pkg
        if not pkg_dir.is_dir():
            continue
        for py in _iter_non_test_files(pkg_dir, (".py",)):
            if "windows" in py.stem.lower() or "dpapi" in py.stem.lower():
                continue
            cached = py_cache.get(py)
            tree_obj = cached[1] if cached and isinstance(cached[1], ast.AST) else None
            for msg in _has_ungated_top_level_win32_import(py, tree_obj):
                violations.append({"rule": "guarded_posix_win32_imports", "file": py.relative_to(root).as_posix(), "detail": msg})

    # 4. Hardcoded secret & forbidden copyleft/NC DSL scan across source directories
    for scan_dir in ("sciauto", "workbench", "frontend", "docker"):
        d = root / scan_dir
        if not d.is_dir():
            continue
        for p in _iter_non_test_files(d, (".py", ".js", ".mjs", ".yml", ".yaml", ".json", ".toml", ".sh")):
            if "test_" in p.name:
                continue
            text = py_cache[p][0] if p in py_cache else p.read_text(encoding="utf-8", errors="replace")
            for pat in SECRET_PATTERNS:
                m = pat.search(text)
                if m:
                    violations.append(
                        {
                            "rule": "no_hardcoded_api_secrets",
                            "file": p.relative_to(root).as_posix(),
                            "detail": f"Matched secret pattern `{m.group(0)[:8]}...`",
                        }
                    )
            for marker in FORBIDDEN_LICENSE_MARKERS:
                if marker in text:
                    violations.append(
                        {
                            "rule": "clean_room_license_firewall",
                            "file": p.relative_to(root).as_posix(),
                            "detail": f"Forbidden non-MIT DSL marker `{marker}` detected",
                        }
                    )

    # 5. MIT LICENSE presence check
    lic = root / "LICENSE"
    if not lic.is_file() or "MIT License" not in lic.read_text(encoding="utf-8", errors="replace"):
        violations.append({"rule": "mit_license_present", "file": "LICENSE", "detail": "MIT License header missing"})

    # 6. Docker Compose security & placeholder checks
    compose_file = root / "docker-compose.yml"
    if compose_file.is_file():
        compose_raw = compose_file.read_text(encoding="utf-8", errors="replace")
        if "sleep infinity" in compose_raw or '"sleep", "infinity"' in compose_raw or "'sleep', 'infinity'" in compose_raw:
            violations.append(
                {
                    "rule": "no_compose_sleep_placeholder",
                    "file": "docker-compose.yml",
                    "detail": "Placeholder `sleep infinity` command is forbidden in production multi-container Compose",
                }
            )
        if strict and "\n  sciauto-paper-mcp:\n" in compose_raw:
            paper_blk = compose_raw.split("\n  sciauto-paper-mcp:\n", 1)[1].split("\n  sciauto-science-gpu:\n", 1)[0]
            if "sciauto_sandbox" in paper_blk:
                violations.append(
                    {
                        "rule": "sandbox_airgap_network_isolation",
                        "file": "docker-compose.yml",
                        "detail": "`sciauto-paper-mcp` (internet-enabled) must not attach to `sciauto_sandbox`",
                    }
                )

    # 7. Silent broad `except Exception: pass` ratchet (zero unannotated silent broad catches allowed)
    for py, (raw_py, parsed_tree) in py_cache.items():
        if isinstance(parsed_tree, SyntaxError):
            continue
        py_lines = raw_py.splitlines()
        py_tree = parsed_tree
        if True:
            for node in ast.walk(py_tree):
                if not isinstance(node, ast.ExceptHandler):
                    continue
                is_broad = node.type is None or (
                    isinstance(node.type, ast.Name) and node.type.id in ("Exception", "BaseException")
                )
                if not is_broad or len(node.body) != 1:
                    continue
                stmt = node.body[0]
                is_noop = isinstance(stmt, ast.Pass) or (
                    isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis
                )
                if not is_noop:
                    continue
                span = "\n".join(py_lines[node.lineno - 1 : (stmt.end_lineno or stmt.lineno)])
                if "silent-ok:" not in span:
                    violations.append(
                        {
                            "rule": "no_unannotated_silent_except_pass",
                            "file": f"{py.relative_to(root).as_posix()}:{node.lineno}",
                            "detail": "Broad `except Exception: pass` is forbidden; narrow the exception tuple, log the error, or document `# silent-ok: <reason>`.",
                        }
                    )

    # 8. Modularity line-budget ratchet (<= 800 lines on decomposed facades and subpackages)
    budget_targets: list[Path] = [
        root / "workbench" / "hooks.py",
        root / "workbench" / "tool_permissions.py",
        root / "workbench" / "agent_tools.py",
        root / "frontend" / "local_lab_rpc.py",
        root / "workbench" / "research_mcp_server.py",
    ]
    for subpkg_rel in (
        "workbench/hooks_pkg",
        "workbench/permissions_pkg",
        "workbench/tools_pkg",
        "frontend/rpc",
        "workbench/mcp_providers",
    ):
        subpkg_dir = root / subpkg_rel
        if subpkg_dir.is_dir():
            budget_targets.extend(sorted(subpkg_dir.glob("*.py")))
    for bp in budget_targets:
        if bp.is_file():
            lc = len(bp.read_text(encoding="utf-8", errors="replace").splitlines())
            if lc > 800:
                violations.append(
                    {
                        "rule": "monolith_line_budget_le_800",
                        "file": bp.relative_to(root).as_posix(),
                        "detail": f"Module has {lc} lines (exceeds <= 800 line modularity budget).",
                    }
                )

    retirement_hints: list[dict] = []
    for doc_name in ("AGENTS.md", "CLAUDE.md"):
        doc_path = root / doc_name
        if doc_path.is_file():
            retirement_hints.extend(audit_agents_md_ratchet_retirement(doc_path))

    return {
        "ok": len(violations) == 0,
        "violationCount": len(violations),
        "violations": violations,
        "retirementHints": retirement_hints,
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Output structured JSON report")
    parser.add_argument("--strict", action="store_true", default=True, help="Enable strict layering & cycle checks")
    args = parser.parse_args(argv)
    report = run_lint(REPO_ROOT, strict=bool(args.strict))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if report["ok"]:
            print("SCIAuto architectural lint passed (0 violations).")
        else:
            for v in report["violations"]:
                print(f"[{v['rule']}] {v['file']}: {v['detail']}", file=sys.stderr)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
