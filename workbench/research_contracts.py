"""ResearchFlow 12 autonomous scientific contracts, Idea Challenger & MVE protocol, 5 Carbon-High specialist reviewers, and tamper-evident evidence.v2.zip bundle."""
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import zipfile

from sciauto.json_codec import strict_loads
from . import agent_tools, parallel_subagents

TOOLPACK = "researchflow_suite"

def _rf(cid, title, summary, req_any, req_ms=(), reviewers=()):
    return {"id": cid, "title": title, "summary": summary, "requiredAnySuffix": req_any, "requiredManuscriptSuffix": req_ms, "reviewers": reviewers}


RESEARCHFLOW_CONTRACTS = {k: _rf(k, *v) for k, v in (
    ("workflow", ("全流程闭环科研契约（Workflow）", "从文献近邻查重、选题反证与 MVE、公平基线与消融实验、图表与手稿编译，到 5 专家独立审查与可验证复现包归档。", (".py", ".r", ".ipynb"), (".tex", ".typ", ".md"), ("research-literature", "research-methods", "research-figure-review", "research-manuscript-review", "research-reproducibility"))),
    ("research", ("科学假设分解与实证研究（Research）", "围绕明确科学问题开展可证伪假设检验、对照设计与多源证据交叉验证。", (".py", ".ipynb", ".md"), (), ("research-methods", "research-reproducibility"))),
    ("evidence", ("证据谱系与缺证审计（Evidence）", "建立研究主张到原始数据、实验回执与文献段落的可追溯映射，显式标注缺证缺口。", (".json", ".md"), (), ("research-literature", "research-reproducibility"))),
    ("literature", ("系统文献综述与引文核验（Literature）", "可复现多源检索、去重入库、原文段落核对与逐条 BibTeX 真伪核验。", (".bib", ".json", ".md"), (), ("research-literature",))),
    ("design", ("实验与统计方案预登记（Design）", "定义估计量、独立实验单元、混杂控制、最小可行实验（MVE）与停止判据。", (".md", ".json"), (), ("research-methods",))),
    ("experiment", ("公平基线对比与消融实验（Experiment）", "固定随机种子与评测集划分，执行同预算基线对比、消融实验与统计显著性报告。", (".py", ".r", ".ipynb"), (), ("research-methods", "research-reproducibility"))),
    ("figures", ("发表级科学图件与不确定性（Figures）", "生成源数据绑定的矢量图表、误差棒/分布表示与双面板对比图。", (".svg",), (), ("research-figure-review",))),
    ("reproduction", ("论文与代码独立复现核查（Reproduction）", "从原始脚本与公开数据独立复跑核心指标，量化复现偏差并定位差异根因。", (".py", ".ipynb", ".json"), (), ("research-reproducibility", "research-methods"))),
    ("theory", ("理论推导、引理证明与反例检验（Theory）", "显式列出假设边界、引理依赖链、形式化或数值反例检验与适用域。", (".tex", ".typ", ".md"), (), ("research-methods", "research-manuscript-review"))),
    ("manuscript", ("核心洞察驱动手稿撰写（Manuscript）", "围绕可验证核心科学洞察组织论证，完成引文核验、去 AI 味润色与 PDF 编译检查。", (".tex", ".typ"), (".tex", ".typ"), ("research-manuscript-review", "research-literature", "research-figure-review"))),
    ("revision", ("审稿意见补证与逐点回复（Revision）", "针对审稿人关切补充判别实验，同步修订正文高亮变更并生成有据回复函。", (".tex", ".typ", ".md"), (), ("research-manuscript-review", "research-methods"))),
    ("release", ("投稿与开源发版就绪审计（Release）", "执行提交前全文数值一致性、引文真伪、数据代码可用性声明与 evidence.v2.zip 复现包封存。", (".zip", ".md"), (), ("research-reproducibility", "research-manuscript-review"))),
)}

SPECIALIST_ROLES = {k: {"role": r, "system_prompt": p} for k, r, p in (
    ("research-literature", "文献与近邻查重评审专家 (research-literature)", "你是只读文献与引文证据审查专家。核查最接近前人工作是否遗漏、引用是否真实支撑对应科学主张、是否存在预印本重复计入或断章取义。输出明确 PASS/CONCERN 与证据路径。"),
    ("research-methods", "实验设计与统计方法评审专家 (research-methods)", "你是只读研究设计与统计推断审查专家。核查独立实验单元、随机种子与数据集划分防泄漏、基线公平性、效应量与不确定性区间及阴性结果保留情况。"),
    ("research-figure-review", "科学图表与源数据一致性专家 (research-figure-review)", "你是只读科学图表审查专家。核查图表数值是否与原始脚本/表格精确一致、坐标轴单位与误差线定义是否完整、是否存在视觉截断误导。"),
    ("research-manuscript-review", "手稿核心洞察与一致性评审专家 (research-manuscript-review)", "你是只读全文一致性与核心洞察评审专家。重点审查：(1) 论文是否具备清晰、独立、非平凡的核心科学洞察与机制增量（严厉指出空洞套话或模板堆砌）；(2) 摘要、正文、图表、表格与引文之间的数值和结论是否 100% 一致。"),
    ("research-reproducibility", "代码谱系与可复现性审计专家 (research-reproducibility)", "你是只读可复现性审计专家。核查代码、数据哈希、运行环境、超参数记录与复现脚本闭环程度，指出任何硬编码绝对路径或缺失依赖。"),
)}

LABELS = {
    "sciauto_idea_challenger": "选题近邻查重、独立反证与 MVE 最小实验设计",
    "sciauto_specialist_review": "启动五大只读评审专家（按本工程评审策略选择已获准型号）并行审查",
    "sciauto_export_repro_bundle": "导出并校验 researchflow.cs.evidence.v2 复现包",
    "sciauto_rigor_repro_audit": "生成仓库复现/探索审计包 (repro_outputs 与论文差异记录)",
}

_obj_schema, _s, _arr = agent_tools._obj_schema, agent_tools._s, agent_tools._arr

DESIGN_FIELDS = {
    "independent_unit": "独立实验单元", "measurement": "测量与单位", "proposed_method": "方法",
    "alternative_explanation": "替代解释", "control": "判别对照", "prediction_claim": "主张成立时的预期观察",
    "prediction_alternative": "替代解释成立时的预期观察", "resources": "资源与数据边界", "stop_condition": "停止条件",
}

def idea_design(values):
    if not isinstance(values, dict): raise ValueError("请以字段提交研究设计")
    result = {}
    for key in (*DESIGN_FIELDS, "domain_query"):
        value = values.get(key, "")
        if not isinstance(value, str) or len(value) > 5000: raise ValueError("研究设计字段无效：" + key)
        if value.strip(): result[key] = value.strip()
    return result

SCHEMAS = [
    _obj_schema("sciauto_idea_challenger", "Run closest-neighbour literature check, independent scientific falsification critique, and Minimum Viable Experiment (MVE) protocol design before committing heavy compute.",
                {"title": _s("Candidate research idea title."), "claim": _s("Core scientific hypothesis or novelty claim."),
                 **{k: _s(lbl) for k, lbl in DESIGN_FIELDS.items()}, "domain_query": _s("Optional search keywords for neighbour check.")},
                required=("title", "claim")),
    _obj_schema("sciauto_specialist_review", "Dispatch up to 5 independent read-only specialist review agents (research-literature, research-methods, research-figure-review, research-manuscript-review, research-reproducibility; routed according to the project review policy and the currently admitted catalogue).",
                {"specialists": _arr(_s(), "Specialist IDs or ['all'] for all 5 reviewers."),
                 "paths": _arr(_s(), "Workspace inputs for version-bound review"),
                 "review_id":{"type":"string","description":"Stable review across revisions"},
                 "two_stage_review":{"type":"boolean"},
                 "previous_versions": {"type": "object", "description": "Optional {path: sha256} from the last review; only changed or new paths are reviewed again."},
                 "target_summary": _s("Manuscript, experiment, or figure scope to audit.")},
                required=("specialists", "target_summary")),
    _obj_schema("sciauto_export_repro_bundle", "Package workspace code, data hashes, figures, manuscript, redacted environment metadata, and review receipts into a tamper-evident researchflow.cs.evidence.v2 .zip archive.",
                {"output_path": _s("Workspace-relative output .zip path."), "contract": _s("Contract ID (e.g. 'workflow', 'release').")}),
    _obj_schema("sciauto_rigor_repro_audit", "Generate standardized Rigor reproduction or candidate-exploration artifacts (repro_outputs/SUMMARY.md, SCIENTIFIC_CHANGELOG.md, COMPARABILITY_REPORT.md, byte-preserving ANNOTATED_README.md, and paper-vs-README conflict resolution notes).",
                {"lane": _s("'reproduce' (README-first) or 'explore' (candidate ranking).", enum=["reproduce", "explore"]),
                 "readme_path": _s("Optional workspace README.md path to annotate without altering original bytes."),
                 "target_command": _s("Selected minimal trustworthy inference/evaluation command."),
                 "expected_metric": _s("Documented target metric and tolerance."),
                 "evidence": {"type":"object","description":"Run, step, call, protocol and measurement locators."},
                 "observed_metric": _s("Observed execution metric."),
                 "paper_conflicts": _arr(_s(), "README vs paper protocol discrepancies resolved via paper-context-resolver."),
                 "patches_applied": _arr(_s(), "Conservative non-semantic patches, if any.")},
                required=("lane", "target_command")),
]


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_contract_completion(project_path, contract_id, state_summary=None, *, read_staged=None, evidence_resolver=None, protocol_resolver=None, review_ctx=None, document_reader=None, integrity_inputs=None):
    cid = str(contract_id or "workflow").strip().lower()
    spec = RESEARCHFLOW_CONTRACTS.get(cid)
    if not spec:
        raise ValueError(f"未知的科研契约类型: {cid}")
    if project_path is None or not Path(project_path).is_dir():
        return {"ok": False, "contract": cid, "missing": ["project_workspace"]}
    root = Path(project_path).resolve()
    from .researchflow_evidence import inspect_file, current_input
    summary = state_summary or {}
    missing, files = [], []
    for item in summary.get("inputs", []):
        if inspect_file(root,item["path"],read_staged=read_staged)["sha"] != current_input(summary,item):
            missing.append("输入版本改变：" + item["path"])
    for path, receipt in summary.get("contractArtifacts", {}).items():
        if receipt["run"] != summary.get("id") or receipt["step"] not in summary.get("done", ()) or not receipt.get("call"):
            missing.append("产物没有本轮已执行工具的回执：" + path)
            continue
        try:
            actual = inspect_file(root,path,read_staged=read_staged)
        except (OSError, ValueError, PermissionError) as exc:
            missing.append(str(exc))
            continue
        if actual["bytes"] and actual["sha"] == receipt["sha"]:
            if receipt.get("tool") != "sciauto_idea_challenger":
                files.append(path)
        else:
            missing.append("本轮产物为空或版本改变：" + path)
    req_any = spec["requiredAnySuffix"]
    if req_any and not any(f.lower().endswith(req_any) for f in files):
        missing.append(f"缺少契约要求的实验或工程产物 ({'/'.join(req_any)})")
    req_ms = spec["requiredManuscriptSuffix"]
    if req_ms and not any(f.lower().endswith(req_ms) for f in files):
        missing.append(f"缺少契约要求的手稿产物 ({'/'.join(req_ms)})")
    summary = state_summary or {}
    if summary.get("hallucinatedReferences"):
        missing.append("存在未通过真伪核验的疑似幻觉引文")
    has_release_gate_context = bool(
        review_ctx is not None
        or protocol_resolver is not None
        or evidence_resolver is not None
        or document_reader is not None
        or integrity_inputs is not None
        or any(
            k in summary
            for k in (
                "manuscriptPath",
                "manuscriptText",
                "manifestSha",
                "claimInventory",
                "figuresManifest",
                "contributions",
                "protocol",
            )
        )
    )
    if has_release_gate_context and (cid == "release" or summary.get("claimInventory") or summary.get("figuresManifest")):
        from . import release_gate

        rg = release_gate.validate_manuscript_release_gate(
            root,
            manuscript_path=summary.get("manuscriptPath"), manifest_sha=summary.get("manifestSha"), review_ctx=review_ctx, document_reader=document_reader, integrity_inputs=integrity_inputs,
            manuscript_text=str(summary.get("manuscriptText") or ""),
            claim_inventory=summary.get("claimInventory") or (),
            figures_manifest=summary.get("figuresManifest") or (),
            contributions=summary.get("contributions") or (), protocol=summary.get("protocol"),
            protocol_resolver=protocol_resolver,
            evidence_resolver=evidence_resolver,
        )
        if not rg["passed"]:
            missing.extend(f"放行门禁未通过 ({v['code']}): {v['detail']}" for v in rg["violations"])
    return {"ok": len(missing) == 0, "contract": cid, "checkedFiles": len(files), "missing": missing}


def _tool_idea_challenger(ctx, args):
    from .mcp_providers.search_coverage import source_window

    title = str(args["title"]).strip()
    claim = str(args["claim"]).strip()
    design=idea_design(args)
    missing=[k for k in DESIGN_FIELDS if k not in design]
    query=design.get("domain_query")
    lit=agent_tools._tool_literature_search(ctx,{"query":query,"max_results":5}) if query else {}
    neighbours=source_window(lit.get("papers") or [], 5)
    warnings=lit.get("warnings") or []
    search_status=("not_run" if not query else "partial" if neighbours and (warnings or lit.get("error")) else
                   "unavailable" if warnings or lit.get("error") else "matched" if neighbours else "no_matches")
    method=design.get("proposed_method","待设计")
    independent_unit_check=design.get("independent_unit","待填写独立实验单元")
    nuisance_check=design.get("alternative_explanation","待填写替代解释")
    indistinguishable=bool(design.get("prediction_claim")) and design.get("prediction_claim")==design.get("prediction_alternative")
    ready=not missing and not indistinguishable
    verdict="design_ready" if ready else "needs_input"
    challenges=[{"dimension":DESIGN_FIELDS[k],"question":"待补充："+DESIGN_FIELDS[k]} for k in missing]
    if indistinguishable:challenges.append({"dimension":"对照判别力","question":"两种解释的预期观察相同，请说明如何区分。"})
    decision_rules={"ifSupported":design.get("prediction_claim"),"ifRefuted":design.get("prediction_alternative"),
                    "ifInconclusive":design.get("stop_condition")}
    mve={"mveStage":"exploration","hypothesis":claim,"independentUnit":design.get("independent_unit"),
         "measurement":design.get("measurement"),"discriminatingControl":design.get("control"),
         "alternativeExplanation":design.get("alternative_explanation"),"datasetBoundary":design.get("resources"),
         "selectionHistoryPolicy":"保留每轮设计、实际观察及阴性结果。","decisionRules":decision_rules,
         "stopOrContinueRule":design.get("stop_condition"),"resultStatus":"not_run","designStatus":verdict}
    slug = re.sub(r"[^a-z0-9_-]+", "-", title.lower()).strip("-")[:32] or "candidate"
    signature = hashlib.sha256(json.dumps([ctx.job_id, ctx.call_id, title, claim, design, getattr(ctx,"review_versions",None), lit], ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:16]
    rel_md = f"reports/idea_challenger_{slug}-{signature}.md"
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, rel_md)
    target.parent.mkdir(parents=True, exist_ok=True)
    md_lines = [
        f"# 选题反证与最小可行实验（MVE）评估卡：{title}",
        "",
        f"- **核心主张**：{claim}",
        f"- **拟用方法**：{method}",
        f"- **初步判定**：`{verdict}`",
        f"- **当前实测状态**：`not_run`（设计卡阶段严禁预填预测数值冒充实验结果）",
        "",
        "## 1. 最接近前人工作（Neighbour Check）",
    ]
    md_lines.append(f"- 检索状态：{search_status}；检索警告：{' / '.join(map(str,warnings)) or '无'}")
    for p in neighbours:
        md_lines.append(f"- {p.get('title', 'Untitled')} ({p.get('year', 'n.d.')}) · DOI: `{p.get('doi', '')}`")
    if search_status == "no_matches":
        md_lines.append("- 当前公开检索词未命中直接同名条目，仍须警惕跨领域同构术语。")
    md_lines.extend(["", "## 2. 独立反证质询（Falsification Prompts）"])
    for ch in challenges:
        md_lines.append(f"- **{ch['dimension']}**：{ch['question']}")
    md_lines.extend(["","## 本轮设计"])
    md_lines.extend(f"- {label}：{design.get(key,'待填写')}" for key,label in DESIGN_FIELDS.items())
    if query:md_lines.append("- 本轮检索词："+query)
    before = target.read_bytes() if target.is_file() else b""
    after = "\n".join(md_lines).encode("utf-8")
    target.write_bytes(after)
    agent_tools._record_file_change(ctx, rel_posix, target, before, after)
    return {
        "ok": True,
        "title": title,
        "verdict": verdict,
        "neighbours": neighbours, "searchStatus":search_status, "warnings":warnings,
        "challenges": challenges, "design":design, "designStatus":verdict, "missingFields":missing,
        "independentUnitCheck": independent_unit_check,
        "nuisanceAndGaugeCheck": nuisance_check,
        "mve": mve,
        "reportPath": rel_posix,
    }


def _tool_specialist_review(ctx, args):
    requested = args.get("specialists") or ["all"]
    if "all" in requested:
        keys = list(SPECIALIST_ROLES.keys())
    else:
        keys = [k for k in requested if k in SPECIALIST_ROLES]
    if not keys:
        raise ValueError(f"请选择有效的评审专家标识: {list(SPECIALIST_ROLES.keys())} 或 ['all']")
    target_summary = str(args.get("target_summary") or "审查当前工程核心主张、方法、图表与可复现性").strip()
    from .researchflow_evidence import inspect_file
    bound = getattr(ctx, "review_versions", None)
    paths = list(bound) if bound is not None else args.get("paths", [])
    if not isinstance(paths,list) or len(paths) > 64:
        raise ValueError("评审范围最多 64 个文件")
    records = [inspect_file(ctx.project_path, p, preview=True, read_staged=getattr(ctx, "read_staged", None)) for p in paths]
    versions = {r["path"]:r["sha"] for r in records}
    if bound is not None and (not records or versions != bound):
        raise ValueError("请绑定有效的本轮输入；版本变化后需重新核查")
    # A caller-supplied hash is a hint. Only the host's past review can establish a baseline.
    from . import review_comparison
    comparison=review_comparison.baseline(ctx,records,args.get("review_id"))
    previous = None
    history = Path(ctx.project_path)/".sciauto"/"review_eval_cases.jsonl"
    if bound is None and isinstance(args.get("previous_versions"),dict) and history.is_file():
        for line in reversed(history.read_text(encoding="utf8").splitlines()):
            record=json.loads(line)
            if record.get("chat")==getattr(ctx,"chat_id",None) and record.get("specialists")==keys and record.get("complete"):
                previous={p:h for p,h in record["inputVersions"].items() if args["previous_versions"].get(p)==h}
                break
    unchanged = []
    if isinstance(previous, dict) and previous:
        unchanged = [p for p, sha in versions.items() if previous.get(p) == sha]
        records = [r for r in records if r["path"] not in unchanged]
        versions = {r["path"]: r["sha"] for r in records}
        if not records:
            return {"ok": True, "status": "unchanged", "skippedUnchanged": unchanged, "results": [], "specialistIds": keys,
                    "inputVersions": {}, "versionBound": False}
    specs = [
        {
            "role": SPECIALIST_ROLES[k]["role"],
            "system_prompt": SPECIALIST_ROLES[k]["system_prompt"],
            "review_inputs":records,"two_stage_review":bool(args.get("two_stage_review",False)),
            "objective": f"【专项独立审查对象】\n{target_summary}",
        }
        for k in keys
    ]
    out = parallel_subagents.run_parallel_subagents(ctx, specs, max_workers=min(5, len(specs)))
    if out.get("foldedIntoMainLoop"):
        return dict(out,status="pending_main_review",reviewBaseline=comparison,specialistIds=keys,inputVersions=versions,versionBound=bool(records))
    for key, result in zip(keys,out["results"]):
        if records and (not result.get("readOnlyDb") or not result.get("evidencePolicyPassed") or
                        not any(p in result.get("summary","") for p in versions)):
            result.update(ok=False,error=result.get("error") or result.get("evidencePolicyNote") or "意见缺少实际投递文件的引用")
        result.update(specialistId=key,inputVersions=versions)
        arbitrate_review_findings(ctx.project_path, result, versions)
    out["ok"] = all(row.get("ok") for row in out["results"])
    # Rebuild consensus after version binding and arbitration, so rejected findings never count as agreement.
    out["consensusMatrix"] = parallel_subagents.build_consensus_matrix(
        [r for r in out["results"] if r.get("ok") and r.get("status") != "skipped"])
    _record_review_eval_cases(ctx.project_path, keys, versions, out["results"],chat=getattr(ctx,"chat_id",None))
    return {**out,"reviewBaseline":comparison, "specialistIds":keys,"inputVersions":versions,"versionBound":bool(records),"skippedUnchanged":unchanged}


_REVIEW_LOCATOR_RE = re.compile(r"L(\d+)(?:\s*[-–]\s*L?(\d+))?\s*$")


def _reviewed_text(workspace, rel):
    try:
        target, _ = agent_tools.resolve_workspace_path(Path(workspace), rel)
        if target.is_file() and target.stat().st_size <= 4 * 1024 * 1024:
            return target.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        return None
    return None


def arbitrate_review_findings(workspace, result, versions):
    """False-positive arbiter: a structured finding must point at a reviewed file, and its quote / line locator
    must exist in that file. Findings that fail are removed from the summary (so they never reach the
    consensus matrix) and listed under `arbiter.rejected` with the reason."""
    kept, rejected, checked = [], [], 0
    texts = {}
    for line in str(result.get("summary") or "").splitlines():
        try:
            op = json.loads(line)
        except ValueError:
            op = None
        if not isinstance(op, dict) or not op.get("evidence"):
            kept.append(line)
            continue
        checked += 1
        ev = str(op["evidence"])
        reason = ""
        if ev not in versions:
            reason = "evidence is not one of the reviewed files"
        elif workspace is not None:
            text = texts.setdefault(ev, _reviewed_text(workspace, ev))
            if text is not None:
                quote = str(op.get("quote") or "").strip()
                m = _REVIEW_LOCATOR_RE.search(str(op.get("locator") or ""))
                n_lines = text.count("\n") + 1
                if quote and " ".join(quote.split()) not in " ".join(text.split()):
                    reason = "quoted text does not occur in the reviewed file"
                elif m and max(int(m.group(1)), int(m.group(2) or 0)) > n_lines:
                    reason = f"locator beyond end of file ({n_lines} lines)"
        if reason:
            rejected.append({"finding": op, "reason": reason})
        else:
            kept.append(line)
    result["summary"] = "\n".join(kept)
    result["arbiter"] = {"checked": checked, "rejected": rejected}
    return result


def _record_review_eval_cases(workspace, keys, versions, results, *, chat=None):
    """Append one line per review run to .sciauto/review_eval_cases.jsonl: the reviewed versions, kept findings
    and arbiter rejections, so reviewer precision can be measured over time."""
    if workspace is None:
        return
    path = Path(workspace).resolve() / ".sciauto" / "review_eval_cases.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "specialists": keys,"chat":chat,"complete":bool(results) and all(r.get("ok") for r in results),
        "inputVersions": versions,
        "cases": [
            {
                "specialist": r.get("specialistId"),
                "ok": bool(r.get("ok")),
                "keptFindings": sum(1 for ln in str(r.get("summary") or "").splitlines() if ln.strip().startswith("{")),
                "rejected": (r.get("arbiter") or {}).get("rejected", []),
            }
            for r in results
        ],
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _compute_bundle_digest(file_entries):
    canonical = json.dumps(sorted(file_entries, key=lambda x: x["path"]), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _private_snapshot_member(relative):
    parts = relative.casefold().split("/")
    name = parts[-1]
    if any(p in {".git",".sciauto",".ssh",".aws",".azure",".gnupg",".kube",".docker",".desktop-state",
                 ".sciauto_blind_vault",".sciauto-progress"} for p in parts):
        return True
    if name.startswith(".sciauto-progress-") and name.endswith(".bin"):
        return True
    if name in {".env.example",".env.sample",".env.template"}:
        return False
    return (name == ".env" or name.startswith(".env.") or name.endswith((".pem",".key",".p12",".pfx",".dpapi"))
            or name in {".netrc","_netrc",".npmrc",".pypirc",".envrc",".git-credentials","credentials.json",
                        "secrets.json","id_rsa","id_dsa","id_ed25519","id_ecdsa"})


def _snapshot_members(root,root_key,omitted,parts=(),*,snapshot=True):
    from . import member_io,scoped_handles as fs
    with member_io.directory(root,parts,root_key) as parent:
        for name,flags in sorted(fs.entries(parent)):
            if name in (".",".."):
                continue
            rel = "/".join((*parts,name))
            if _private_snapshot_member(rel):
                omitted.append({"path":rel+("/" if flags & fs.DIRECTORY else ""),"reason":"private configuration"})
            elif flags & fs.DIRECTORY:
                if flags & fs.REPARSE:
                    omitted.append({"path":rel+"/","reason":"linked directory"})
                    continue
                with fs.child_fd(parent,name,share=3) as child:
                    names = {n.casefold() for n,_ in fs.entries(child) if n.casefold() in (".sciauto","pyvenv.cfg")}
                    if ".sciauto" in names:
                        omitted.append({"path":rel+"/","reason":"independent project"})
                        continue
                    if snapshot and (name == "__pycache__" or "pyvenv.cfg" in names):
                        omitted.append({"path":rel+"/","reason":"Python cache or virtual environment"})
                        continue
                    yield from _snapshot_members(root,root_key,omitted,(*parts,name),snapshot=snapshot)
            elif flags & fs.REPARSE:
                raise ValueError("无法验证链接文件：" + rel)
            else:
                yield rel, parent


def export_evidence_bundle(project_root, output_rel=None, contract="workflow", *, run_record=None, after_publish=None, read_staged=None):
    from uuid import uuid4
    target, rel_posix = agent_tools.resolve_workspace_path(project_root,output_rel or f"releases/project-snapshot-{uuid4().hex}.zip")
    if run_record is None and re.fullmatch(r"releases/goal-[^/]+-evidence-v2\.zip",rel_posix,re.I):
        raise ValueError("此路径保留给正式科研运行归档")
    from .identity import directory_key
    from . import member_io
    root = Path(project_root).absolute()
    root_key = directory_key(root)
    from .tool_capabilities import check
    check("sciauto_export_repro_bundle", root)
    from . import hooks
    if target.suffix.lower() != ".zip" or any(fn(rel_posix,root) for fn in
            (hooks._is_raw_protected_rel,hooks._is_host_exec_persistence_rel,hooks._is_control_plane_protected_rel)):
        raise ValueError("复现包须写入普通工程 ZIP 路径")
    required = {}
    omitted = []
    if run_record is not None:
        for row in run_record["required"]:
            if _private_snapshot_member(row["path"]):
                raise ValueError("必需件属于私有配置：" + row["path"])
            arc = row.get("archivePath","workspace/"+row["path"])
            if arc in required and row["sha"] != required[arc]:
                raise ValueError("必需件包含冲突版本：" + row["path"])
            required[arc] = row["sha"]
    target.parent.mkdir(parents=True, exist_ok=True)
    target_resolved = target.resolve()

    import shutil
    from tempfile import NamedTemporaryFile, TemporaryFile
    from sciauto import privacy as _privacy

    check_bytes = _privacy.check_bytes

    included = []
    redacted_env = sorted(k for k in os.environ.keys() if agent_tools._SCRUB_ENV_RE.search(k))
    partial = None
    from .archive_budget import ArchiveBudget
    write_budget = ArchiveBudget()
    staging = TemporaryFile(mode="w+b")
    try:
        with zipfile.ZipFile(staging, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel, parent in _snapshot_members(root,root_key,omitted,snapshot=run_record is None):
                entry = root / rel
                if entry == target_resolved:
                    omitted.append({"path":rel,"reason":"export destination"})
                    continue
                if run_record is not None and "workspace/"+rel not in required:
                    omitted.append({"path":rel,"reason":"outside this run"})
                    continue
                if not run_record and entry.suffix.lower() == ".zip" and "releases" in entry.relative_to(root).parts:
                    omitted.append({"path":rel,"reason":"prior archive"})
                    continue
                arc = "workspace/" + rel
                check_bytes(arc.encode("utf8"))
                digest = hashlib.sha256()
                size = 0
                if len(included) + 2 > write_budget.members:
                    raise ValueError("归档条目超限")
                with member_io.open_file(root,rel,root_key,expected_parent=parent) as live, zf.open(arc,"w",force_zip64=True) as dest:
                    raw = read_staged(rel) if read_staged else None
                    src = io.BytesIO(raw) if raw is not None else live
                    for chunk in write_budget.chunks(src):
                        digest.update(chunk)
                        dest.write(chunk)
                        size += len(chunk)
                included.append({"path":arc, "sha256":digest.hexdigest(), "bytes":size})
            bundle_digest = _compute_bundle_digest(included)
            manifest = {"kind":"run-bundle" if run_record else "project-snapshot","format":"researchflow.cs.evidence.v2", "schemaVersion":2, "createdAt":_utc_now(),
                        "contract":contract, "fileCount":len(included), "bundleDigest":bundle_digest,
                        "redactedEnvKeys":redacted_env, "files":included}
            if run_record:
                from .researchflow_evidence import original_stream
                for item in run_record["required"]:
                    if "archivePath" not in item: continue
                    arc = item["archivePath"]
                    if arc != "inputs/"+item["sha"]+"/"+item["path"]:
                        raise ValueError("原件归档路径无效")
                    h,size = hashlib.sha256(),0
                    if len(included) + 2 > write_budget.members:
                        raise ValueError("归档条目超限")
                    with original_stream(root,item) as src,zf.open(arc,"w",force_zip64=True) as dest:
                        for chunk in write_budget.chunks(src):
                            h.update(chunk); size+=len(chunk); dest.write(chunk)
                    included.append({"path":arc,"sha256":h.hexdigest(),"bytes":size})
            bundle_digest = _compute_bundle_digest(included)
            manifest.update(bundleDigest=bundle_digest,fileCount=len(included))
            observed = {row["path"]:row["sha256"] for row in included}
            problems = [name for name,sha in required.items() if observed.get(name) != sha]
            if problems:
                raise ValueError("复现包必需件缺失或版本不同：" + "、".join(problems))
            manifest["omitted"] = omitted
            if run_record is not None:
                manifest["runRecord"] = run_record
                manifest["runRecordSha256"] = _record_digest(run_record)
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
        staging.seek(0)
        _privacy.check_stream(staging)
        staging.seek(0)
        with NamedTemporaryFile(dir=target.parent, suffix=".partial", delete=False) as published:
            partial = Path(published.name)
            shutil.copyfileobj(staging, published)
        verified = verify_evidence_bundle(partial,expected_record=run_record)
        if not verified["ok"]:
            raise ValueError("复现包自校验失败：" + str(verified))
        if after_publish is None:
            partial.replace(target)
        else:
            from tempfile import TemporaryDirectory
            with TemporaryDirectory(dir=target.parent) as scratch:
                backup = Path(scratch)/"previous"
                if target.exists():
                    shutil.copyfile(target,backup)
                partial.replace(target)
                try:
                    after_publish(target,backup if backup.exists() else None)
                except BaseException:
                    if backup.exists():
                        backup.replace(target)
                    else:
                        target.unlink()
                    raise
    finally:
        staging.close()
        if partial is not None:
            partial.unlink(missing_ok=True)
    return {"ok": True, "kind":"run-bundle" if run_record else "project-snapshot","scientificVerified":run_record is not None,"format": "researchflow.cs.evidence.v2", "bundlePath": rel_posix, "path":rel_posix, "selfVerified":True, "runEvidenceDigest":verified["runEvidenceDigest"], "omitted":omitted, "fileCount": len(included), "bundleDigest": bundle_digest}


def _record_digest(record):
    return hashlib.sha256(json.dumps(record,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def _check_run_members(record, observed):
    if not isinstance(record.get("run"), str) or not record["run"].strip():
        return False
    required = record.get("required")
    if not isinstance(required, list) or not required:
        return False
    files = {}
    for item in required:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            return False
        path,sha = item["path"],item.get("sha")
        if not isinstance(sha, str) or _private_snapshot_member(path):
            return False
        name = "workspace/" + path
        if "archivePath" in item:
            name = "inputs/" + sha + "/" + path
            if item["archivePath"] != name:
                return False
        if name in files and files[name] != sha:
            return False
        files[name] = sha
    return files == {row["path"]:row["sha256"] for row in observed}


def _check_manifest_kind(manifest):
    # Early v2 snapshots did not always carry the optional kind field.
    version = manifest.get("schemaVersion",2)
    if type(version) is not int or version != 2:
        return False
    run = "runRecord" in manifest
    if run != ("runRecordSha256" in manifest) or run and not isinstance(manifest["runRecord"],dict):
        return False
    expected = "run-bundle" if run else "project-snapshot"
    return manifest.get("kind",expected) == expected


def verify_evidence_bundle(zip_path, *, expected_record=None, expected_run_digest=None):
    zfile = Path(zip_path)
    from .archive_budget import ArchiveBudget
    budget = ArchiveBudget()
    if not zfile.is_file():
        return {"ok": False, "error": "不是有效的 ZIP 复现包文件", "tampered": []}
    try:
        from contextlib import ExitStack
        with ExitStack() as stack:
            source = stack.enter_context(zfile.open("rb"))
            if not budget.inspect(source):
                raise ValueError("无效的 ZIP 文件")
            zf = stack.enter_context(zipfile.ZipFile(source))
            infos = zf.infolist()
            budget.preflight(infos)
            raw_names = [info.filename for info in infos]
            names = set(raw_names)
            tampered = []
            if len(raw_names) != len(names):
                seen_n = set()
                for n in raw_names:
                    if n in seen_n and f"duplicate:{n}" not in tampered:
                        tampered.append(f"duplicate:{n}")
                    seen_n.add(n)
            if "manifest.json" not in names:
                return {"ok": False, "error": "缺少 manifest.json", "tampered": ["manifest.json"]}
            try:
                if zf.getinfo("manifest.json").file_size > budget.manifest:
                    raise ValueError("归档清单超限")
                with zf.open("manifest.json") as src:
                    manifest = strict_loads(b"".join(budget.chunks(src,budget.manifest)).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return {"ok": False, "error": f"manifest.json 解析失败: {exc}", "tampered": ["manifest.json"]}
            if not isinstance(manifest, dict) or manifest.get("format") != "researchflow.cs.evidence.v2":
                return {"ok": False, "error": "复现包格式版本不匹配", "tampered": ["manifest.format"]}
            if not _check_manifest_kind(manifest):
                return {"ok":False,"error":"清单版本或归档类型与运行记录不符","tampered":["manifest.kind"]}
            manifest_files = manifest.get("files")
            if (not isinstance(manifest_files,list) or len(manifest_files) > len(infos)
                    or type(manifest.get("fileCount")) is not int or manifest["fileCount"] != len(manifest_files)):
                return {"ok": False, "error": "manifest 文件清单结构或计数不匹配", "tampered": ["manifest.files"]}

            expected_arcs = set()
            observed = []
            for fmeta in manifest_files:
                if not isinstance(fmeta, dict) or not isinstance(fmeta.get("path"), str):
                    tampered.append("manifest.files.invalid_entry")
                    continue
                arc = fmeta["path"]
                if arc in expected_arcs:
                    tampered.append(f"manifest.duplicate:{arc}")
                    continue
                expected_arcs.add(arc)
                if arc not in names:
                    tampered.append(arc)
                    continue
                if not arc.startswith(("workspace/","inputs/")) or any(p in ("",".","..") or ":" in p or "\\" in p for p in arc.split("/")):
                    tampered.append(arc)
                    continue
                h, size = hashlib.sha256(), 0
                with zf.open(arc) as source:
                    for chunk in budget.chunks(source):
                        h.update(chunk)
                        size += len(chunk)
                actual_sha = h.hexdigest()
                observed.append({"path":arc, "sha256":actual_sha, "bytes":size})
                if actual_sha != fmeta.get("sha256") or type(fmeta.get("bytes")) is not int or size != fmeta["bytes"]:
                    tampered.append(arc)

            record = manifest.get("runRecord")
            run_digest = _record_digest([manifest.get("contract"), manifest.get("bundleDigest"), record, manifest.get("omitted")]) if record is not None else None
            if ((expected_record is not None and record != expected_record) or
                (expected_run_digest is not None and run_digest != expected_run_digest)):
                tampered.append("manifest.expectedRun")
            if record is not None:
                if _record_digest(record) != manifest.get("runRecordSha256") or record.get("contract",manifest.get("contract")) != manifest.get("contract"):
                    tampered.append("manifest.runRecord")
                elif not _check_run_members(record, observed):
                    tampered.append("manifest.required")
            unindexed = sorted(names - {"manifest.json"} - expected_arcs)
            for extra_arc in unindexed:
                tampered.append(f"unindexed:{extra_arc}")

            expected_digest = _compute_bundle_digest(observed)
            if expected_digest != manifest.get("bundleDigest") and not tampered:
                tampered.append("manifest.bundleDigest")
    except (OSError, ValueError, RecursionError, zipfile.BadZipFile, NotImplementedError) as exc:
        return {"ok": False, "error": f"损坏的 ZIP 归档: {exc}", "tampered": []}

    return {
        "ok": len(tampered) == 0,
        "format": manifest.get("format"),
        "fileCount": len(manifest_files),
        "bundleDigest": manifest.get("bundleDigest"),
        "tampered": tampered, "runEvidenceDigest":run_digest,
    }


def _tool_export_repro_bundle(ctx, args):
    from uuid import uuid4
    out_rel = str(args.get("output_path") or f"releases/project-snapshot-{uuid4().hex}.zip").strip()
    if not out_rel.lower().endswith(".zip"):
        out_rel += ".zip"
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, out_rel)
    def register(published,backup):
        from . import builtin_harness
        limit = 16*1024*1024
        if published.stat().st_size <= limit and (backup is None or backup.stat().st_size <= limit):
            count = len(ctx.file_changes)
            try:
                agent_tools._record_file_change(ctx,rel_posix,published,backup.read_bytes() if backup else b"",published.read_bytes())
            except BaseException:
                del ctx.file_changes[count:]
                raise
        else:
            with published.open("rb") as src:
                digest = hashlib.file_digest(src,"sha256").hexdigest()
            builtin_harness.notify_workspace_mutation(ctx.project_path,rel_posix,digest)
    return export_evidence_bundle(ctx.project_path,rel_posix,contract=args.get("contract") or "workflow",after_publish=register)


def _tool_rigor_repro_audit(ctx, args):
    lane = str(args.get("lane") or "reproduce").strip()
    out_folder = "repro_outputs" if lane == "reproduce" else "explore_outputs"
    folder, folder_rel = agent_tools.resolve_workspace_path(ctx.project_path, out_folder, allow_root=False)
    if folder.exists():
        from uuid import uuid4
        folder, folder_rel = agent_tools.resolve_workspace_path(ctx.project_path, out_folder+"-"+uuid4().hex)
    cmd = str(args.get("target_command") or "").strip()
    exp_m = str(args.get("expected_metric") or "unspecified").strip()
    obs_m = str(args.get("observed_metric") or "pending").strip()
    conflicts = [str(c) for c in (args.get("paper_conflicts") or [])]
    patches = [str(p) for p in (args.get("patches_applied") or [])]
    from .metric_evidence import assessment
    evidence = assessment(ctx,args.get("evidence"),"reproduction",target=cmd)
    exp_m=evidence.get("expected",exp_m)
    obs_m=evidence.get("observed",obs_m)
    folder.mkdir(parents=True, exist_ok=False)
    result_match = evidence.get("status") == "metric_match"

    summary_md = (
        f"# Rigor {'Reproduction' if lane == 'reproduce' else 'Explore'} Audit Summary\n\n"
        f"- **Lane**: `{lane}`\n"
        f"- **Selected Minimal Target Command**: `{cmd}`\n"
        f"- **Expected Metric**: `{exp_m}`\n"
        f"- **Observed Metric**: `{obs_m}`\n"
        f"- **Verified Result Match**: `{result_match}` (process exit zero alone does not grant result-match)\n"
    )
    changelog_md = "# Scientific Changelog\n\n" + (
        "\n".join(f"- Conservative Patch: {p}" for p in patches) if patches else "- Zero model/loss/metric semantic modifications applied.\n"
    )
    comp_md = "# Comparability & Paper-Context Conflict Report\n\n" + (
        "\n".join(f"- [README vs Paper Discrepancy]: {c}" for c in conflicts)
        if conflicts
        else "- No undocumented deviations between README instructions and primary paper protocol.\n"
    )
    status_obj = {
        "lane": lane,
        "metricStatus": evidence["status"],
        "targetCommand": cmd,
        "expectedMetric": exp_m,
        "observedMetric": obs_m,
        "resultMatch": result_match,
        "evidence": evidence,
        "paperConflicts": conflicts,
        "patchesApplied": patches,
        "recordedAt": _utc_now(),
    }
    written = []
    for fname, content in (
        ("SUMMARY.md", summary_md),
        ("COMMANDS.md", f"```bash\n{cmd}\n```\n"),
        ("SCIENTIFIC_CHANGELOG.md", changelog_md + "\n"),
        ("COMPARABILITY_REPORT.md", comp_md + "\n"),
        ("status.json", json.dumps(status_obj, ensure_ascii=False, indent=2) + "\n"),
    ):
        fpath = folder / fname
        before = fpath.read_bytes() if fpath.is_file() else b""
        after = content.encode("utf-8")
        fpath.write_bytes(after)
        rel = f"{folder_rel}/{fname}"
        agent_tools._record_file_change(ctx, rel, fpath, before, after)
        written.append(rel)

    annotated_roundtrip_ok = None
    if args.get("readme_path"):
        rm_target, _ = agent_tools.resolve_workspace_path(ctx.project_path, args["readme_path"])
        if rm_target.is_file():
            orig_readme = rm_target.read_text(encoding="utf-8")
            marker = f"\n<!-- SCIAUTO_RIGOR_BLOCK_START -->\n> **[Rigor Audit]** Selected target: `{cmd}` · Result match: `{result_match}`\n<!-- SCIAUTO_RIGOR_BLOCK_END -->\n"
            annotated = orig_readme + marker
            stripped = re.sub(r"\n<!-- SCIAUTO_RIGOR_BLOCK_START -->.*?<!-- SCIAUTO_RIGOR_BLOCK_END -->\n", "", annotated, flags=re.S)
            annotated_roundtrip_ok = stripped == orig_readme
            ann_path = folder / "ANNOTATED_README.md"
            before_a = ann_path.read_bytes() if ann_path.is_file() else b""
            after_a = annotated.encode("utf-8")
            ann_path.write_bytes(after_a)
            agent_tools._record_file_change(ctx, f"{folder_rel}/ANNOTATED_README.md", ann_path, before_a, after_a)
            written.append(f"{folder_rel}/ANNOTATED_README.md")

    return {
        "ok": True,
        "lane": lane,
        "outputDir": folder_rel,
        "metricStatus":evidence["status"],
        "evidence": evidence,
        "resultMatch": result_match,
        "annotatedReadmeBytePreserved": annotated_roundtrip_ok,
        "files": written,
    }


HANDLERS = {
    "sciauto_idea_challenger": _tool_idea_challenger,
    "sciauto_specialist_review": _tool_specialist_review,
    "sciauto_export_repro_bundle": _tool_export_repro_bundle,
    "sciauto_rigor_repro_audit": _tool_rigor_repro_audit,
}
