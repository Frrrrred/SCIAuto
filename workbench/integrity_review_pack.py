"""Integrity & review toolpack: neighbour novelty matrix, AI-use disclosure, dual-view stop-loss,
session self-diagnosis, and code/project teaching (`/teach`)."""
from __future__ import annotations

import ast
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess

from workbench import agent_tools, experience_evolver, neighbour_matrix

TOOLPACK = "integrity_review"
_obj_schema, _s, _arr = agent_tools._obj_schema, agent_tools._s, agent_tools._arr
STOP_LOSS_CONFIDENCE = 0.60

LABELS = {
    "sciauto_neighbour_matrix": "按机制×任务×假设比对近邻工作，标记未核验近邻与 A+B 缝合风险",
    "sciauto_ai_disclosure": "根据本工程实际使用的 AI 工具生成投稿用 AI 使用声明",
    "sciauto_dual_view_diagnosis": "汇总两个独立视角的排障结论，均低于 60% 置信度时触发换方案止损",
    "sciauto_diagnose_session": "诊断当前会话是否卡在重复调用、连续失败或上下文膨胀",
    "sciauto_teach": "讲解代码符号的定义、调用位置、修改历史与相关研究记忆",
}

SCHEMAS = [
    _obj_schema(
        "sciauto_neighbour_matrix",
        "Compare a proposed idea with neighbour papers on mechanism x task x assumption. Neighbours without method text are "
        "marked neighbour_unverified; flags A+B stitching when every mechanism already exists and no interaction/ablation is given.",
        {
            "idea": {
                "type": "object",
                "properties": {
                    "mechanisms": {"type": "array", "items": {"type": "string"}},
                    "task": {"type": "string"},
                    "assumptions": {"type": "array", "items": {"type": "string"}},
                    "interaction": {"type": "string", "description": "Why the mechanisms interact / planned ablation."},
                },
                "required": ["mechanisms", "task"],
            },
            "neighbours": _arr(
                {
                    "type": "object",
                    "properties": {"title": {"type": "string"}, "abstract": {"type": "string"}, "methodText": {"type": "string"}, "doi": {"type": "string"}},
                    "required": ["title"],
                },
                "Neighbour papers; include methodText (e.g. from paper_fetch_arxiv_tex) to mark them verified.",
            ),
        },
        required=("idea", "neighbours"),
    ),
    _obj_schema(
        "sciauto_ai_disclosure",
        "Draft an AI-use disclosure statement from the tools actually recorded in this project's turns.",
        {
            "human_verified": {"type": "boolean", "description": "Authors checked every AI-assisted output."},
            "venue_policy": _s("Optional venue policy excerpt to align wording."),
        },
    ),
    _obj_schema(
        "sciauto_dual_view_diagnosis",
        "Record two or more independent diagnoses with confidence 0-1. If every view is below 0.6, the turn stops and asks "
        "the user to switch approach instead of retrying.",
        {
            "views": _arr(
                {
                    "type": "object",
                    "properties": {"label": {"type": "string"}, "diagnosis": {"type": "string"}, "confidence": {"type": "number"}},
                    "required": ["label", "diagnosis", "confidence"],
                },
                "Independent diagnoses (e.g. two models or two subagents).",
            )
        },
        required=("views",),
    ),
    _obj_schema("sciauto_diagnose_session", "Diagnose the current session: repeated calls, failure streaks, recurring errors, spilled outputs.", {}),
    _obj_schema(
        "sciauto_teach",
        "Explain a code symbol: where it is defined, where it is used, recent git history of its file, and related project memories.",
        {"symbol": _s("Function, class or module name."),"check_literal":_s("Candidate literal to test against labelled local PR versions."),
         "cases":{"type":"array","items":{"type":"object"}}},
    ),
]


def _h_neighbours(_ctx, args):
    return neighbour_matrix.build_neighbour_matrix(dict(args.get("idea") or {}), list(args.get("neighbours") or ()),root=_ctx.project_path,ctx=_ctx)


def _project_turn_steps(project_path: Path | None, chat: str = "", limit: int = 200) -> list[dict]:
    if project_path is None:
        return []
    db_file = Path(project_path).resolve() / ".sciauto" / "project.sqlite3"
    if not db_file.is_file():
        return []
    with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_turns'").fetchone():
            return []
        if chat:
            rows = db.execute(
                "SELECT t.result FROM conversation_turns t JOIN jobs j ON j.id=t.job WHERE j.chat=? AND t.result LIKE '[%' ORDER BY t.rowid DESC LIMIT ?",
                (chat, limit),
            ).fetchall()
        else:
            rows = db.execute("SELECT result FROM conversation_turns WHERE result LIKE '[%' ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
    steps: list[dict] = []
    for (raw,) in rows:
        try:
            steps.extend(experience_evolver.RepoMicroSkillStore._normalize_exchange_steps(json.loads(raw)))
        except ValueError:
            continue
    return steps


_DISCLOSURE_CATEGORIES = {
    "literature search and citation checking": ("literature", "citation", "doi", "paper_", "deep_research", "sr_screen", "neighbour"),
    "data analysis and code execution": ("run_python", "run_r", "run_command", "notebook", "csv", "dag_workflow"),
    "language editing": ("humanize", "academic_writing", "polish", "cot"),
    "figure preparation": ("figure", "drawio", "panel", "plot"),
    "manuscript checks": ("release_gate", "compile_manuscript", "integrity", "review"),
}


def _h_disclosure(ctx, args):
    steps = _project_turn_steps(ctx.project_path)
    counts = Counter(str(s.get("tool") or "") for s in steps if s.get("tool"))
    used = []
    for label, keys in _DISCLOSURE_CATEGORIES.items():
        n = sum(c for tool, c in counts.items() if any(k in tool for k in keys))
        if n:
            used.append((label, n))
    verified = bool(args.get("human_verified"))
    if used:
        cats_en = ", ".join(label for label, _ in used)
        en = (
            f"The authors used AI-assisted tools (SCIAuto) for {cats_en}. "
            + ("All AI-assisted outputs were checked by the authors, who take full responsibility for the content."
               if verified else "Not every AI-assisted output has yet been checked by the authors; this must be completed before submission.")
            + " No AI system is listed as an author."
        )
        zh = (
            f"作者在{('、'.join(label for label, _ in used))}环节使用了 AI 辅助工具（SCIAuto）。"
            + ("所有 AI 辅助产出均经作者逐项核对，作者对全部内容负责。" if verified else "尚有 AI 辅助产出未经作者核对，投稿前须完成核对。")
            + "AI 系统不列为作者。"
        )
    else:
        en = "No AI-assisted tool use is recorded for this project."
        zh = "本工程未记录 AI 辅助工具的使用。"
    return {
        "ok": True,
        "statementEn": en,
        "statementZh": zh,
        "evidence": {label: n for label, n in used},
        "toolCallCounts": dict(counts.most_common(20)),
        "humanVerified": verified,
        "venuePolicyNote": "Compare the wording against the venue policy before submission." if args.get("venue_policy") else "",
    }


def _h_dual_view(ctx, args):
    views = [v for v in (args.get("views") or ()) if isinstance(v, dict)]
    if len(views) < 2:
        raise ValueError("至少需要两个独立视角")
    scores = [max(0.0, min(1.0, float(v.get("confidence") or 0.0))) for v in views]
    low = all(s < STOP_LOSS_CONFIDENCE for s in scores)
    reply = getattr(ctx, "reply", None)
    if reply is not None:
        reply.dual_confidence_scores = scores
    return {
        "ok": True,
        "views": [{"label": v.get("label"), "diagnosis": v.get("diagnosis"), "confidence": s} for v, s in zip(views, scores)],
        "stopLoss": low,
        "recommendation": (
            "两个视角都没有把握（均低于 60%）。停止在当前路线上重试，请用户选择备选方案、补充约束或止损。"
            if low else "至少一个视角有把握，可按置信度最高的诊断继续，但保留另一视角作为反证检查。"
        ),
    }


def _h_diagnose(ctx, _args):
    reply = getattr(ctx, "reply", None)
    steps = experience_evolver.RepoMicroSkillStore._normalize_exchange_steps(getattr(reply, "exchanges", None) or ()) if reply else []
    source = "current turn"
    if not steps:
        steps = _project_turn_steps(ctx.project_path, chat=str(getattr(ctx, "chat_id", "") or ""), limit=20)
        source = "recent turns"
    from workbench.trajectory_bench import _step_failed

    fingerprints = Counter(f"{s.get('tool')}:{json.dumps(s.get('args') or {}, sort_keys=True, ensure_ascii=False)}" for s in steps)
    repeats = {fp: n for fp, n in fingerprints.items() if n >= 2}
    streak = longest = 0
    errors: Counter = Counter()
    spills = 0
    for s in steps:
        if _step_failed(s):
            streak += 1
            longest = max(longest, streak)
            errors[re.sub(r"\d+", "#", str(s.get("result") or ""))[:120]] += 1
        else:
            streak = 0
        if '"spilled": true' in str(s.get("result") or ""):
            spills += 1
    failures = sum(errors.values())
    findings, advice = [], []
    if repeats:
        findings.append(f"{len(repeats)} 个完全相同的调用被重复执行")
        advice.append("换一种方法或补充新信息，而不是重复同一调用。")
    if longest >= 3:
        findings.append(f"最长连续失败 {longest} 次")
        advice.append("退回只读规划，写出失败的根本原因假设后再动手。")
    if errors and errors.most_common(1)[0][1] >= 2:
        findings.append(f"同一错误重复出现：{errors.most_common(1)[0][0]}")
        advice.append("先排查这个错误的环境或数据前提。")
    if spills >= 3:
        findings.append(f"{spills} 次大输出被转存")
        advice.append("只读取需要的行区间，避免把大输出整体拉回上下文。")
    return {
        "ok": True,
        "source": source,
        "steps": len(steps),
        "failures": failures,
        "longestFailureStreak": longest,
        "repeatedCalls": repeats,
        "topErrors": dict(errors.most_common(3)),
        "spilledOutputs": spills,
        "healthy": not findings,
        "findings": findings,
        "advice": advice,
    }


def _h_teach(ctx, args):
    if "check_literal" in args:
        from .review_comparison import evaluate_check
        return evaluate_check(ctx.project_path,args["check_literal"],args.get("cases",[]))
    symbol = str(args.get("symbol") or "").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", symbol):
        raise ValueError("symbol 必须是合法的 Python 标识符")
    root = Path(ctx.project_path).resolve()
    name = symbol.rsplit(".", 1)[-1]
    definitions, references = [], []
    word = re.compile(rf"\b{re.escape(name)}\b")
    for py in sorted(root.rglob("*.py"))[:600]:
        rel = py.relative_to(root).as_posix()
        if rel.startswith((".sciauto/", ".git/")) or "/node_modules/" in rel:
            continue
        try:
            src = py.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if name not in src:
            continue
        try:
            tree = ast.parse(src)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
                    definitions.append({"path": rel, "line": node.lineno, "kind": type(node).__name__, "doc": (ast.get_docstring(node) or "")[:300]})
        for lineno, line in enumerate(src.splitlines(), 1):
            if word.search(line) and not line.lstrip().startswith(("def ", "class ", "async def ")) and len(references) < 30:
                references.append({"path": rel, "line": lineno, "text": line.strip()[:160]})
    history = []
    if definitions and (root / ".git").exists():
        try:
            out = subprocess.run(
                ["git", "-C", str(root), "log", "-n", "5", "--format=%h %ad %s", "--date=short", "--", definitions[0]["path"]],
                capture_output=True, text=True, timeout=10,
            )
            history = [ln for ln in out.stdout.splitlines() if ln.strip()]
        except (OSError, subprocess.SubprocessError):
            history = []
    memories = []
    try:
        from workbench.memory_fabric import MemoryFabric

        memories = [{"title": m.get("title"), "claimType": m.get("claim_type")} for m in MemoryFabric(root).search(name, limit=3, record_access=False)]
    except Exception as exc:  # silent-ok: memory store is optional for teaching output
        memories = [{"note": f"memory unavailable: {type(exc).__name__}"}]
    return {
        "ok": True,
        "symbol": symbol,
        "definitions": definitions,
        "references": references,
        "gitHistory": history,
        "relatedMemories": memories,
        "found": bool(definitions or references),
    }


HANDLERS = {
    "sciauto_neighbour_matrix": _h_neighbours,
    "sciauto_ai_disclosure": _h_disclosure,
    "sciauto_dual_view_diagnosis": _h_dual_view,
    "sciauto_diagnose_session": _h_diagnose,
    "sciauto_teach": _h_teach,
}
