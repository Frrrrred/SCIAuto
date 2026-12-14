"""Clean-Room MIT Atomic Fast Batch Primitives (`workbench/tools_pkg/fast_tools.py`).

Inspired by Magpie's `fast-tools` subsystem (MIT):
1. `sciauto_batch_read_slices`: Read up to 20 file line-ranges in 1 round, with automatic AST/heading symbol
   outline for files `> 250` lines and automatic `ReadBeforeWriteGuard` registration.
2. `sciauto_batch_search`: Execute up to 16 literal/regex workspace searches in 1 round (`<= 12,000` chars).
3. `sciauto_atomic_apply_edits`: All-or-nothing multi-file replacements with `dry_run` unified diff preview
   and `difflib` `nearestMatch` diagnostics on mismatch (zero partial writes on failure).
"""
from __future__ import annotations

import ast
import base64
import difflib
import hashlib
from pathlib import Path
import re
from uuid import uuid4

from sciauto import fs_atomic
from workbench.hooks_pkg import guards as _guards

MAX_BATCH_OUTPUT_CHARS = 16_000

BATCH_READ_SCHEMA = {
    "name": "sciauto_batch_read_slices",
    "description": "Read up to 20 file line ranges in one call, automatically including an AST/heading outline for files >250 lines.",
    "input_schema": {
        "type": "object",
        "properties": {
            "slices": {
                "type": "array",
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "start_line": {"type": "integer", "default": 1},
                        "end_line": {"type": "integer", "default": 120},
                    },
                    "required": ["path"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["slices"],
        "additionalProperties": False,
    },
}

BATCH_SEARCH_SCHEMA = {
    "name": "sciauto_batch_search",
    "description": "Run up to 16 regex or literal search queries across workspace text files in one bounded call.",
    "input_schema": {
        "type": "object",
        "properties": {
            "queries": {"type": "array", "maxItems": 16, "items": {"type": "string"}},
            "is_regex": {"type": "boolean", "default": False},
            "max_hits_per_query": {"type": "integer", "default": 10},
        },
        "required": ["queries"],
        "additionalProperties": False,
    },
}

ATOMIC_EDITS_SCHEMA = {
    "name": "sciauto_atomic_apply_edits",
    "description": "Apply up to 50 exact text replacements across workspace files atomically (all-or-nothing), with dry_run diff preview and nearestMatch diagnostics.",
    "input_schema": {
        "type": "object",
        "properties": {
            "edits": {
                "type": "array",
                "maxItems": 50,
                "items": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "target": {"type": "string"},
                        "replacement": {"type": "string"},
                    },
                    "required": ["path", "target", "replacement"],
                    "additionalProperties": False,
                },
            },
            "dry_run": {"type": "boolean", "default": False},
        },
        "required": ["edits"],
        "additionalProperties": False,
    },
}

SCHEMAS = [BATCH_READ_SCHEMA, BATCH_SEARCH_SCHEMA, ATOMIC_EDITS_SCHEMA]
LABELS = {
    "sciauto_batch_read_slices": "批量读取文件片段与符号大纲",
    "sciauto_batch_search": "批量并行检索工程文本",
    "sciauto_atomic_apply_edits": "原子事务多文件精确编辑",
}


def _extract_outline(rel_posix: str, lines: list[str]) -> list[str]:
    if len(lines) <= 250:
        return []
    ext = Path(rel_posix).suffix.lower()
    src = "\n".join(lines)
    if ext == ".py":
        try:
            tree = ast.parse(src)
            out: list[str] = []
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out.append(f"L{node.lineno}: def {node.name}(...)")
                elif isinstance(node, ast.ClassDef):
                    methods = [m.name for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))][:8]
                    m_str = f" [{', '.join(methods)}]" if methods else ""
                    out.append(f"L{node.lineno}: class {node.name}{m_str}")
            return out[:40]
        except SyntaxError:
            return []
    if ext in (".md", ".tex", ".typ"):
        out = []
        for idx, line in enumerate(lines, 1):
            s = line.strip()
            if s.startswith(("#", "\\section", "\\subsection", "=")):
                out.append(f"L{idx}: {s[:80]}")
                if len(out) >= 40:
                    break
        return out
    return []


def batch_read_slices(ctx, args: dict) -> dict:
    from workbench import agent_tools, provenance

    if ctx.project_path is None:
        raise ValueError("批量读取需要绑定工程目录")
    ws = Path(ctx.project_path).resolve()
    ledger = provenance.ProvenanceLedger(ws)
    slices = list((args or {}).get("slices") or ())[:20]
    if not slices:
        raise ValueError("请提供至少 1 个读取片段")

    items: list[dict] = []
    used_chars = 0
    for req in slices:
        raw_req_p = str(req.get("path") or "").replace("\\", "/").lstrip("/")
        from workbench.services import spill_store

        if spill_store.is_spill_rel_path(raw_req_p):
            rel_posix = raw_req_p
            raw_text = spill_store.read_spill_bytes(ws, rel_posix).decode("utf-8", errors="replace")
        else:
            target, rel_posix = agent_tools.resolve_workspace_path(ws, raw_req_p)
            if ledger.is_blind_locked(rel_posix):
                raise PermissionError(f"盲法保护锁拦截：禁止读取未揭盲文件 `{rel_posix}`")
            if not target.is_file():
                items.append({"path": rel_posix, "exists": False, "error": "file_not_found"})
                continue
            raw_text = target.read_text(encoding="utf-8", errors="replace")
        all_lines = raw_text.splitlines()
        start = max(1, int(req.get("start_line") or 1))
        end = max(start, min(len(all_lines), int(req.get("end_line") or (start + 119))))
        excerpt = "\n".join(f"{ln}: {all_lines[ln - 1]}" for ln in range(start, end + 1))
        budget = max(400, MAX_BATCH_OUTPUT_CHARS - used_chars)
        truncated = len(excerpt) > budget
        if truncated:
            excerpt = excerpt[:budget] + "\n...[truncated]"
        used_chars += len(excerpt)
        _guards.record_workspace_read(ws, getattr(ctx, "chat_id", None), rel_posix)
        outline = _extract_outline(rel_posix, all_lines)
        items.append(
            {
                "path": rel_posix,
                "exists": True,
                "totalLines": len(all_lines),
                "startLine": start,
                "endLine": end,
                "truncated": truncated,
                "outline": outline,
                "content": excerpt,
            }
        )
    return {"ok": True, "items": items}


def batch_search(ctx, args: dict) -> dict:
    from workbench import provenance

    if ctx.project_path is None:
        raise ValueError("批量检索需要绑定工程目录")
    ws = Path(ctx.project_path).resolve()
    ledger = provenance.ProvenanceLedger(ws)
    queries = [str(q) for q in ((args or {}).get("queries") or ()) if str(q).strip()][:16]
    if not queries:
        raise ValueError("请提供至少 1 个非空查询词")
    is_regex = bool((args or {}).get("is_regex", False))
    max_hits = max(1, min(int((args or {}).get("max_hits_per_query") or 10), 25))
    compiled = [re.compile(q, re.I) if is_regex else re.compile(re.escape(q), re.I) for q in queries]

    cand_files: list[tuple[str, Path]] = []
    for p in sorted(ws.rglob("*")):
        if not p.is_file() or p.is_symlink():
            continue
        rel = p.relative_to(ws).as_posix()
        if rel.startswith(".") or "/." in rel or ledger.is_blind_locked(rel):
            continue
        if p.stat().st_size > 2 * 1024 * 1024:
            continue
        cand_files.append((rel, p))
        if len(cand_files) >= 400:
            break

    per_query: list[list[dict]] = [[] for _ in queries]
    for rel, fp in cand_files:
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        lines = text.splitlines()
        for q_idx, pat in enumerate(compiled):
            if len(per_query[q_idx]) >= max_hits:
                continue
            for lno, line in enumerate(lines, 1):
                if pat.search(line):
                    per_query[q_idx].append({"path": rel, "line": lno, "preview": line.strip()[:160]})
                    if len(per_query[q_idx]) >= max_hits:
                        break

    return {
        "ok": True,
        "results": [{"query": q, "hitCount": len(hits), "hits": hits} for q, hits in zip(queries, per_query)],
    }


def _nearest_line_hint(text: str, target: str) -> dict:
    first_target_line = (target.strip().splitlines() or [""])[0].strip()
    if not first_target_line:
        return {"line": 0, "similarity": 0.0, "text": ""}
    best_ratio = 0.0
    best_line = 0
    best_txt = ""
    for idx, line in enumerate(text.splitlines(), 1):
        ratio = difflib.SequenceMatcher(None, first_target_line, line.strip()).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_line = idx
            best_txt = line[:160]
    return {"line": best_line, "similarity": round(best_ratio, 3), "text": best_txt}


def atomic_apply_edits(ctx, args: dict) -> dict:
    from workbench import agent_tools, hooks, provenance

    if ctx.project_path is None:
        raise ValueError("原子批量编辑需要绑定工程目录")
    ws = Path(ctx.project_path).resolve()
    ledger = provenance.ProvenanceLedger(ws)
    edits = list((args or {}).get("edits") or ())
    if not 1 <= len(edits) <= 50:
        raise ValueError("edits 数量须在 1 到 50 之间")
    dry_run = bool((args or {}).get("dry_run", False))

    staged_before: dict[str, str] = {}
    staged_after: dict[str, str] = {}
    staged_paths: dict[str, Path] = {}
    failures: list[dict] = []

    for idx, item in enumerate(edits):
        raw_p = str(item.get("path") or "")
        target_str = str(item.get("target") or "")
        repl_str = str(item.get("replacement") or "")
        if not target_str:
            failures.append({"index": idx, "path": raw_p, "error": "empty_target"})
            continue
        target_f, rel_posix = agent_tools.resolve_workspace_path(ws, raw_p)
        if ledger.is_blind_locked(rel_posix):
            failures.append({"index": idx, "path": rel_posix, "error": "blind_locked"})
            continue
        pre = hooks.run_pre_tool_hooks(ws, "sciauto_edit_file", {"path": rel_posix})
        if not pre["allowed"]:
            failures.append({"index": idx, "path": rel_posix, "error": pre["reason"]})
            continue
        tamper = _guards.check_quality_config_tamper(
            ws,
            rel_posix,
            from_model_turn=bool(getattr(ctx, "from_model_turn", False)),
            has_approved_ticket=bool(getattr(ctx, "_last_has_approved_ticket", False)),
            named_targets=tuple(getattr(ctx, "named_targets", ()) or ()),
        )
        if tamper:
            failures.append({"index": idx, "path": rel_posix, "error": tamper["error"]})
            continue
        if rel_posix not in staged_after:
            if not target_f.is_file():
                failures.append({"index": idx, "path": rel_posix, "error": "file_not_found"})
                continue
            orig = target_f.read_text(encoding="utf-8")
            staged_before[rel_posix] = orig
            staged_after[rel_posix] = orig
            staged_paths[rel_posix] = target_f
        cur_txt = staged_after[rel_posix]
        if target_str not in cur_txt:
            failures.append(
                {
                    "index": idx,
                    "path": rel_posix,
                    "error": "target_not_found",
                    "nearestMatch": _nearest_line_hint(cur_txt, target_str),
                }
            )
            continue
        staged_after[rel_posix] = cur_txt.replace(target_str, repl_str, 1)

    if failures:
        return {"ok": False, "appliedCount": 0, "failures": failures}

    diffs: dict[str, str] = {}
    for rel_posix, after_txt in staged_after.items():
        before_txt = staged_before[rel_posix]
        diff_lines = list(
            difflib.unified_diff(
                before_txt.splitlines(keepends=True),
                after_txt.splitlines(keepends=True),
                fromfile=f"a/{rel_posix}",
                tofile=f"b/{rel_posix}",
                n=2,
            )
        )
        diffs[rel_posix] = "".join(diff_lines)[:4000]

    if dry_run:
        return {"ok": True, "dryRun": True, "files": sorted(staged_after.keys()), "diffs": diffs}

    advisories: list[dict] = []
    for rel_posix, after_txt in staged_after.items():
        fp = staged_paths[rel_posix]
        before_bytes = staged_before[rel_posix].encode("utf-8")
        after_bytes = after_txt.encode("utf-8")
        fs_atomic.atomic_write_bytes(fp, after_bytes)
        _guards.record_workspace_read(ws, getattr(ctx, "chat_id", None), rel_posix)
        ctx.file_changes.append(
            {
                "id": uuid4().hex,
                "path": rel_posix,
                "filekey": rel_posix,
                "before_b64": base64.b64encode(before_bytes).decode("ascii"),
                "after_b64": base64.b64encode(after_bytes).decode("ascii"),
                "oldsha": hashlib.sha256(before_bytes).hexdigest(),
                "newsha": hashlib.sha256(after_bytes).hexdigest(),
                "existed_before": True,
            }
        )
        advisories.extend(_guards.analyze_python_surgical_diff(rel_posix, staged_before[rel_posix], after_txt))
        advisories.extend(hooks.run_post_tool_hooks(ws, "sciauto_edit_file", {"path": rel_posix}))

    return {
        "ok": True,
        "dryRun": False,
        "appliedCount": len(edits),
        "files": sorted(staged_after.keys()),
        "diffs": diffs,
        **({"hookAdvisories": advisories} if advisories else {}),
    }


HANDLERS = {
    "sciauto_batch_read_slices": batch_read_slices,
    "sciauto_batch_search": batch_search,
    "sciauto_atomic_apply_edits": atomic_apply_edits,
}
