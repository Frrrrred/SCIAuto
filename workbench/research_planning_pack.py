"""Research planning toolpack: submission planning, scholar evaluation, benchmark design audit,
trajectory-to-benchmark export, and a single-variable experiment ledger.

Each tool wraps an existing deterministic engine so the live model can call it; previously these
engines were reachable only from UI RPC handlers.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re

from sciauto import fs_atomic
from workbench import academic_closures, agent_tools, trajectory_bench

TOOLPACK = "research_planning"
_obj_schema, _s, _arr = agent_tools._obj_schema, agent_tools._s, agent_tools._arr
LEDGER_REL = ".sciauto/experiment_ledger.jsonl"

LABELS = {
    "sciauto_study_record": "保存或复核版本化研究设计、最近邻和重复观测",
    "sciauto_submission_planner": "按真实截稿日倒排投稿计划（三时钟核算与冲/稳/保分档）",
    "sciauto_scholar_evaluate": "按 9 维证据锚定量表评估一篇或多篇论文并横向对比",
    "sciauto_benchmark_design_audit": "按 3 项原则与 6 个构建步骤审查自建评测集设计",
    "sciauto_trajectory_bench": "把一次失败与修复导出为判别性评测用例（初始必败、标准解必过）",
    "sciauto_experiment_ledger": "记录单变量实验假设与前后指标，自动判定保留或回滚",
}

SCHEMAS = [
    _obj_schema("sciauto_study_record","Read or revise a study and recompute its evidence.",{"action":_s("read or save"),"id":_s("Study ID"),"study":{"type":"object"},"expectedRevision":{"type":"integer"}}),
    _obj_schema(
        "sciauto_submission_planner",
        "Plan a venue submission backward from a real deadline: compute/writing/review clocks, buffer, milestones, reach/match/safety tiers.",
        {
            "deadline": _s("Local deadline date or ISO instant."),
            "timezone_name":_s("IANA timezone or AoE"),"capacity":{"type":"object"},"feedback_days":{"type":"number"},
            "buffer_days":{"type":"number"},"alternatives":_arr({"type":"object"},"Venue dates and sources"),"deadline_source":{"type":"object"},"as_of":_s("Planning instant"),
            "gpu_hours": {"type": "number", "description": "Remaining sequential GPU hours."},
            "team_size": {"type": "integer", "description": "Number of authors working in parallel."},
            "current_stage": _s("experiments | analysis | writing | review | submission", enum=["experiments", "analysis", "writing", "review", "submission"]),
            "timezone_name":_s("IANA timezone or AoE"),"as_of":_s("Scheduling reference time"),
            "capacity":{"type":"object"},"feedback_days":{"type":"number"},"buffer_days":{"type":"number"},
            "alternatives":_arr({"type":"object"}),"deadline_source":{"type":"object"},
            "tasks": _arr({"type": "object"}, "Optional DAG tasks [{id, hours, depends_on}] for critical-path calculation."),
        },
        required=("deadline",),
    ),
    _obj_schema(
        "sciauto_scholar_evaluate",
        "Evaluate one or more papers on a 9-dimension evidence-anchored rubric; comparative mode ranks them.",
        {
            "papers": _arr(
                {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "notes": {"type": "string"},"paperId":{"type":"string"},
                        "historical":{"type":"object"},"assessments":{"type":"object"},
                        "claims": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["title"],
                },
                "Papers with title, reading notes or abstract, and optional claims to ground.",
            ),
            "mode": _s("comprehensive | targeted | comparative", enum=["comprehensive", "targeted", "comparative"]),
            "dimensions": _arr(_s(), "Dimension ids for targeted mode."),
        },
        required=("papers",),
    ),
    _obj_schema(
        "sciauto_benchmark_design_audit",
        "Audit a self-built benchmark against 3 principles (real distribution, deterministic verifier, anti-gaming holdout) and 6 construction steps.",
        {
            "real_distribution": {"type": "boolean"},
            "deterministic_verifier": {"type": "boolean"},
            "anti_gaming_holdout": {"type": "boolean"},
            "completed_steps": _arr(_s(), "Subset of source_harvest, slice_problem_oracle, containerize_env, verify_fail_to_pass, stratify_difficulty, decontaminate_leakage."),
        },
        required=("real_distribution", "deterministic_verifier", "anti_gaming_holdout"),
    ),
    _obj_schema(
        "sciauto_trajectory_bench",
        "Turn failures into benchmark cases. mine: list past turns where a call failed and a later call to the same tool fixed it. "
        "export: write a case (initial must fail, oracle must pass); pass episode=<index> to slice files from a mined edit episode, "
        "or give initial_files/oracle_files directly.",
        {
            "action": _s("mine | export", enum=["mine", "export"]),
            "episode": {"type": "string", "description": "Stable ID from a scoped decision snapshot."},
            "wrong_files":{"type":"object","description":"Candidate known to be wrong, evaluated in the same environment."},
            "case_id": _s("Case identifier (letters, digits, underscore)."),
            "prompt": _s("Task statement for the benchmark."),
            "initial_files": {"type": "object", "description": "Path -> content before the fix."},
            "oracle_files": {"type": "object", "description": "Path -> content after the fix."},
            "verifier_code": _s("Python verifier; must fail on initial and pass on oracle."),
        },
    ),
    _obj_schema(
        "sciauto_experiment_ledger",
        "Single-variable experiment ledger. record: one hypothesis, one changed variable, before/after metric -> keep or revert. list/summary: read history.",
        {
            "action": _s("record | list | summary", enum=["record", "list", "summary"]),
            "hypothesis": _s("Falsifiable hypothesis tested by this change."),
            "variable": _s("The single variable changed (exactly one)."),
            "metric_name": _s("Metric name."),
            "direction": _s("higher_better | lower_better", enum=["higher_better", "lower_better"]),
            "before": {"type": "number"},
            "after": {"type": "number"},
            "note": _s("Optional note, e.g. seed or commit."),
        },
        required=("action",),
    ),
]


def _h_submission(_ctx, args):
    return academic_closures.plan_submission_schedule(
        deadline=str(args["deadline"]),
        gpu_hours=float(args.get("gpu_hours", 24.0)),
        team_size=int(args.get("team_size") or 1),
        current_stage=str(args.get("current_stage") or "experiments"),
        tasks=args.get("tasks") or (),root=getattr(_ctx,"project_path",None),
        **{k:args[k] for k in ("timezone_name","capacity","feedback_days","buffer_days","alternatives","deadline_source","as_of") if k in args},
    )


def _h_scholar(ctx, args):
    papers = [p for p in (args.get("papers") or ()) if isinstance(p, dict) and str(p.get("title") or "").strip()]
    if not papers:
        raise ValueError("papers 至少需要一篇包含 title 的论文")
    mode = str(args.get("mode") or ("comparative" if len(papers) > 1 else "comprehensive"))
    dims = [str(d) for d in (args.get("dimensions") or ())]
    cards = []
    for p in papers:
        card = academic_closures.build_paper_card(
            ctx.project_path,
            title=str(p["title"]),
            abstract_or_notes=str(p.get("notes") or ""),
            claims=[str(c) for c in (p.get("claims") or ())] or ([str(p["title"])] if not p.get("notes") else ()),
            evaluation_mode="targeted" if mode == "targeted" else "comprehensive",
            target_dimensions=dims,ctx=ctx,paper_id=p.get("paperId",""),assessments=p.get("assessments"),historical=p.get("historical"),
        )
        rubric = card["scholarRubric"]
        dims_list = rubric["dimensions"]
        scored_sum = sum(d["score"] for d in dims_list if isinstance(d.get("score"), (int, float)))
        max_total = sum(int(d.get("maxScore") or 5) for d in dims_list) or 1
        cards.append(
            {
                "title": card["title"],
                "overallScore": rubric["overallScore"],
                "evidenceWeightedScore": round(5.0 * scored_sum / max_total, 2),
                "evaluatedDimensions": rubric["evaluatedDimensions"],
                "dimensions": dims_list,
                "claimEvidence": card["claimEvidence"],"protocol":rubric["protocol"],"paperId":rubric["paperId"],"historical":rubric["historical"],
            }
        )
    ranking = sorted(
        (
            {
                "title": c["title"],
                "evidenceWeightedScore": c["evidenceWeightedScore"],
                "overallScore": c["overallScore"],
                "evaluatedDimensions": c["evaluatedDimensions"],
            }
            for c in cards
        ),
        key=lambda r: (r["evidenceWeightedScore"], r["evaluatedDimensions"]),
        reverse=True,
    )
    return {
        "ok": True,
        "mode": mode,
        "papers": cards,
        "ranking": ranking,
        "note": (
            "Scores come from evidence cues found in the supplied notes. Unscored dimensions count as zero in "
            "evidenceWeightedScore, so thin notes cannot outrank well-documented papers; overallScore averages scored dimensions only."
        ),
    }


def _h_benchmark(_ctx, args):
    return academic_closures.evaluate_benchmark_design(
        real_distribution=bool(args.get("real_distribution")),
        deterministic_verifier=bool(args.get("deterministic_verifier")),
        anti_gaming_holdout=bool(args.get("anti_gaming_holdout")),
        completed_steps=args.get("completed_steps") or (),
    )


def _h_trajectory(ctx, args):
    action = str(args.get("action") or ("export" if args.get("initial_files") else "mine"))
    from . import edit_decisions
    decision=None
    if action=="mine":
        rows=edit_decisions.episodes(ctx)
        return {"ok":True,"episodes":[r["decision"] for r in rows],"count":len(rows)}
    initial, oracle, prompt = args.get("initial_files"), args.get("oracle_files"), args.get("prompt")
    if args.get("episode") is not None:
        row=trajectory_bench.slice_episode_files(ctx.project_path, {"episode":args["episode"]}, ctx=ctx)
        if not row["ok"]:raise ValueError("没有此会话中可回放的决策记录")
        if not args.get("wrong_files"):raise ValueError("历史用例须提供错误解以核验误报")
        initial,oracle,prompt,decision=row["initial_files"],row["oracle_files"],row["prompt"],row["decision"]
    for key, val in (("case_id", args.get("case_id")), ("prompt", prompt), ("verifier_code", args.get("verifier_code"))):
        if not str(val or "").strip():
            raise ValueError(f"export 需要 {key}")
    if not initial or not oracle:
        raise ValueError("export 需要 initial_files/oracle_files 或 episode")
    return trajectory_bench.build_verified_trajectory_case(
        ctx.project_path,
        case_id=str(args["case_id"]),
        prompt=str(prompt),
        initial_files={str(k): str(v) for k, v in dict(initial).items()},
        oracle_files={str(k): str(v) for k, v in dict(oracle).items()},
        verifier_code=str(args["verifier_code"]),wrong_files=args.get("wrong_files"),decision=decision,
    )


_MULTI_VAR_RE = re.compile(r"[,，;；+&]|\band\b|\s和\s|以及")


def _ledger_path(ctx) -> Path:
    if ctx.project_path is None:
        raise ValueError("实验台账需要绑定科研工程目录")
    return Path(ctx.project_path).resolve() / LEDGER_REL


def _read_ledger(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            rows.append(rec)
    return rows


def record_experiment(ctx, args) -> dict:
    hypothesis = str(args.get("hypothesis") or "").strip()
    variable = str(args.get("variable") or "").strip()
    metric = str(args.get("metric_name") or "").strip()
    if not hypothesis or not variable or not metric:
        return {"ok": False, "error": "record 需要 hypothesis、variable 与 metric_name"}
    if _MULTI_VAR_RE.search(variable):
        return {
            "ok": False,
            "error": f"一次只能改一个变量，收到的是 `{variable}`。请拆成多条记录分别验证。",
        }
    try:
        before = float(args["before"])
        after = float(args["after"])
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "error": "before 与 after 必须是数值"}
    direction = str(args.get("direction") or "higher_better")
    if direction not in ("higher_better", "lower_better"):
        return {"ok": False, "error": "direction 只能是 higher_better 或 lower_better"}
    improved = after > before if direction == "higher_better" else after < before
    decision = "keep" if improved else "revert"
    path = _ledger_path(ctx)
    entry_id = len(_read_ledger(path)) + 1
    record = {
        "id": entry_id,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "chat": str(getattr(ctx, "chat_id", "") or ""),
        "hypothesis": hypothesis,
        "variable": variable,
        "metric": metric,
        "direction": direction,
        "before": before,
        "after": after,
        "delta": round(after - before, 10),
        "decision": decision,
        "note": str(args.get("note") or ""),
    }
    fs_atomic.locked_jsonl_append(path, record)
    return {"ok": True, **record, "ledgerPath": LEDGER_REL}


def _h_ledger(ctx, args):
    action = str(args.get("action") or "summary").strip().lower()
    if action == "record":
        return record_experiment(ctx, args)
    rows = _read_ledger(_ledger_path(ctx))
    if action == "list":
        return {"ok": True, "entries": rows[-50:], "total": len(rows)}
    kept = [r for r in rows if r.get("decision") == "keep"]
    by_var: dict[str, dict] = {}
    for r in rows:
        slot = by_var.setdefault(str(r.get("variable")), {"trials": 0, "kept": 0})
        slot["trials"] += 1
        slot["kept"] += int(r.get("decision") == "keep")
    return {
        "ok": True,
        "total": len(rows),
        "kept": len(kept),
        "reverted": len(rows) - len(kept),
        "byVariable": by_var,
        "repeatedVariables": sorted(v for v, s in by_var.items() if s["trials"] >= 3 and s["kept"] == 0),
    }


def _h_study(ctx,args):
    from .study_records import operate
    return operate(ctx,args)


HANDLERS = {
    "sciauto_study_record": _h_study,
    "sciauto_submission_planner": _h_submission,
    "sciauto_scholar_evaluate": _h_scholar,
    "sciauto_benchmark_design_audit": _h_benchmark,
    "sciauto_trajectory_bench": _h_trajectory,
    "sciauto_experiment_ledger": _h_ledger,
}
