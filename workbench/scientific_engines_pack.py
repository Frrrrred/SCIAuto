"""Specialist Toolpack Exposing R21 Executable Scientific Engines (`workbench/scientific_engines_pack.py`)."""
from __future__ import annotations

from workbench import (
    agent_tools,
    autoresearch_runner,
    capability_matrix,
    cli_adapter_factory,
    deep_research_pipeline,
    hypothesis_tree,
    memory_dreamer,
    pilot_judge,
    release_gate,
    sr_screener,
)

TOOLPACK = "scientific_engines"
_obj_schema, _s, _arr = agent_tools._obj_schema, agent_tools._s, agent_tools._arr

LABELS = {
    "sciauto_autoresearch_step": "记录 Autoresearch 基线与候选实验，按既定指标方向比较结果",
    "sciauto_pilot_judge": "执行先导实验耗时真实性核查与 Step 5a/5b 双轨熔断判定",
    "sciauto_release_gate": "执行投稿前主张五级溯源、摘要模拟器禁令与图件哈希新鲜度门禁",
    "sciauto_deep_research": "检索去重文献，用其他论文独立核验每条发现并输出矛盾台账",
    "sciauto_sr_screen": "执行系统综述 RIS/CSV 双规则入排筛查、Cohen's kappa 与 PRISMA 2020 统计",
    "sciauto_cli_factory": "基于 AST 自动提取类/函数/CLI 参数并生成带 --dry-run 的确定性工具封装",
    "sciauto_capability_matrix": "探测当前科研运行环境二进制工具链、Python 库与 SQLite FTS5 能力矩阵",
    "sciauto_hypothesis_tree": "维护五态科研假设思想树并在父假设证伪时自动级联标记子假设待复核",
    "sciauto_memory_reflect": "基于四路 RRF 检索与证伪优先原则综合课题记忆与反例约束",
    "sciauto_async_job": "异步提交耗时科研引擎并立即返回回执、查询状态或读取完成唤醒",
}

SCHEMAS = [
    _obj_schema(
        "sciauto_autoresearch_step",
        "Record a baseline or proposed Autoresearch trial into .sciauto/autoresearch.jsonl and CHANGELOG.md.",
        {
            "trial_id": _s("Unique trial identifier."),
            "role": _s("'baseline' or 'proposed'.", enum=["baseline", "proposed"]),
            "metric_name": _s("Metric name to parse from stdout_text."),
            "benchmark": _s("Dataset or evaluation split used for this metric, e.g. validation or holdout."),
            "higher_is_better": agent_tools._b("Set on the baseline. Candidates inherit its direction."),
            "stdout_text": _s("Experiment stdout or JSON line output."),
            "hypothesis": _s("Scientific hypothesis tested."),
        },
        required=("trial_id", "metric_name", "stdout_text"),
    ),
    _obj_schema(
        "sciauto_pilot_judge",
        "Evaluate pilot run wall-clock plausibility and Step 5a (code bug <=3) vs Step 5b (algorithm <=2) circuit breakers.",
        {
            "evidence": {"type":"object","description":"Run, step, call, protocol and measurement locators"},
            "failure_kind": _s("none | code_bug | algorithm_underperformance"),
            "elapsed_sec": {"type": "number"},
            "expected_min_sec": {"type": "number"},
            "code_bug_retries": {"type": "integer"},
            "algo_adjustments": {"type": "integer"},
        },
        required=(),
    ),
    _obj_schema(
        "sciauto_release_gate",
        "Validate 5-tier claim provenance (forbidding simulator-only claims in Abstract) and figure SHA-256 freshness.",
        {
            "manuscript_text": _s("Manuscript text."),
            "manuscript_path": _s("Project-relative manuscript entry file."),
            "manifest_path": _s("Project-relative release manifest. Its evidence lists and protocol replace inline values."),
            "protocol": {"type":"object","description":"Versioned study protocol path and sha256."},
            "claim_inventory": _arr({"type": "object"}, "List of {id, tier, text, inAbstract, evidence, figures}. Use unique string ids and figure paths."),
            "figures_manifest": _arr({"type": "object"}, "List of {path, sha256}."),
            "contributions": _arr(
                {"type": "object"},
                "List of {type, claimIds, claim}. Bind claimIds to the inventory. Types include new_method/new_dataset/new_benchmark/theory/empirical_finding/system/survey. "
                "Each type is checked for the evidence it needs (ablation, license, contamination check, proof, CI ...).",
            ),
        },
    ),
    _obj_schema(
        "sciauto_deep_research",
        "Run deep literature research: multi-source harvest, 4-tier dedup, propositions verified only against other papers "
        "(corroborated / contradicted / single_source), contradiction ledger. semantic_synthesis=true also asks the model for "
        "citation-free synthesis sentences and checks each one.",
        {
            "topic": _s("Research synthesis topic."),
            "sources": _s("Sources list or 'default'."),
            "semantic_synthesis": {"type": "boolean", "description": "Use the session model to draft synthesis sentences (each is verified)."},
        },
        required=("topic",),
    ),
    _obj_schema(
        "sciauto_sr_screen",
        "Compare two screening rules over RIS/.nbib/CSV records and compute Cohen's kappa + PRISMA 2020 counts.",
        {
            "rule_sets":_arr({"type":"object"},"Two named inclusion/exclusion rule sets"),
            "ris_or_csv_text": _s("Raw RIS, .nbib, or CSV bibliographic export."),
            "inclusion_keywords": _arr(_s(), "Inclusion criteria keywords."),
            "exclusion_keywords": _arr(_s(), "Exclusion criteria keywords."),
            "fulltext_by_doi": {"type": "object", "description": "Optional {doi: full text} for stage-2 full-text eligibility."},
            "fulltext_exclusion_keywords": _arr(_s(), "Full-text exclusion criteria keywords."),
        },
        required=("ris_or_csv_text", "inclusion_keywords"),
    ),
    _obj_schema(
        "sciauto_cli_factory",
        "Generate deterministic JSON-first CLI wrapper and MCP tool schemas from a workspace Python script.",
        {"source_path": _s("Workspace source path"), "action":_s("build, schemas, preview, execute or status"),
         "tool":_s("Bound operation"), "sourceSha256":_s("Expected source digest"),"actionId":_s("Existing receipt ID")},
        required=(),
    ),
    _obj_schema("sciauto_capability_matrix", "Inspect local scientific runtime binaries, Python packages, and SQLite FTS5 support.", {}),
    _obj_schema(
        "sciauto_hypothesis_tree",
        "Manage the 5-state HypothesisThoughtTree (add, transition with cascading needs_revisit, or snapshot).",
        {
            "action": _s("snapshot | add | transition", enum=["snapshot", "add", "transition","restate"]),
            "title": _s("Hypothesis title for add."),
            "parent_id": _s("Optional parent node ID for add."),
            "node_id": _s("Target node ID for transition."),
            "alias_id":_s("Restatement node"),"source":{"type":"object"},"premises":_arr(_s(),"Additional hypotheses"),
            "new_state": _s("unverified | investigating | verified | falsified | needs_revisit"),
            "evidence": _s("Empirical evidence summary."),
        },
        required=("action",),
    ),
    _obj_schema(
        "sciauto_memory_reflect",
        "Synthesize dispositions-aware observations and negative constraints from 4-way RRF memory recall.",
        {"query": _s("Scientific question or topic to reflect on.")},
        required=("query",),
    ),
    _obj_schema(
        "sciauto_async_job",
        "Submit a long-running background engine (e.g. deep_research) for an instant receipt, inspect status/list, or consume completion wakeups.",
        {
            "action": _s("submit | status | list | wakeups", enum=["submit", "status", "list", "wakeups"]),
            "kind": _s("Runner kind for submit, e.g. 'deep_research'."),
            "job_id": _s("Job ID returned by submit, required for status."),
            "job_args": {"type": "object", "description": "Arguments passed to the background runner."},
        },
        required=("action",),
    ),
]


def _h_autoresearch(ctx, args):
    return autoresearch_runner.AutoresearchRunner(ctx.project_path).record_trial(
        trial_id=str(args["trial_id"]),
        role=str(args.get("role") or "proposed"),
        metric_name=str(args["metric_name"]),
        benchmark=args.get("benchmark") or "primary",
        higher_is_better=args.get("higher_is_better"),
        stdout_text=str(args["stdout_text"]),
        hypothesis=str(args.get("hypothesis") or ""),
    )


def _h_pilot(ctx, args):
    from .metric_evidence import assessment
    return pilot_judge.evaluate_pilot_run(
        evidence=assessment(ctx, args.get("evidence"), "pilot"),
        failure_kind=str(args.get("failure_kind") or "none"),
        elapsed_sec=float(args.get("elapsed_sec") or 0.0),
        expected_min_sec=float(args.get("expected_min_sec") or 0.05),
        code_bug_retries=int(args.get("code_bug_retries") or 0),
        algo_adjustments=int(args.get("algo_adjustments") or 0),
    )


def _h_release(ctx, args):
    from .metric_evidence import assessment, frozen_protocol
    from . import manuscript_io, manuscript_scope
    manifest_sha = None
    integrity_inputs = {}
    path = args.get("manuscript_path")
    if args.get("manifest_path"):
        raw = manuscript_io.preview(ctx.project_path,args["manifest_path"],"release-manifest")[2]
        manifest = manuscript_scope.parse_manifest(raw)
        if path and manifest.get("manuscriptPath", path) != path:
            raise ValueError("所选稿件与发布清单不符")
        path = manifest.get("manuscriptPath", path)
        integrity_inputs,manifest_sha = manuscript_scope.supplemental_inputs(ctx.project_path,manifest,manuscript_scope.digest(raw))
    else:
        manifest = dict(claimInventory=args.get("claim_inventory"), figuresManifest=args.get("figures_manifest"),
                        contributions=args.get("contributions"), protocol=args.get("protocol"))
    return release_gate.validate_manuscript_release_gate(
        ctx.project_path,
        manuscript_text=str(args.get("manuscript_text") or ""),
        manuscript_path=path, review_ctx=ctx, manifest_sha=manifest_sha, integrity_inputs=integrity_inputs,
        claim_inventory=manifest.get("claimInventory") or (),
        figures_manifest=manifest.get("figuresManifest") or (),
        contributions=manifest.get("contributions") or (),
        protocol=manifest.get("protocol"), protocol_resolver=lambda ref: frozen_protocol(ctx,ref), evidence_resolver=lambda ref: assessment(ctx,ref,"reproduction"),
    )


def _h_deep_research(ctx, args):
    req = getattr(ctx, "request_fn", None) if args.get("semantic_synthesis") else None
    return deep_research_pipeline.run_deep_research_synthesis(
        ctx.project_path,
        topic=str(args["topic"]),
        sources=args.get("sources") or "default",
        request_fn=req if callable(req) else None,
    )


def _h_sr_screen(_ctx, args):
    return sr_screener.run_systematic_screening(rule_sets=args.get("rule_sets"),
        ris_or_csv_text=str(args["ris_or_csv_text"]),
        inclusion_keywords=args.get("inclusion_keywords") or (),
        exclusion_keywords=args.get("exclusion_keywords") or (),
        fulltext_by_doi=args["fulltext_by_doi"] if isinstance(args.get("fulltext_by_doi"), dict) else None,
        fulltext_exclusion_keywords=args.get("fulltext_exclusion_keywords") or (),
    )


def _h_cli_factory(ctx, args):
    if args.get("action","build")=="build":
        return cli_adapter_factory.build_cli_adapter_bundle(ctx.project_path,source_path=str(args["source_path"]))
    from .bound_cli import bound_action
    project=getattr(ctx,"host_project",None)
    if getattr(ctx,"bound_db",None) is not None and ctx.bound_db.in_transaction and args.get("action")=="execute":
        raise ValueError("CLI 执行须在外层事务提交后派发")
    return bound_action(args,(project,ctx.lease,ctx.guard) if project and ctx.lease else None)


def _h_cap_matrix(_ctx, _args):
    return capability_matrix.inspect_capability_matrix()


def _h_hyp_tree(ctx, args):
    tree = hypothesis_tree.HypothesisThoughtTree(ctx.project_path)
    act = str(args.get("action") or "snapshot").strip().lower()
    if act == "add":
        return {"ok": True, "node": tree.add_node(title=str(args.get("title") or ""), parent_id=args.get("parent_id"),source=hypothesis_tree.message_source(getattr(ctx,"host_project",None),getattr(ctx,"lease",None),getattr(ctx,"chat_id",None),args.get("source")),premises=args.get("premises",[]))}
    if act=="restate":
        return tree.restate(args["node_id"],args["alias_id"])
    if act == "transition":
        return tree.transition_node(str(args.get("node_id") or ""), new_state=str(args.get("new_state") or "investigating"), evidence=str(args.get("evidence") or ""))
    return tree.snapshot()


def _h_mem_reflect(ctx, args):
    return memory_dreamer.reflect_memories(ctx.project_path, query=str(args["query"]))


def _h_async_job(ctx, args):
    from workbench.services import async_jobs

    act = str(args.get("action") or "list").strip().lower()
    if act == "submit":
        return async_jobs.submit(ctx.project_path, str(args.get("kind") or ""), args.get("job_args") if isinstance(args.get("job_args"), dict) else {}, operation=getattr(ctx,"dag_operation",None))
    if act == "status":
        return async_jobs.status(ctx.project_path, str(args.get("job_id") or ""))
    if act == "wakeups":
        return async_jobs.pop_wakeups(ctx.project_path)
    return async_jobs.list_jobs(ctx.project_path)


HANDLERS = {
    "sciauto_autoresearch_step": _h_autoresearch,
    "sciauto_pilot_judge": _h_pilot,
    "sciauto_release_gate": _h_release,
    "sciauto_deep_research": _h_deep_research,
    "sciauto_sr_screen": _h_sr_screen,
    "sciauto_cli_factory": _h_cli_factory,
    "sciauto_capability_matrix": _h_cap_matrix,
    "sciauto_hypothesis_tree": _h_hyp_tree,
    "sciauto_memory_reflect": _h_mem_reflect,
    "sciauto_async_job": _h_async_job,
}
