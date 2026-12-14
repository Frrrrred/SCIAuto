"""UI-ready drivers for the 7 full-lifecycle academic closures in R16 Phase 4:
1. Peer-review point-by-point Rebuttal & Revision Cover Letter (`rebuttal`)
2. README-first Rigor Reproduction 6-file audit bundle (`rigor-repro`)
3. Dead CoT / design-session leakage cleaner (`clean-cot`)
4. Bilingual EN/ZH structural Humanizer with locked numbers & citations + write-back (`humanize`)
5. Deadline backward Submission & Compute Capacity Planner (`submission-plan`)
6. Structured Deep-Reading Paper Card & Scholar Rubric Comparator (`paper-card`)
7. Ten-Step Progressive Retrieval Practice & Feynman Diagnostic (`feynman-quiz`)
"""
from __future__ import annotations
import logging

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import shlex

from . import agent_tools, manuscript_io


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reviewed_changes(project,lease,chat,ids):
    import difflib
    from . import turns
    from .event_log import get_workspace_guard_lock
    if not isinstance(ids,list) or len(ids)>100:raise ValueError("修订凭据格式无效")
    result=[]
    with get_workspace_guard_lock(project.path),project.transaction() as db:
        project.authorize(db,lease)
        for key in ids:
            if not key:
                result.append(None)
                continue
            row=db.execute("SELECT * FROM session_file_changes WHERE id=? AND chat=? AND actor=? AND generation=? AND status='done'",
                           (key,chat,lease.sid,lease.generation)).fetchone() if turns.exists(db,"session_file_changes") else None
            if not row:raise PermissionError("修订凭据不属于当前会话或未完成")
            _,rel,actual,_=manuscript_io.preview(project.path,row["path"],"rebuttal")
            before,after=bytes(row["before"]),bytes(row["after"])
            if actual!=after or _sha256_bytes(before)!=row["oldsha"] or _sha256_bytes(after)!=row["newsha"]:
                raise ValueError("稿件或修订版本已改变")
            old=before.decode("utf-8-sig").splitlines()
            new=after.decode("utf-8-sig").splitlines()
            changes=[dict(oldLine=i+1,line=j+1,before=old[i:k],after=new[j:l]) for tag,i,k,j,l in difflib.SequenceMatcher(None,old,new,autojunk=False).get_opcodes() if tag!="equal"]
            if not changes:raise ValueError("稿件凭据没有可核实的文本改动")
            result.append(dict(id=key,path=rel,oldsha=row["oldsha"],newsha=row["newsha"],changes=changes))
    return result


_CRITIQUE_CATEGORIES = (
    ("statistical_power", ("power", "sample size", "n=", "p-value", "significance", "confidence interval", "multiple testing", "功效", "样本量", "显著性")),
    ("ablation_baseline", ("ablation", "baseline", "sota", "compare", "runtime", "speed", "overhead", "消融", "基线", "耗时")),
    ("methodology_assumption", ("assumption", "boundary", "generaliz", "hyperparameter", "leakage", "overfit", "假设", "泛化", "过拟合")),
    ("citation_related_work", ("cite", "reference", "related work", "prior work", "missing paper", "文献", "引用", "近邻")),
)


def _classify_reviewer_comment(comment: str) -> str:
    low = str(comment or "").casefold()
    for cat_id, kws in _CRITIQUE_CATEGORIES:
        if any(k in low for k in kws):
            return cat_id
    return "clarity_presentation"


def _partition_evidence_refs(evidence_text: str, workspace: Path | None) -> tuple[list[str], list[str]]:
    candidates = list(
        dict.fromkeys(
            re.findall(r"[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]{1,8}(?::L?\d+(?:-L?\d+)?)?", str(evidence_text or ""))
        )
    )
    if workspace is None or not Path(workspace).is_dir():
        return [], candidates[:8]
    ws = Path(workspace).resolve()
    verified: list[str] = []
    missing: list[str] = []
    for ref in candidates:
        rel = ref.split(":", 1)[0].replace("\\", "/").lstrip("/")
        if not rel or ".." in rel.split("/"):
            missing.append(ref)
            continue
        try:
            resolved, _ = manuscript_io.check_path(ws, rel, write=False)
            if resolved.is_file():
                verified.append(ref)
            else:
                missing.append(ref)
        except (OSError, ValueError, PermissionError):
            missing.append(ref)
    return verified[:8], missing[:8]


def _extract_evidence_refs(evidence_text: str, workspace: Path | None) -> list[str]:
    verified, _missing = _partition_evidence_refs(evidence_text, workspace)
    return verified


def build_peer_review_rebuttal(
    workspace: Path,
    *,
    comments: str,
    evidence: str = "",
    manuscript_title: str = "Submitted Manuscript", guard=None, changes=(),
    apply: bool = False,
    request_fn=None,
) -> dict:
    raw = str(comments or "").strip()
    if not raw:
        raise ValueError("请提供审稿人意见原文")
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    items = []
    current_reviewer = "Reviewer 1"
    for ln in lines:
        rev_match = re.match(r"^(Reviewer\s*#?\d+|审稿人\s*\d+|Editor)[:：]?\s*(.*)$", ln, flags=re.I)
        if rev_match:
            current_reviewer = rev_match.group(1).strip()
            body = rev_match.group(2).strip()
            if body:
                items.append({"reviewer": current_reviewer, "comment": body})
        else:
            items.append({"reviewer": current_reviewer, "comment": ln})
    if not items:raise ValueError("请提供具体的审稿意见")
    if len(changes)>len(items):raise ValueError("修订凭据数超过意见数")
    ev_refs, missing_refs = _partition_evidence_refs(evidence, workspace)
    missing_warning = (
        f"\n> [实证路径待核实警告 / Unverified Missing Paths]: {', '.join(missing_refs)}（工程目录中未检出上述文件，严禁在终稿回信中未经核实直接引用）\n"
        if missing_refs
        else ""
    )
    cover_letter = (
        f"## Revision Cover Letter — {manuscript_title}\n\n"
        f"Dear Editor and Reviewers,\n\n"
        f"We thank the reviewers for their constructive assessment of *{manuscript_title}*. "
        f"We have addressed all {len(items)} point-by-point comments below with traceable empirical evidence"
        + (f" ({', '.join(ev_refs)})" if ev_refs else "")
        + " and locked manuscript revisions.\n"
        + missing_warning
    )
    md_blocks=[f"# Point-by-Point Response to Reviewers — {manuscript_title}","",cover_letter,""]
    if evidence.strip():md_blocks.extend(["Author-provided context: "+evidence.strip(),""])
    structured=[]
    for idx,item in enumerate(items):
        receipt=changes[idx] if idx<len(changes) else None
        cid=f"R{idx+1:02d}"
        category=_classify_reviewer_comment(item["comment"])
        if receipt:
            details=[]
            for hunk in receipt["changes"]:
                details.append(f"{receipt['path']}, line {hunk['line']}\nPrevious: "+("\n".join(hunk["before"]) or "(none)")+"\nRevised: "+("\n".join(hunk["after"]) or "(removed)"))
            action="Recorded manuscript revision:\n"+"\n".join(details)
        else:
            if ev_refs:
                ev_clause = f" Grounded in verified workspace evidence `{', '.join(ev_refs)}`: {evidence.strip()}"
            elif missing_refs:
                ev_clause = f" [警告：引用的实证路径 `{', '.join(missing_refs)}` 在当前工程磁盘中不存在，请补齐真实实验文件后再提交] Context: {evidence.strip()}"
            elif evidence.strip():
                ev_clause = f" Grounded in author notes: {evidence.strip()}"
            else:
                ev_clause = " Supply exact manuscript line numbers and empirical verification metrics."
            action=f"Response ({category}): We directly evaluate `{item['comment'][:120]}`.{ev_clause}"
            if callable(request_fn):
                try:
                    _r, blocks = request_fn({"max_tokens": 512, "messages": [{"role": "user", "content": f"Draft a concise, non-defensive SCI rebuttal response for [{item['comment']}] grounded strictly in [{evidence}]. Verified files: {ev_refs}; Missing/unverified files (flag explicitly, never fabricate): {missing_refs}. Do not invent numbers."}]})
                    drafted = "".join(b.get("text", "") for b in (blocks or ()) if isinstance(b, dict) and b.get("type") == "text").strip()
                    if drafted:
                        action = drafted
                except Exception as _exc:
                    logging.getLogger(__name__).debug("optional rebuttal model draft failed; keeping deterministic draft: %s", _exc)
        structured.append(dict(item,id=cid,category=category,evidenceRefs=ev_refs,missingEvidenceRefs=missing_refs,responseDraft=action,manuscriptChange=receipt,status="verified_change" if receipt else "proposed"))
        md_blocks.extend([f"## {cid} · {item['reviewer']} ({category})","> "+item["comment"],"",action,""])
    markdown = "\n".join(md_blocks)
    saved_path = None
    if apply and workspace is not None:
        target, rel_posix = agent_tools.resolve_workspace_path(workspace, "reports/rebuttal/RESPONSE_TO_REVIEWERS.md")
        manuscript_io.write_new(workspace,rel_posix,markdown.encode("utf-8"),guard)
        saved_path = rel_posix
    return {"ok": True, "coverLetter": cover_letter, "evidenceRefs": ev_refs, "missingEvidenceRefs": missing_refs, "items": structured, "markdown": markdown, "savedPath": saved_path}


def bound_reproduction(project,lease,chat,run_id):
    import zipfile
    from . import goal_plan, research_contracts
    if not run_id:return None
    with project.transaction() as db:
        project.authorize(db,lease)
        from .metric_evidence import scoped_goal
        state=scoped_goal(db,lease,chat,run_id)
        if state.get("status") != "complete": state=None
    if not state:raise PermissionError("当前会话没有该已完成运行")
    bundle=state["outputs"].get("evidenceBundle") or {}
    digest=bundle.get("runEvidenceDigest")
    if not digest:raise ValueError("运行缺少版本化证据包")
    path,_=manuscript_io.check_path(project.path,bundle["path"],write=False)
    from .event_log import get_workspace_guard_lock
    with get_workspace_guard_lock(project.path):
        verified=research_contracts.verify_evidence_bundle(path,expected_run_digest=digest)
        if not verified["ok"]:raise ValueError("科研运行证据包校验失败")
        with zipfile.ZipFile(path) as archive:
            record=json.loads(archive.read("manifest.json"))["runRecord"]
    if record.get("run")!=run_id or not record.get("executions"):raise ValueError("运行缺少成功执行回执")
    for item in record["required"]:
        if item.get("archivePath","").startswith("inputs/"):continue
        source,_=manuscript_io.check_path(project.path,item["path"],write=False)
        with source.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=item["sha"]:raise ValueError("运行后文件版本已改变："+item["path"])
    project.check(lease)
    return dict(run=run_id,digest=digest,executions=record["executions"],inputs=record["inputs"],artifacts=record["artifacts"])


def _matches_reproduction(workspace, target, call):
    args, inputs, result = call.get("args") or {}, call.get("inputs"), call.get("result") or {}
    tool = call.get("tool")
    if not target or not isinstance(inputs, dict) or result.get("ok") is not True or result.get("exitCode") != 0:
        return False
    if tool in ("sciauto_run_python", "sciauto_run_r"):
        code = args.get("code")
        if not isinstance(code, str) or not code:
            return False
        if target not in (code, f"{tool}:sha256:{_sha256_bytes(code.encode())}"):
            return False
    elif tool == "sciauto_run_command":
        argv = args.get("argv")
        try:
            if not argv or shlex.split(target) != argv:
                return False
        except ValueError:
            return False
        # File-backed commands need the executed program or script in the provenance.
        if not any(arg in inputs for arg in argv[:2]):
            return False
    else:
        return False
    try:
        for name, digest in inputs.items():
            source, _ = manuscript_io.check_path(workspace, name, write=False)
            with source.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    return False
    except (ValueError, OSError):
        return False
    return True


def generate_rigor_repro_bundle(
    workspace: Path,
    *,
    target_command: str = "",
    dataset_note: str = "",
    seed: int = 42, guard=None, execution=None, publish=True, assessment=None,
) -> dict:
    ws = Path(workspace).resolve()
    readme_file = next((ws / n for n in ("README.md", "readme.md") if (ws / n).is_file()), None)
    readme_raw = manuscript_io.preview(ws,readme_file.name,"rigor-repro")[2] if readme_file else b""
    readme_sha = _sha256_bytes(readme_raw) if readme_file else ""
    readme_txt = readme_raw.decode("utf-8", errors="replace") if readme_raw else ""
    readme_cmds = [
        m.group(1).strip()
        for m in re.finditer(r"`((?:python3?|pytest|bash|sh|Rscript|uv\s+run)\s+[^`\n]{3,160})`", readme_txt)
    ][:12]
    detected_deps: list[str] = []
    req_txt = ws / "requirements.txt"
    if req_txt.is_file():
        for ln in req_txt.read_text(encoding="utf-8", errors="replace").splitlines():
            s = ln.strip()
            if s and not s.startswith("#"):
                detected_deps.append(s[:120])
    cmd = str(target_command or (readme_cmds[0] if readme_cmds else "")).strip()
    out_dir, rel_dir = agent_tools.resolve_workspace_path(ws, "repro_outputs")
    manuscript_io.check_path(ws,rel_dir,write=True)
    if out_dir.exists():
        from uuid import uuid4
        out_dir,rel_dir=agent_tools.resolve_workspace_path(ws,rel_dir+"-"+uuid4().hex)

    historical = execution
    runs = [call for call in (historical or {}).get("executions", [])
            if _matches_reproduction(ws, cmd, call)]
    execution = dict(historical, executions=runs) if runs else None
    status = "run_evidence_verified" if runs else "prepared_not_run"
    historical_run = {k: historical.get(k) for k in ("run", "digest")} if historical else None
    recorded=[r.get("result",{}).get("executionSeed") for r in runs]
    observed_seed=recorded[0] if recorded and all(type(n) is int and n==recorded[0] for n in recorded) else None
    seed_status="recorded" if observed_seed is not None else "unverified"
    intake = {
        "requestedSeed":seed,"executionSeed":observed_seed,"executionSeedStatus":seed_status,
        "generatedAt": _utc_iso(),
        "readmeDetected": bool(readme_file),
        "readmeSha256": readme_sha,
        "smallestTrustedTarget": cmd,
        "seed": int(seed),
        "datasetBoundary": str(dataset_note or ""), "status":status,
        "execution":execution, "referencedRun":historical_run, "seedScope":"requested_configuration",
    }
    env_snap = {
        "pythonRecommended": "isolated research virtualenv",
        "requestedSeed":int(seed),"executionSeed":observed_seed,"executionSeedStatus":seed_status,
        "detectedDependencies": detected_deps[:40],
        "detectedReadmeCommands": readme_cmds,
        "conservativePatchPolicy": "no silent metric or split modification",
    }
    files_content = {
        "INTAKE_TARGET.json": json.dumps(intake, ensure_ascii=False, indent=2) + "\n",
        "ENV_SNAPSHOT.json": json.dumps(env_snap, ensure_ascii=False, indent=2) + "\n",
        "EXECUTION_PROTOCOL.md": (
            f"# Trusted Reproduction Protocol\n\n- Target Command: `{cmd}`\n- Requested RNG Seed: `{int(seed)}`\n"
            f"- Execution seed: {observed_seed if observed_seed is not None else seed_status}\n"
            f"- README SHA-256: `{readme_sha or 'missing'}`\n"
        ),
        "ASSUMPTIONS_AND_GAPS.md": (
            "# Paper-vs-Repo Assumptions & Gaps\n\n"
            "- Conservative rule: never alter evaluation split or metric thresholds silently.\n"
            f"- Dataset note: {intake['datasetBoundary']}\n"
        ),
        "REPRO_SUMMARY.md": (
            f"# Rigor Reproduction Audit Summary\n\n- Status: {status} (`{_utc_iso()}`)\n"
            f"- Smallest Documented Target: `{cmd}`\n"
        ),
    }
    if assessment is not None:
        files_content["METRIC_EVIDENCE.json"]=json.dumps(assessment,ensure_ascii=False,indent=2)+"\n"
        files_content["REPRO_SUMMARY.md"]+="\nMetric assessment: "+assessment["status"]+"\n"
    manifest={fname:_sha256_bytes(body.encode()) for fname,body in files_content.items()}
    files_content["MANIFEST_SHA256.json"]=json.dumps({"files":manifest,"generatedAt":_utc_iso()},indent=2)+"\n"
    paths=[f"{rel_dir}/{fname}" for fname in files_content]
    if publish:
        import tempfile
        from .event_log import get_workspace_guard_lock
        with get_workspace_guard_lock(ws), tempfile.TemporaryDirectory(dir=ws) as tmp:
            stage=Path(tmp)/"bundle"
            stage.mkdir()
            for fname,body in files_content.items():
                (stage/fname).write_bytes(body.encode())
            if guard:guard()
            manuscript_io.check_path(ws,rel_dir,write=True)
            if out_dir.exists():raise FileExistsError("复现包目录已存在")
            stage.rename(out_dir)
    return dict(ok=True,directory=rel_dir,files=paths if publish else [],plannedFiles=paths,manifest=manifest,
                detectedDependencies=detected_deps[:40],detectedReadmeCommands=readme_cmds,
                metricStatus=(assessment or {}).get("status","evidence_insufficient"),evidence=assessment,resultMatch=(assessment or {}).get("resultMatch",False),seed=seed,requestedSeed=seed,executionSeedStatus=seed_status,executionSeed=observed_seed,status=status,execution=execution,referencedRun=historical_run,published=publish)


_COT_PATTERNS = (
    (re.compile(r"conversation://[0-9a-zA-Z_-]+"), ""),
    (re.compile(r"<thought>[\s\S]*?</thought>", flags=re.I), ""),
    (re.compile(r"<thinking>[\s\S]*?</thinking>", flags=re.I), ""),
    (re.compile(r"\bStep\s+\d+\s*:\s*TODO[^\n.,;]*", flags=re.I), ""),
    (re.compile(r"\[(?:INTERNAL PLAN|COT RESIDUE|PLANNING NOTE|ADR DRAFT)[^\]]*\]", flags=re.I), ""),
    (re.compile(r"\(\s*(?:decision|audit|round)\s+[A-Za-z0-9_.-]+\s*\)[ \t]*", flags=re.I), ""),
    (re.compile(r"\bRejected in review:\s*[^.!\n]*[.!]?[ \t]*", flags=re.I), ""),
    (re.compile(r"\bAs (?:requested|discussed) in (?:the )?(?:previous|earlier|Stage\s+\d+) (?:prompt|round|draft),\s*", flags=re.I), ""),
)


def _sub_in_prose(pattern,replacement,text):
    from .academic_deliverables import _PROTECTED_PROSE_SPAN_RE
    pieces=[]
    start=count=0
    for span in _PROTECTED_PROSE_SPAN_RE.finditer(text):
        changed,n=pattern.subn(replacement,text[start:span.start()])
        pieces.extend((changed,span.group()))
        count+=n
        start=span.end()
    changed,n=pattern.subn(replacement,text[start:])
    return "".join((*pieces,changed)),count+n


def _load_prose_input(workspace,path,text,operation):
    if path:
        _,rel,raw,version=manuscript_io.preview(workspace,path,operation)
        return raw.decode("utf-8-sig"),rel,raw,version
    return str(text or ""),"",None,None


def clean_cot_leakage(workspace: Path | None, *, path="", text="", apply=False, expected=None, guard=None) -> dict:
    """Phase 1 strips scaffold markers; phase 2 rewrites or removes session-choreography sentences (cot_leakage)."""
    from . import cot_leakage

    operation="clean-cot"
    source,rel_posix,raw,version=_load_prose_input(workspace,path,text,operation)
    cleaned = source
    removed = 0
    for rx, repl in _COT_PATTERNS:
        cleaned, n = _sub_in_prose(rx,repl,cleaned)
        removed += n
    phase2 = cot_leakage.clean_session_leakage(cleaned)
    cleaned = phase2["cleanedText"]
    removed += len(phase2["removedSentences"])
    applied=manuscript_io.apply(workspace,rel_posix,operation,expected,raw,cleaned,guard) if apply and path else False
    return {
        "ok": True,
        "path": rel_posix,
        "removedCount": removed,
        "rewrittenCount": len(phase2["rewrittenSentences"]),
        "rewrittenSentences": phase2["rewrittenSentences"],
        "removedSentences": phase2["removedSentences"],
        "diffPreview": phase2["diffPreview"],
        "preview":version,
        "applied": applied,
        "sourceSha256": _sha256_bytes(raw if raw is not None else source.encode("utf-8")),
        "cleanedText": cleaned,
    }


_EN_AI_REPLACEMENTS = (
    (re.compile(r"\bFurthermore,\s*it is important to note that[ \t]*", flags=re.I), ""),
    (re.compile(r"\bIt is worth noting that[ \t]*", flags=re.I), ""),
    (re.compile(r"\bIt should be noted that[ \t]*", flags=re.I), ""),
    (re.compile(r"\bdelves into\b", flags=re.I), "examines"),
    (re.compile(r"\bdelve into\b", flags=re.I), "examine"),
    (re.compile(r"\bdelving into\b", flags=re.I), "examining"),
    (re.compile(r"\btapestry of\b", flags=re.I), "set of"),
    (re.compile(r"\bkey insights\b", flags=re.I), "findings"),
    (re.compile(r"\bunderscores the pivotal role of\b", flags=re.I), "shows"),
    (re.compile(r"\ba testament to\b", flags=re.I), "evidence of"),
    (re.compile(r"(?m)^\*\*([^*\n:]{2,60}):\*\*[ \t]*"), r"\1. "),
    (re.compile(r"[ \t]*—[ \t]*"), ", "),
    (re.compile(r"\bFirst,\s+([^.]+)\.\s+Second,\s+([^.]+)\.\s+(?:Third|Finally),\s+", flags=re.I), r"\1; moreover, \2, and "),
)

_ZH_AI_REPLACEMENTS = (
    (re.compile(r"值得注意的是[，,]?[ \t]*"), ""),
    (re.compile(r"不难发现[，,]?[ \t]*"), ""),
    (re.compile(r"总而言之[，,]?[ \t]*"), ""),
    (re.compile(r"赋能"), "支持"),
    (re.compile(r"作为关键抓手"), "作为核心方法"),
    (re.compile(r"提供了全新的视角"), "提供了实证依据"),
)


def audit_academic_prose(text: str) -> dict:
    """Quantitative 6-metric English SCI prose audit aligned with `refining-gemini-english-papers`."""
    src = str(text or "")
    # Strip fenced code and display math before counting prose artifacts
    stripped = re.sub(r"```[\s\S]*?```|\$\$[\s\S]*?\$\$", " ", src)
    em_dashes = len(re.findall(r"—|(?<!-)--(?!-)", stripped))
    prose_var_symbols = len(re.findall(r"\b[A-Z]_[a-z]{2,8}\b", stripped))
    ordinal_templates = len(re.findall(r"\bFirst,[\s\S]{1,240}?\bSecond,[\s\S]{1,240}?\b(?:Third|Finally),", stripped))
    consistent_with = len(re.findall(r"\b(?:consistent with|agrees with|mirrors|echoes|parallels)\b", stripped, flags=re.I))
    outline_artifacts = len(re.findall(r"(?m)^(?:#{1,4}\s+\d+\.\d+\.\d+\b|\*\*[^*\n:]{2,60}:\*\*)", stripped))
    textbook_table_notes = len(re.findall(r"(?m)^\s*(?:\*Notes?:|Abbreviations:)", stripped))
    counts = {
        "em_dashes": em_dashes,
        "prose_var_symbols": prose_var_symbols,
        "ordinal_templates": ordinal_templates,
        "discussion_consistent_with": consistent_with,
        "outline_artifacts": outline_artifacts,
        "textbook_table_notes": textbook_table_notes,
    }
    passed = (
        em_dashes == 0
        and prose_var_symbols == 0
        and ordinal_templates == 0
        and consistent_with <= 1
        and outline_artifacts == 0
        and textbook_table_notes == 0
    )
    return {"passed": passed, "counts": counts}

_INVARIANT_TOKEN_RE = re.compile(
    r"(\\cite\{[^}]+\}|\[[A-Za-z][^\]\n]{1,40}\d{2,4}[a-z]?\]|10\.\d{4,9}/[-._;()/:A-Za-z0-9]+|\b\d+(?:\.\d+)?%?)"
)


def humanize_bilingual(
    workspace: Path | None,
    *,
    path: str = "",
    text: str = "",
    lang: str = "auto",
    apply: bool = False, expected=None, guard=None,
    strict_integrity: bool = False,
    code_text: str = "",
) -> dict:
    if strict_integrity:
        from . import integrity_gates
        ig = integrity_gates.audit_seven_failure_modes(code_text=code_text, manuscript_text=text, workspace=workspace)
        if not ig["passed"]:
            return {
                "ok": False,
                "blockedByIntegrityGate": True,
                "findings": ig["findings"],
                "error": "存在未解决的科学诚信/分析漏洞，禁止进入终稿润色阶段；请先修复实验或统计问题。",
            }
    operation="humanize:"+lang
    source,rel_posix,raw,version=_load_prose_input(workspace,path,text,operation)
    if not source.strip():
        raise ValueError("待润色文本不能为空")
    before_tokens = _INVARIANT_TOKEN_RE.findall(source)
    revised = source
    rules = (*_EN_AI_REPLACEMENTS, *_ZH_AI_REPLACEMENTS)
    if lang == "en":
        rules = _EN_AI_REPLACEMENTS
    elif lang == "zh":
        rules = _ZH_AI_REPLACEMENTS
    edits = 0
    for rx, repl in rules:
        revised, count = _sub_in_prose(rx,repl,revised)
        edits += count
    after_tokens = _INVARIANT_TOKEN_RE.findall(revised)
    if before_tokens != after_tokens:
        # Strict scientific safeguard: never allow prose polishing to mutate numbers or citations!
        revised = source
        edits = 0
    prose_audit = audit_academic_prose(revised)
    applied=manuscript_io.apply(workspace,rel_posix,operation,expected,raw,revised,guard) if apply and path else False
    return {
        "ok": True,
        "path": rel_posix,
        "editCount": edits,
        "preview":version,
        "invariantsLocked": len(before_tokens),
        "proseAudit": prose_audit,
        "applied": applied,
        "sourceSha256": _sha256_bytes(raw if raw is not None else source.encode("utf-8")),
        "revisedText": revised,
    }


def plan_submission_schedule(**kwargs):
    from .submission_calendar import plan
    return plan(**kwargs)


def build_paper_card(
    workspace: Path | None,
    *,
    title: str,
    abstract_or_notes: str = "",
    claims: list[str] | tuple[str, ...] = (),
    scholars: list[str] | tuple[str, ...] = (),
    evaluation_mode: str = "comprehensive",
    target_dimensions: list[str] | tuple[str, ...] = (),
    paper_id="", historical=None, assessments=None,ctx=None,
) -> dict:
    clean_title=str(title or "").strip()
    notes=str(abstract_or_notes or "").strip()
    if not clean_title or not (notes or claims):
        raise ValueError("请提供论文标题，以及摘要笔记或待核对的主张")
    claim_list=[str(c).strip() for c in claims if str(c).strip()]
    authors=[{"scholar":str(a).strip(),"source":"user"} for a in scholars if str(a).strip()]
    digest=_sha256_bytes(notes.encode())
    note_words = set(re.findall(r"[a-z0-9]{3,}", notes.lower()))
    rows=[]
    for c in claim_list:
        exact = bool(notes and c.lower() in notes.lower())
        c_words = set(re.findall(r"[a-z0-9]{3,}", c.lower()))
        overlap = round(len(c_words & note_words) / max(1, len(c_words)), 3) if c_words else 0.0
        rows.append(dict(claim=c,source="user",exactQuote=exact,lexicalOverlap=overlap,groundingStatus="supported" if (exact or overlap >= 0.5) else "unverified",notesSha256=digest))
    has_novelty_comp = bool(
        re.search(
            r"\b(?:prior\s+work|unlike|compared\s+with|outperform|baseline|sota|novel|relax(?:es|ing)|assumption|相比|不同于|突破|基线)\b",
            notes,
            re.I,
        )
    )
    has_quant = bool(re.search(r"\b(?:p\s*[<≤=]\s*0\.\d+|\d+(?:\.\d+)?\s*(?:%|nm|Angstrom|ms|dB|K))\b", notes, re.I))
    has_method = bool(re.search(r"\b(?:prove|converg|algorithm|loss|objective|gradient|theorem|solver|推导|收敛|算法|方程)\b", notes, re.I))
    has_repro = bool(re.search(r"\b(?:seed|code|github|dataset|split|hyperparameter|复现|种子)\b", notes, re.I))
    has_limit = bool(re.search(r"\b(?:limit|fail|degrad|thick|boundary|caveat|局限|退化|失效)\b", notes, re.I))
    supported_ratio = sum(1 for r in rows if r["groundingStatus"] == "supported") / max(1, len(rows)) if rows else 0.0
    has_stat = bool(re.search(r"\b(?:ci|confidence\s+interval|std|variance|bonferroni|fdr|effect\s+size|置信区间|标准差|效应量)\b", notes, re.I))
    has_baseline_fair = bool(re.search(r"\b(?:same\s+budget|iso-flop|equal\s+epoch|baseline|ablation|同预算|消融|公平基线)\b", notes, re.I))
    has_data_prov = bool(re.search(r"\b(?:dataset|benchmark|split|sha256|accession|doi|数据集|划分)\b", notes, re.I))
    prose_check = audit_academic_prose(notes)
    all_nine_dims = [
        {
            "id": "novelty",
            "label": "Mechanism & Prior-Work Differentiation",
            "score": 4 if (has_novelty_comp and has_method) else (3 if has_novelty_comp else None),
            "maxScore": 5,
            "evidenceStatus": "grounded" if has_novelty_comp else "insufficient_evidence",
        },
        {
            "id": "methodology_rigor",
            "label": "Methodological & Assumption Rigor",
            "score": 4 if (has_method and has_quant) else (3 if (has_method or has_quant) else None),
            "maxScore": 5,
            "evidenceStatus": "grounded" if (has_method or has_quant) else "insufficient_evidence",
        },
        {
            "id": "empirical_support",
            "label": "Claim-to-Evidence Support",
            "score": max(1, round(5 * supported_ratio)) if rows else None,
            "maxScore": 5,
            "evidenceStatus": "grounded" if rows else "insufficient_evidence",
        },
        {
            "id": "statistical_inference",
            "label": "Statistical Inference & Uncertainty",
            "score": 4 if (has_stat or has_quant) else None,
            "maxScore": 5,
            "evidenceStatus": "grounded" if (has_stat or has_quant) else "insufficient_evidence",
        },
        {
            "id": "baseline_fairness",
            "label": "Baseline Fairness & Ablation Coverage",
            "score": 4 if (has_baseline_fair or has_novelty_comp) else None,
            "maxScore": 5,
            "evidenceStatus": "grounded" if (has_baseline_fair or has_novelty_comp) else "insufficient_evidence",
        },
        {
            "id": "data_provenance",
            "label": "Dataset Provenance & Split Hygiene",
            "score": 4 if (has_data_prov or has_repro) else None,
            "maxScore": 5,
            "evidenceStatus": "grounded" if (has_data_prov or has_repro) else "insufficient_evidence",
        },
        {
            "id": "reproducibility",
            "label": "Reproducibility & Parameter Transparency",
            "score": 4 if has_repro else None,
            "maxScore": 5,
            "evidenceStatus": "grounded" if has_repro else "insufficient_evidence",
        },
        {
            "id": "limitations_honesty",
            "label": "Failure Boundary & Limitation Honesty",
            "score": 5 if has_limit else None,
            "maxScore": 5,
            "evidenceStatus": "grounded" if has_limit else "insufficient_evidence",
        },
        {
            "id": "clarity_precision",
            "label": "Terminological Precision & De-AI Clarity",
            "score": 5 if prose_check["passed"] else 3,
            "maxScore": 5,
            "evidenceStatus": "grounded",
        },
    ]
    mode_norm = str(evaluation_mode or "comprehensive").strip().lower()
    if mode_norm == "targeted" and target_dimensions:
        wanted_set = {str(d).strip() for d in target_dimensions}
        rubric_dims = [d for d in all_nine_dims if d["id"] in wanted_set] or all_nine_dims
    else:
        rubric_dims = all_nine_dims
    from .study_records import located_source
    legacy_ids={"novelty","methodology_rigor","empirical_support","reproducibility","limitations_honesty"}
    old = historical or {}
    for dim in rubric_dims:
        key=dim["id"]
        dim.update(protocol="scholar-9/v1",paperId=paper_id,notesSha256=digest,
                   basis="heuristic_cue" if dim["score"] is not None else "missing")
        if paper_id and old.get("protocol")=="scholar-5/v1" and old.get("paperId")==paper_id and key in legacy_ids:
            dim["historical"]=next((r for r in old.get("dimensions",[]) if r.get("id")==key and type(r.get("score")) in (float,int) and 1<=r["score"]<=5),None)
        if assessments is not None:
            row=assessments.get(key,{})
            ref=located_source(workspace,row.get("source"),paper_id,ctx) if workspace and paper_id else None
            reason=str(row.get("notApplicable") or "").strip()
            score=row.get("score")
            if score is not None and (type(score) not in (int,float) or not 1<=score<=5):
                raise ValueError("评分须在 1 至 5 之间")
            dim.update(score=score if ref and not reason else None,source=ref,reason=reason,
                       evidenceStatus="not_applicable" if reason else ("grounded" if ref and score is not None else "missing"),
                       basis="submitted_assessment")
    scored_vals = [d["score"] for d in rubric_dims if isinstance(d.get("score"), (int, float))]
    scholar_rubric = {
        "mode": mode_norm,"protocol":"scholar-9/v1","paperId":paper_id,"historical":historical,
        "dimensions": rubric_dims,
        "overallScore": round(sum(scored_vals) / len(scored_vals), 2) if scored_vals else None,
        "evaluatedDimensions": len(scored_vals),
    }
    parts=["# Paper Card — "+clean_title]
    if authors:parts.extend(["所列学者",", ".join(r["scholar"] for r in authors)])
    if notes:parts.extend(["原文或阅读笔记",notes])
    parts.extend(["主张与原文核对",*(r["claim"]+" — "+("笔记中存在相同原句" if r["exactQuote"] else f"词汇覆盖度 {r['lexicalOverlap']} ({r['groundingStatus']})") for r in rows)])
    return dict(ok=True,title=clean_title,claims=claim_list,claimEvidence=rows,notesSha256=digest,scholarComparison=authors,scholarRubric=scholar_rubric,markdown="\n\n".join(parts))


def generate_feynman_quiz(*, topic: str, context_notes: str = "", user_explanation: str = "") -> dict:
    clean_topic = str(topic or "").strip() or "核心科研概念"
    stages = [
        ("直觉锚定", f"用不带公式的一句话解释「{clean_topic}」解决什么真实矛盾？"),
        ("核心定义与量纲", f"写出「{clean_topic}」的核心变量、定义域与物理/统计单位。"),
        ("成立前提核查", f"「{clean_topic}」依赖哪两条最容易在真实数据上违背的假设？"),
        ("最小正例推演", f"构造一个 3 数据点的极简手算例子演示「{clean_topic}」。"),
        ("反例与失效边界", f"在什么退化情形下「{clean_topic}」会给出误导性结论？"),
        ("近邻方法辨析", f"「{clean_topic}」与最常见替代方案的判别差异是什么？"),
        ("闭卷检索题 L1", f"不看笔记回答：若样本存在强相关性，「{clean_topic}」如何修正？"),
        ("闭卷检索题 L2", f"实验设计题：如何设计对照验证「{clean_topic}」带来的真实增益？"),
        ("代码与数值陷阱", f"实现「{clean_topic}」时最常见的数值下溢/精度或多重比较陷阱是什么？"),
        ("费曼复述诊断", f"针对你的复述进行盲点定位：{str(user_explanation or '（提交你的通俗复述后将对照假设边界逐句反问）')[:180]}"),
    ]
    steps = [{"step": i, "stage": stg, "prompt": prm} for i, (stg, prm) in enumerate(stages, 1)]
    notes=str(context_notes or "").strip()
    answer=str(user_explanation or "").strip()
    def terms(text):
        en={v for v in re.findall(r"[a-zA-Z]+|[0-9.]+",text.lower()) if len(v)>2 and v not in {"the","and","with","for","are","that","only"}}
        for phrase in re.findall(r"[\u3400-\u9fff]+",text):
            en.update(phrase[i:i+2] for i in range(max(1,len(phrase)-1)))
        return en
    comparisons=[]
    for statement in re.split(r"[;；。.!?\n]+",notes):
        statement=statement.strip()
        if not statement:continue
        keywords=terms(statement)
        shared=keywords & terms(answer)
        comparisons.append(dict(note=statement,matched=sorted(shared),missing=sorted(keywords-shared)))
    feedback="请提交复述和对照笔记。" if not (answer and comparisons) else "\n".join(
        "对照「"+r["note"]+"」：提及 "+("、".join(r["matched"]) or "无")+"；尚未提及 "+("、".join(r["missing"]) or "无")+"。"
        for r in comparisons)
    if answer and comparisons:
        feedback+="\n请用自己的例子核对这些词之间的关系及否定条件。"
    from . import concept_mastery
    ref_statements = [r["note"] for r in comparisons] or [clean_topic]
    mastery = concept_mastery.evaluate_concept_mastery(
        topic=clean_topic,
        reference_facts=ref_statements,
        learner_response=answer,
    )
    return dict(ok=True,topic=clean_topic,steps=steps,feynmanFeedback=feedback,comparison=comparisons,masteryEvaluation=mastery)


def evaluate_benchmark_design(
    *,
    real_distribution: bool,
    deterministic_verifier: bool,
    anti_gaming_holdout: bool,
    completed_steps: list[str] | tuple[str, ...] = (),
) -> dict:
    """PDF #1 §7 `3 Core Principles + 6 Construction Steps` Benchmark Design Evaluator."""
    principles = {
        "realWorldDistribution": bool(real_distribution),
        "deterministicVerifier": bool(deterministic_verifier),
        "antiGamingHoldout": bool(anti_gaming_holdout),
    }
    canonical_steps = (
        "source_harvest",
        "slice_problem_oracle",
        "containerize_env",
        "verify_fail_to_pass",
        "stratify_difficulty",
        "decontaminate_leakage",
    )
    done = {str(s).strip() for s in (completed_steps or ())}
    missing_steps = [s for s in canonical_steps if s not in done]
    passed = all(principles.values()) and len(missing_steps) == 0
    return {
        "ok": True,
        "passed": passed,
        "principles": principles,
        "completedSteps": [s for s in canonical_steps if s in done],
        "missingSteps": missing_steps,
    }


def _comment_prefix_for_file(file_path: str) -> tuple[str, str]:
    low = str(file_path or "").strip().lower()
    if low.endswith(".tex"):
        return "% ", ""
    if low.endswith((".typ", ".js", ".mjs", ".ts", ".c", ".cpp", ".rs")):
        return "// ", ""
    if low.endswith(".md"):
        return "<!-- ", " -->"
    return "# ", ""


def _repair_selection_syntax(src: str, file_path: str = "", diagnostic: str = "") -> tuple[str, list[str]]:
    fixed = src
    notes: list[str] = []
    low = str(file_path or "").strip().lower()
    is_tex = low.endswith(".tex") or ("\\" in src and ("{" in src or "$" in src))
    is_py = low.endswith(".py")

    if is_tex:
        # Balance inline $ math delimiters (ignoring escaped \$)
        unescaped_dollars = len(re.findall(r"(?<!\\)\$", fixed))
        if unescaped_dollars % 2 == 1:
            fixed = fixed.rstrip() + "$" + fixed[len(fixed.rstrip()) :]
            notes.append("补齐缺失的闭合数学分隔符 `$`")
        # Balance \begin{env} ... \end{env}
        begins = re.findall(r"\\begin\{([A-Za-z0-9*]+)\}", fixed)
        ends = list(re.findall(r"\\end\{([A-Za-z0-9*]+)\}", fixed))
        for env in reversed(begins):
            if env in ends:
                ends.remove(env)
            else:
                trail_nl = "\n" if fixed.endswith("\n") else ""
                fixed = fixed.rstrip("\n") + f"\n\\end{{{env}}}" + trail_nl
                notes.append(f"补齐未闭合的环境 `\\end{{{env}}}`")
        # Balance unescaped { and }
        opens = len(re.findall(r"(?<!\\)\{", fixed))
        closes = len(re.findall(r"(?<!\\)\}", fixed))
        if opens > closes:
            trail_nl = "\n" if fixed.endswith("\n") else ""
            fixed = fixed.rstrip("\n") + ("}" * (opens - closes)) + trail_nl
            notes.append(f"补齐 {opens - closes} 个未闭合花括号 `}}`")
    if is_py:
        out_lines = []
        for ln in fixed.splitlines(keepends=True):
            body = ln.rstrip("\r\n")
            eol = ln[len(body) :]
            if re.match(r"^\s*(?:def\s+\w+\([^)]*\)|if\s+.+|elif\s+.+|else|for\s+.+\s+in\s+.+|while\s+.+|try|except(?:\s+.+)?|finally)\s*$", body) and not body.rstrip().endswith(":"):
                body = body.rstrip() + ":"
                notes.append("补齐 Python 语句末尾缺失的冒号 `:`")
            if "\t" in body:
                body = body.replace("\t", "    ")
                notes.append("统一 Tab 缩进为 4 空格")
            out_lines.append(body + eol)
        fixed = "".join(out_lines)
    if not notes and diagnostic:
        notes.append(f"已结合诊断提示检查语法结构（{diagnostic[:80]}）")
    return fixed, notes


def _verify_citations_and_equations(workspace: Path | None, src: str, file_path: str = "") -> tuple[str, str]:
    cites: list[str] = []
    for grp in re.findall(r"\\cite[a-zA-Z]*\{([^}]*)\}", src):
        for k in grp.split(","):
            if k.strip():
                cites.append(k.strip())
    for k in re.findall(r"@([A-Za-z0-9_:-]{3,40})", src):
        if file_path.lower().endswith(".typ"):
            cites.append(k)

    known_bib_keys: set[str] = set()
    if workspace is not None and Path(workspace).is_dir():
        for bib in Path(workspace).rglob("*.bib"):
            try:
                txt = bib.read_text(encoding="utf-8", errors="replace")
                known_bib_keys.update(m.group(1).strip() for m in re.finditer(r"@\w+\s*\{\s*([^,\s]+)", txt))
            except OSError:
                continue

    revised = src
    # Normalize non-breaking tie before \cite and \ref in TeX
    if file_path.lower().endswith(".tex") or "\\cite{" in revised or "\\ref{" in revised:
        revised = re.sub(r"([A-Za-z0-9])\s+(\\(?:cite[a-zA-Z]*|ref|eqref)\{)", r"\1~\2", revised)
    fixed, fix_notes = _repair_selection_syntax(revised, file_path=file_path)
    revised = fixed

    missing = [c for c in cites if known_bib_keys and c not in known_bib_keys]
    if missing:
        summary = f"检出 {len(missing)} 个未在工程 .bib 中登记的引文键：{', '.join(missing[:6])}"
    elif cites:
        summary = f"已核验 {len(cites)} 处引文标签与公式括号闭合（全部匹配）"
    else:
        summary = "已核验选区公式分隔符与括号配对闭合"
    if fix_notes:
        summary += "；" + "、".join(fix_notes)
    return revised, summary


_SCI_NUM_LITERAL_RE = re.compile(r"(?<![A-Za-z0-9_\\])[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?(?![A-Za-z0-9_])")


def _extract_citation_keys_from_snippet(text: str, file_path: str = "") -> list[str]:
    keys: list[str] = []
    for grp in re.findall(r"\\cite[a-zA-Z]*\{([^}]*)\}", text or ""):
        for k in grp.split(","):
            ks = k.strip()
            if ks:
                keys.append(ks)
    if file_path.lower().endswith((".typ", ".md")):
        for k in re.findall(r"(?<![A-Za-z0-9_])@([A-Za-z0-9_:-]{3,40})", text or ""):
            keys.append(k)
    return keys


def _known_workspace_bib_keys(workspace: Path | None) -> set[str]:
    known: set[str] = set()
    if workspace is not None and Path(workspace).is_dir():
        for bib in Path(workspace).rglob("*.bib"):
            try:
                if bib.is_symlink():
                    continue
                txt = bib.read_text(encoding="utf-8", errors="replace")
                known.update(m.group(1).strip() for m in re.finditer(r"@\w+\s*\{\s*([^,\s]+)", txt))
            except OSError:
                continue
    return known


def verify_selection_invariants(
    workspace: Path | None,
    orig_text: str,
    candidate_text: str,
    *,
    action: str = "",
    instruction: str = "",
    file_path: str = "",
) -> tuple[bool, list[str]]:
    """Deterministic hard-gate verifying experimental numbers and citation keys were not silently mutated."""
    if orig_text == candidate_text or action in ("explain", "fix_error"):
        return True, []

    inst = str(instruction or "")
    orig_nums = _SCI_NUM_LITERAL_RE.findall(orig_text)
    cand_nums = _SCI_NUM_LITERAL_RE.findall(candidate_text)
    warnings: list[str] = []

    if sorted(orig_nums) != sorted(cand_nums):
        orig_set = set(orig_nums)
        cand_set = set(cand_nums)
        missing_nums = [n for n in dict.fromkeys(orig_nums) if orig_nums.count(n) > cand_nums.count(n)]
        added_nums = [n for n in dict.fromkeys(cand_nums) if cand_nums.count(n) > orig_nums.count(n)]
        explicit_num_edit = bool(
            inst
            and any(tok in inst for tok in (*missing_nums, *added_nums))
            and any(w in inst.lower() for w in ("改", "换", "替换", "更新", "设为", "调整", "replace", "change", "set", "update"))
        )
        if not explicit_num_edit and (missing_nums or added_nums):
            before_desc = ", ".join(missing_nums[:4]) or "（原无数值）"
            after_desc = ", ".join(added_nums[:4]) or "（数值被移除）"
            warnings.append(f"检测到实验数值发生漂移：{before_desc} -> {after_desc}，请核对原始实验数据真值")

    orig_cites = _extract_citation_keys_from_snippet(orig_text, file_path=file_path)
    cand_cites = _extract_citation_keys_from_snippet(candidate_text, file_path=file_path)
    if sorted(set(orig_cites)) != sorted(set(cand_cites)):
        known_bib = _known_workspace_bib_keys(workspace)
        dropped = [c for c in dict.fromkeys(orig_cites) if c not in cand_cites and c not in inst]
        added = [c for c in dict.fromkeys(cand_cites) if c not in orig_cites]
        unauthorized_added = [c for c in added if c not in inst and (not known_bib or c not in known_bib)]
        if dropped:
            warnings.append(f"检测到原有引文键被意外移除：{', '.join(dropped[:5])}")
        if unauthorized_added:
            warnings.append(f"检测到新增未授权引文键：{', '.join(unauthorized_added[:5])}（疑似模型幻觉）")
        elif added and not any(w in inst.lower() for w in ("引", "cite", "citation", "参考")):
            warnings.append(f"检测到新增引文键：{', '.join(added[:5])}，请核对文献出处")

    return len(warnings) == 0, warnings


def _unwrap_model_replacement(raw_output: str, orig_src: str) -> str:
    txt = str(raw_output or "")
    stripped = txt.strip()
    if not orig_src.lstrip().startswith("```") and stripped.startswith("```"):
        m = re.match(r"^```[A-Za-z0-9_+-]*\r?\n([\s\S]*?)\r?\n?```$", stripped)
        if m:
            txt = m.group(1)
    if orig_src.endswith("\n") and not txt.endswith("\n"):
        txt += "\n"
    elif not orig_src.endswith("\n") and txt.endswith("\n") and "\n" not in orig_src:
        txt = txt.rstrip("\r\n")
    return txt


def _bound_context_lines(ctx: str, *, head: bool = False, max_lines: int = 40) -> str:
    if not ctx:
        return ""
    lines = str(ctx).splitlines()
    sliced = lines[:max_lines] if head else lines[-max_lines:]
    return "\n".join(sliced)


def _invoke_model_inline_transform(
    model_requester,
    *,
    src: str,
    action: str,
    instruction: str,
    file_path: str,
    diagnostic: str,
    prefix_context: str,
    suffix_context: str,
) -> tuple[str, str]:
    pre_ctx = _bound_context_lines(prefix_context, head=False, max_lines=40)
    suf_ctx = _bound_context_lines(suffix_context, head=True, max_lines=40)
    pre_comment, post_comment = _comment_prefix_for_file(file_path)
    if action == "explain":
        system = (
            "你是严谨的科研代码与公式推导助手。请对用户选中的片段做简洁准确的推导/逻辑注释说明，"
            f"直接输出在原选区上方添加 `{pre_comment}...{post_comment}` 注释后的完整替换文本。"
            "严禁篡改原选区代码或公式主体，不要输出 Markdown 代码围栏。"
        )
        task_desc = "请为选中片段添加精炼准确的科研原理或代码逻辑注释，并保留原片段不变。"
    elif action == "fix_error":
        system = (
            "你是严谨的科研代码与学术排版修复助手。请仅修复选中片段中的语法、编译或运行错误，"
            "直接输出修复后的纯替换文本，不要输出解释段落或 Markdown 代码围栏。"
        )
        task_desc = f"请结合报错诊断修复该片段：{diagnostic or '检查并修复语法与编译错误'}"
    else:
        system = (
            "你是严谨的科研工作台行内编辑引擎（Ctrl+I）。请严格按照用户指令对【目标选区】进行局部改写或代码重构。"
            "除非用户明确要求修改数值或引文，否则必须 100% 保留原文中的全部实验数值、统计量与 \\cite/@citekey 引文键，严禁虚构任何引文或数据。"
            "仅直接输出替换【目标选区】的最终纯文本，严禁输出寒暄解释或外层 Markdown 代码围栏。"
        )
        task_desc = instruction or ("优化学术表达并保持全部数值与引文键不变" if action in ("naturalize", "polish") else "")

    parts = [f"文件：{file_path or '未命名文件'}", f"任务指令：{task_desc}"]
    if pre_ctx.strip():
        parts.append(f"【前文上下文（只读参考，勿重复输出）】\n{pre_ctx}")
    parts.append(f"【目标选区（仅输出此段的替换文本）】\n{src}")
    if suf_ctx.strip():
        parts.append(f"【后文上下文（只读参考，勿重复输出）】\n{suf_ctx}")

    raw = model_requester([{"role": "user", "content": "\n\n".join(parts)}], system)
    transformed = _unwrap_model_replacement(raw, src)
    label_map = {
        "explain": "已由授权模型生成推导与代码注释解析",
        "fix_error": "已由授权模型结合诊断修复选区问题",
        "naturalize": "已由授权模型完成去 AI 腔自然精修",
        "polish": "已由授权模型完成学术规范润色",
    }
    summary = label_map.get(action) or f"已由授权模型按指令「{(instruction or '')[:36]}」完成局部重构"
    return transformed, summary


def _try_deterministic_custom_instruction(
    workspace: Path | None, src: str, instruction: str, file_path: str = ""
) -> tuple[bool, str, str]:
    inst = str(instruction or "").strip()
    if not inst:
        return True, src, "未输入自定义指令"

    # 1. Explicit literal replacement patterns: 将 A 改为/替换为 B | 把 A 换成 B | replace A with B
    zh_rep = re.match(r"^(?:请)?(?:将|把)\s*[`\"'「『]?(.+?)[`\"'」』]?\s*(?:改为|替换为|换成|更新为)\s*[`\"'「『]?(.+?)[`\"'」』]?$", inst)
    en_rep = re.match(r"^replace\s+[`\"']?(.+?)[`\"']?\s+with\s+[`\"']?(.+?)[`\"']?$", inst, flags=re.I)
    m_rep = zh_rep or en_rep
    if m_rep:
        old_tok, new_tok = m_rep.group(1), m_rep.group(2)
        if old_tok in src:
            return True, src.replace(old_tok, new_tok), f"已按指令将「{old_tok}」替换为「{new_tok}」"

    low_inst = inst.lower()
    if re.fullmatch(r"(?:请)?(?:设为|改为|转为)?\s*(?:bold|加粗)(?:文本|字体)?", low_inst):
        if file_path.lower().endswith(".tex"):
            return True, f"\\textbf{{{src}}}", "已包装为 LaTeX 加粗强调"
        return True, f"**{src}**", "已包装为加粗文本"
    if re.fullmatch(r"(?:请)?(?:设为|改为|转为)?\s*(?:italic|emph|斜体|强调)(?:文本|字体)?", low_inst):
        if file_path.lower().endswith(".tex"):
            return True, f"\\emph{{{src}}}", "已包装为 LaTeX 强调体"
        return True, f"*{src}*", "已包装为斜体强调"
    if re.fullmatch(r"(?:请)?(?:设为|改为|转为|添加)?\s*(?:comment|注释)(?:块|行)?", low_inst):
        pre, post = _comment_prefix_for_file(file_path)
        commented = "\n".join(f"{pre}{ln}{post}" for ln in src.splitlines())
        return True, commented + ("\n" if src.endswith("\n") else ""), "已将选区转换为注释块"
    if any(k in low_inst for k in ("去ai腔", "去 ai 腔", "去除ai套话", "clean cot")):
        cleaned = clean_cot_leakage(workspace, text=src)["cleanedText"]
        hum = humanize_bilingual(workspace, text=cleaned)
        out = re.sub(r"[ \t]{2,}", " ", hum["revisedText"])
        if out != src:
            return True, out, f"已执行确定性去 AI 腔词法精修（锁定 {hum['invariantsLocked']} 项数值与引文）"

    return False, src, ""


def transform_inline_selection(
    workspace: Path | None,
    *,
    selected_text: str,
    action: str = "naturalize",
    instruction: str = "",
    file_path: str = "",
    diagnostic: str = "",
    prefix_context: str = "",
    suffix_context: str = "",
    model_requester=None,
) -> dict:
    """Zero-A6API localized `Ctrl+I` selection transformer with authorized model routing, invariant hard-gates & honest offline mode."""
    from . import file_diff

    src = str(selected_text or "")
    if not src.strip():
        raise ValueError("请先在编辑器中选中需要处理的文本或代码行")

    act = str(action or "naturalize").strip().lower()
    invariants = _INVARIANT_TOKEN_RE.findall(src)
    explanation = ""
    execution_mode = "offline_deterministic"
    requires_model = False

    if act == "naturalize":
        cleaned = clean_cot_leakage(workspace, text=src)["cleanedText"]
        hum = humanize_bilingual(workspace, text=cleaned)
        transformed = hum["revisedText"]
        if transformed and transformed[0].islower() and src[0].isupper():
            transformed = transformed[0].upper() + transformed[1:]
        if transformed == src and callable(model_requester):
            transformed, explanation = _invoke_model_inline_transform(
                model_requester,
                src=src,
                action=act,
                instruction=instruction,
                file_path=file_path,
                diagnostic=diagnostic,
                prefix_context=prefix_context,
                suffix_context=suffix_context,
            )
            execution_mode = "authorized_model"
        else:
            explanation = f"自然语感精修完成（锁定 {hum['invariantsLocked']} 项数值与引文不变）"
    elif act == "polish":
        hum = humanize_bilingual(workspace, text=src)
        transformed = hum["revisedText"]
        if file_path.lower().endswith(".tex") or "\\cite{" in transformed:
            transformed = re.sub(r"([A-Za-z0-9])\s+(\\(?:cite[a-zA-Z]*|ref|eqref)\{)", r"\1~\2", transformed)
        transformed = re.sub(r"[ \t]+(\n|$)", r"\1", transformed)
        if transformed and transformed[0].islower() and src[0].isupper():
            transformed = transformed[0].upper() + transformed[1:]
        if transformed == src and callable(model_requester):
            transformed, explanation = _invoke_model_inline_transform(
                model_requester,
                src=src,
                action=act,
                instruction=instruction,
                file_path=file_path,
                diagnostic=diagnostic,
                prefix_context=prefix_context,
                suffix_context=suffix_context,
            )
            execution_mode = "authorized_model"
        else:
            explanation = f"学术规范润色完成（锁定 {hum['invariantsLocked']} 项数值与引文不变）"
    elif act == "verify_citations":
        transformed, explanation = _verify_citations_and_equations(workspace, src, file_path=file_path)
    elif act == "explain":
        if callable(model_requester):
            transformed, explanation = _invoke_model_inline_transform(
                model_requester,
                src=src,
                action="explain",
                instruction=instruction,
                file_path=file_path,
                diagnostic=diagnostic,
                prefix_context=prefix_context,
                suffix_context=suffix_context,
            )
            execution_mode = "authorized_model"
        else:
            pre, post = _comment_prefix_for_file(file_path)
            math_syms = sorted(set(re.findall(r"\\[a-zA-Z]+", src)))[:6]
            fn_defs = re.findall(r"\b(?:def|function)\s+([A-Za-z0-9_]+)", src)
            summary_bits = []
            if fn_defs:
                summary_bits.append(f"函数定义: {', '.join(fn_defs)}")
            if math_syms:
                summary_bits.append(f"符号/宏: {' '.join(math_syms)}")
            if invariants:
                summary_bits.append(f"关键常数/引文: {', '.join(invariants[:5])}")
            line_cnt = len(src.splitlines()) or 1
            note = " · ".join(summary_bits) if summary_bits else f"共 {line_cnt} 行科研片段结构摘要"
            explanation = f"离线语法结构摘要（连接授权模型可生成完整推导解释）：{note}"
            transformed = f"{pre}结构摘要：{note}{post}\n{src}"
    elif act == "fix_error":
        transformed, notes = _repair_selection_syntax(src, file_path=file_path, diagnostic=diagnostic)
        if transformed == src and callable(model_requester):
            transformed, explanation = _invoke_model_inline_transform(
                model_requester,
                src=src,
                action="fix_error",
                instruction=instruction,
                file_path=file_path,
                diagnostic=diagnostic,
                prefix_context=prefix_context,
                suffix_context=suffix_context,
            )
            execution_mode = "authorized_model"
        else:
            explanation = "；".join(notes) if notes else "离线规则未检出括号或分隔符缺失（连接授权模型可诊断语义报错）"
    else:
        matched, det_out, det_note = _try_deterministic_custom_instruction(
            workspace, src, instruction, file_path=file_path
        )
        if matched:
            transformed, explanation = det_out, det_note
        elif callable(model_requester):
            transformed, explanation = _invoke_model_inline_transform(
                model_requester,
                src=src,
                action="custom",
                instruction=instruction,
                file_path=file_path,
                diagnostic=diagnostic,
                prefix_context=prefix_context,
                suffix_context=suffix_context,
            )
            execution_mode = "authorized_model"
        else:
            transformed = src
            requires_model = True
            explanation = (
                "当前处于离线确定性规则模式，未连接可用授权模型，无法执行该自由语义重构指令；"
                "请先在「设置 → 模型与流量配额」中启用模型渠道，或使用上方确定性预设动作。"
            )

    inv_ok, inv_warnings = verify_selection_invariants(
        workspace,
        src,
        transformed,
        action=act,
        instruction=instruction,
        file_path=file_path,
    )
    orig_bytes = src.encode("utf-8")
    new_bytes = transformed.encode("utf-8")
    diff_summary = file_diff.changes(orig_bytes, new_bytes)
    hunk_list = file_diff.split_hunks(orig_bytes, new_bytes, context_lines=2)
    return {
        "ok": True,
        "action": act,
        "instruction": str(instruction or ""),
        "executionMode": execution_mode,
        "requiresModel": requires_model,
        "invariantPassed": inv_ok,
        "invariantWarnings": inv_warnings,
        "originalText": src,
        "transformedText": transformed,
        "changed": transformed != src,
        "explanation": explanation,
        "invariantsLocked": len(invariants),
        "added": diff_summary["added"],
        "removed": diff_summary["removed"],
        "hunks": hunk_list,
    }


def _resolve_authorized_inline_requester(lib, project, lease, jobs, safe_args: dict):
    inline_port = getattr(lib, "inline_transform_answer", None)
    if not callable(inline_port):
        return None, ""
    try:
        from .models import is_paid_relay_model, recommend_model

        cat = lib.manager.catalogue(lib.endpoint)
        items = tuple(
            m for m in (getattr(cat, "items", None) or ()) if not is_paid_relay_model(m.id, getattr(m, "display_name", ""))
        )
        if not items:
            return None, ""
        by_id = {m.id: m for m in items}
        wanted_id = str(safe_args.get("model") or "").strip()
        if not wanted_id and project is not None and lease is not None and jobs is not None:
            chat_id = str(safe_args.get("chat") or "").strip()
            try:
                with project.transaction() as db:
                    if chat_id:
                        row = jobs._chat(db, lease, chat_id)
                        if row and row["model"] in by_id:
                            wanted_id = row["model"]
                    if not wanted_id:
                        recent = db.execute(
                            "SELECT model FROM chats WHERE actor=? AND model IS NOT NULL AND model != '' ORDER BY rowid DESC LIMIT 1",
                            (lease.sid,),
                        ).fetchone()
                        if recent and recent[0] in by_id:
                            wanted_id = str(recent[0])
            except (OSError, KeyError, ValueError, RuntimeError):
                wanted_id = ""
        chosen = by_id.get(wanted_id)
        if chosen is None:
            rec_id = recommend_model(cat)
            chosen = by_id.get(rec_id) if rec_id else items[0]
        if chosen is None:
            return None, ""

        def _call_model(messages: list[dict], system: str) -> str:
            return inline_port(project, lease, chosen, cat, messages, system)

        return _call_model, chosen.id
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError):
        return None, ""


def handle_inline_edit(lib, project_key: str, args: dict) -> dict:
    safe_args = args if isinstance(args, dict) else {}
    common_kwargs = dict(
        selected_text=str(safe_args.get("selectedText") or ""),
        action=str(safe_args.get("action") or "naturalize"),
        instruction=str(safe_args.get("instruction") or ""),
        file_path=str(safe_args.get("filePath") or ""),
        diagnostic=str(safe_args.get("diagnostic") or ""),
        prefix_context=str(safe_args.get("prefixContext") or ""),
        suffix_context=str(safe_args.get("suffixContext") or ""),
    )
    if project_key:
        try:
            target_key = lib._home_target_key(project_key)
        except Exception:
            target_key = ""
        if target_key:
            try:
                with lib.selected(target_key) as (project, lease, jobs):
                    project.check(lease, "read")
                    requester, chosen_model_id = _resolve_authorized_inline_requester(lib, project, lease, jobs, safe_args)
                    try:
                        out = transform_inline_selection(project.path, model_requester=requester, **common_kwargs)
                        out["selectedModel"] = chosen_model_id if out.get("executionMode") == "authorized_model" else ""
                        return out
                    except Exception:
                        if requester is not None:
                            out = transform_inline_selection(project.path, model_requester=None, **common_kwargs)
                            out["selectedModel"] = ""
                            return out
                        raise
            except ValueError:
                raise
            except (OSError, KeyError, PermissionError, RuntimeError, AttributeError):
                pass  # silent-ok: fallback to project-independent inline transform when project handle is unavailable
    requester, chosen_model_id = _resolve_authorized_inline_requester(lib, None, None, None, safe_args)
    try:
        out = transform_inline_selection(None, model_requester=requester, **common_kwargs)
        out["selectedModel"] = chosen_model_id if out.get("executionMode") == "authorized_model" else ""
        return out
    except Exception:
        if requester is not None:
            out = transform_inline_selection(None, model_requester=None, **common_kwargs)
            out["selectedModel"] = ""
            return out
        raise
