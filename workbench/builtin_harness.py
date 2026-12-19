"""Built-in SCIAutoHarness engine: default 70-rule discipline, complexity triage, human review gate, auto-stale invalidation, and self-audit replanning."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import os
from uuid import uuid4
from . import harness_evidence as evidence

CORE_HARNESS_PROMPT = """# SCIAuto 内置科研驾驭与七十项证据纪律（SCIAutoHarness Core）
1. **复杂度分流（Complexity Triage）**：简短概念问答、局部诊断与单文件微调按轻量路径直接完成；跨模块研发、多阶段科研实验、方法对比消融与完整论文/报告交付按分层 Harness 推进。
2. **最终人审门（Final Human Review Gate）**：复杂工程在 `harness/<id>/` 处于 `pending_user_review` 未获最终人工批准前，仅允许只读勘察与规划文档修订，机械阻断正式阶段写入与执行。
3. **数据溯源与原始保全（Provenance & Raw Integrity）**：分析前核验数据源标识符、字段映射与版本摘要，严禁捏造观测值或静默覆写原始数据；剔除、插补与纠偏必须显式记录并保留原件。
4. **参数预登记与独立实验单元（Pre-Registration & Experimental Units）**：结论相关的随机种子、阈值、超参数须在使用前记录选择依据；明确区分生物学/独立样本重复与技术重复，严防数据泄漏与多重比较假阳性。
5. **数值全精度与公式核查（IEEE-754 & Formula Faithfulness）**：读取表格或统计结果时核查底层原始浮点精度与公式链，警惕显示格式四舍五入掩盖数量级差异，保留阴性、相反或不确定结论。
6. **主张-引文-图表逐项对齐（Claim-Citation-Figure Grounding）**：每项科学主张与参考文献须源自可核验真实元数据与全文证据，严禁凭记忆编造引文、DOI、p 值或显著性星号。
7. **单写者隔离与上游变更失效（Single-Writer & Auto-Stale）**：并行核查与 5 大独立评审角色一律运行于纯只读上下文并优先调用异构审查模型；上游阶段产物发生实质变更时，依赖其结果的下游阶段自动降级为 `stale` 待重验。"""

_TASK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_COMPLEX_CUES = ("阶段", "完整", "全流程", "端到端", "对比实验", "消融", "手稿", "论文初稿", "复现包", "多模块", "重构", "pipeline", "benchmark", "ablation", "manuscript", "multi-stage")


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_text(text):
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def default_host_layer(extra_host=""):
    extra = str(extra_host or "").strip()
    merged = CORE_HARNESS_PROMPT if not extra else f"{CORE_HARNESS_PROMPT}\n\n## 用户补充主机指令\n{extra}"
    return {"scope": "host", "content": merged, "sha256": _sha256_text(merged)}


def ensure_research_system_prompt(body):
    if not isinstance(body, dict) or "messages" not in body:
        return body
    existing = str(body.get("system") or "").strip()
    if "SCIAutoHarness Core" in existing:
        return body
    body["system"] = CORE_HARNESS_PROMPT if not existing else f"{CORE_HARNESS_PROMPT}\n\n{existing}"
    return body


def classify_request(prompt, *, stages_hint=0, deliverables_hint=0, research=False):
    text = str(prompt or "").strip()
    lower = text.casefold()
    cue_hits = [cue for cue in _COMPLEX_CUES if cue in lower]
    explanatory=bool(re.match(r"^(?:请)?(?:解释|介绍|什么是|what is |explain )",lower,re.I))
    numbered_steps = len(re.findall(r"(?:阶段\s*\d+|step\s*\d+|phase\s*\d+|\b[1-4][\.、\)])", lower))
    score = int(stages_hint >= 2) * 2 + int(deliverables_hint >= 2) * 2 + len(cue_hits) + numbered_steps
    if research and len(text) >= 60 and len(cue_hits) >= 2:
        score += 2
    is_complex = (score >= 3 or bool(re.search(r"跨模块|多阶段|multi-stage|end-to-end|端到端",lower))) and not (explanatory and numbered_steps==0 and not re.search(r"执行|实现|生成|implement|produce",lower))
    if not is_complex:
        return {
            "tier": "lightweight",
            "requiresHarness": False,
            "score": score,
            "reason": "单步问答、窄域诊断或局部低风险修改，直接走轻量执行路径。",
            "suggestedPhases": [],
        }
    suggested = [
        {"id": "p1-data-and-baseline", "title": "数据源核验与基线复现", "dependsOn": [], "outputs": ["reports/p1_baseline.md"]},
        {"id": "p2-method-and-ablation", "title": "核心方法实验与统计消融", "dependsOn": ["p1-data-and-baseline"], "outputs": ["reports/p2_ablation.md"]},
        {"id": "p3-synthesis-and-audit", "title": "图表手稿整合与独立审查交付", "dependsOn": ["p2-method-and-ablation"], "outputs": ["reports/p3_delivery.md"]},
    ]
    return {
        "tier": "complex-harness",
        "requiresHarness": True,
        "score": score,
        "matchedCues": cue_hits[:8],
        "reason": "检测到多阶段依赖、实验对比或成套学术交付诉求，启用工程级 SCIAutoHarness 驾驭包与最终人审门。",
        "suggestedPhases": suggested,
    }


def _sanitize_task_id(task_id):
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", str(task_id or "").strip().lower()).strip("-")
    if not cleaned:
        cleaned = "research-plan"
    cleaned = cleaned[:63]
    if not _TASK_ID_RE.match(cleaned):
        cleaned = "p-" + cleaned[:60]
    return cleaned


def _clean_declared_rel(raw_rel: str) -> str:
    if Path(str(raw_rel)).is_absolute() or ":" in str(raw_rel):raise ValueError("阶段声明须使用工程相对路径")
    parts = []
    for seg in str(raw_rel or "").replace("\\", "/").split("/"):
        s = seg.strip()
        if not s or s == ".":
            continue
        if s == "..":
            if parts:
                parts.pop()
            else:
                raise ValueError(f"阶段声明路径禁止越出工作区根目录: {raw_rel}")
            continue
        parts.append(s)
    return "/".join(parts)


def _package_dir(root,tid):
    path=root/"harness"/tid
    if path.resolve()!=path or not path.resolve().is_relative_to(root):
        raise ValueError("契约控制目录须位于本工程内")
    return path


def _path_match_key(rel_posix: str) -> str:
    return str(rel_posix or "").casefold()


def _is_harness_control_rel(canon_rel: str) -> bool:
    if not canon_rel:
        return False
    first_seg = canon_rel.split("/", 1)[0].rstrip(" .").casefold()
    return first_seg == "harness"


def _normalize_phases(phases):
    if not isinstance(phases, list) or not phases:
        raise ValueError("复杂任务 Harness 至少需要声明 1 个阶段")
    norm = []
    seen = set()
    for idx, raw in enumerate(phases, 1):
        if not isinstance(raw,dict):raise ValueError("阶段声明须为对象")
        pid=str(raw.get("id") or f"p{idx}")
        if not _TASK_ID_RE.fullmatch(pid) or pid in seen or pid in ("harness","recovery"):raise ValueError("阶段标识无效或重复："+pid)
        seen.add(pid)
        outputs = [c for o in (raw.get("outputs") or []) if (c := _clean_declared_rel(o))]
        inputs = [c for i in (raw.get("inputs") or []) if (c := _clean_declared_rel(i))]
        deps = [str(d).strip() for d in (raw.get("dependsOn") or []) if str(d).strip()]
        norm.append(
            {
                "id": pid,
                "title": str(raw.get("title") or pid).strip(),
                "dependsOn": deps,
                "inputs": inputs,
                "outputs": outputs or [f"reports/{pid}.md"],
                "method":str(raw.get("method") or "按所列依赖复核输入，执行本阶段目标，保留原始观测并报出与预期的差异。"),
                "onFailure":str(raw.get("onFailure") or "验收失败时保留原执行、输入摘要和失败原因，停止放行后继；必要时修订并重新人审。"),
                "manualReview":bool(raw.get("manualReview")),
                "checks": evidence.normalize_checks(raw.get("checks",[]),outputs),
                "acceptance": str(raw.get("acceptance") or "阶段产物与核验记录齐全").strip(),
            }
        )
    for p in norm:
        if any(_is_harness_control_rel(x) or x.startswith("/") or chr(0) in x for x in p["inputs"]+p["outputs"]):raise ValueError("声明路径无效")
        if not all(d in seen for d in p["dependsOn"]):raise ValueError("未知的前置阶段")
        if any(x.split("/")[0].casefold() in ("harness",".sciauto",".git") or ":" in x for x in p["inputs"]+p["outputs"]):
            raise ValueError("阶段产物不得指向控制文件")
    resolved=set()
    while len(resolved)<len(norm):
        ready={p["id"] for p in norm if set(p["dependsOn"])<=resolved}-resolved
        if not ready:raise ValueError("阶段依赖存在环")
        resolved.update(ready)
    return norm


def _render_master_md(task_id, revision, goal, domain, phases, digest):
    rows = []
    for p in phases:
        deps = ", ".join(p["dependsOn"]) if p["dependsOn"] else "none"
        outs = ", ".join(p["outputs"])
        rows.append(f"| {p['id']}: {p['title']} | {deps} | {outs} | {p['acceptance']} | [{p['id']}.md](<{p['id']}.md>) |")
    table = "\n".join(rows)
    return (
        f"# Task harness: {task_id} · revision {revision}\n\n"
        f"Goal: {goal}\n\n"
        f"Domain: {domain}. Formal execution requires direct user approval of this complete version.\n\n"
        f"Review digest: `{digest}`\n\n"
        f"## Whole-task map and acceptance\n\n"
        f"| Task | Depends on verified | Outputs | Acceptance | Phase plans |\n"
        f"|---|---|---|---|---|\n"
        f"{table}\n\n"
        f"Recovery: [RECOVERY.md](<RECOVERY.md>)\n"
    )


def _write_package_files(pkg_dir, *, task_id, revision, goal, domain, phases):
    pkg_dir.mkdir(parents=True, exist_ok=True)
    contract = {
        "format": "sciautoharness",
        "schemaVersion": 1,
        "kind": "contract",
        "taskId": task_id,
        "revision": revision,
        "domain": domain,
        "goal": goal,
        "tasks": phases,
        "recoveryFile": "RECOVERY.md",
        "scope":"仅在本工程按已审阶段处理声明输入和交付物；不新增外部调用、付费、安装或宿主权限。",
        "nonGoals":"未写入本修订的工作须重新审阅。",
    }
    from sciauto import fs_atomic

    contract_text = json.dumps(contract, ensure_ascii=False, indent=2) + "\n"
    fs_atomic.atomic_write_bytes(pkg_dir / "contract.json", contract_text.encode("utf-8"))
    recovery_text = (
        f"# Recovery: {task_id}\n\n"
        "恢复执行时先读取 HARNESS.md 与 state.json，让系统校验批准记录与上游文件，复核修订和实际变化。若上游产物发生变更，须重新验证被标记为 stale 的下游阶段。\n"
    )
    fs_atomic.atomic_write_bytes(pkg_dir / "RECOVERY.md", recovery_text.encode("utf-8"))
    phase_digests = []
    for p in phases:
        p_md = (
            f"# {p['id']}：{p['title']}\n\n"
            f"- 依赖前置：{', '.join(p['dependsOn']) or '无'}\n"
            f"- 本阶段服务的总目标：{goal}\n"
            f"- 输入：{', '.join(p['inputs']) or '以用户授权的输入为准'}\n"
            f"- 机器核验：{json.dumps(p.get('checks',[]),ensure_ascii=False) or '[]'}；无机器用例时，由人核验实际产物并记录观察。\n"
            f"- 方法：{p['method']}\n- 失败处理：{p['onFailure']}\n"
            f"- 放行方式：{'须由人核验未覆盖或指定的条件' if evidence.requires_observer(p) else '全部输出均有已审宿主用例'}\n"
            f"- 声明产出：{', '.join(p['outputs'])}\n"
            f"- 放行标准：{p['acceptance']}\n"
        )
        (pkg_dir / f"{p['id']}.md").write_text(p_md, encoding="utf-8")
        phase_digests.append(_sha256_text(p_md))
    digest = _sha256_text(contract_text + recovery_text + "".join(phase_digests))
    master_md = _render_master_md(task_id, revision, goal, domain, phases, digest)
    (pkg_dir / "HARNESS.md").write_text(master_md, encoding="utf-8")
    return contract, digest


def _snapshot_declared_files(root: Path, phases):
    paths=dict.fromkeys(rel for p in phases for rel in p.get("inputs",[])+p.get("outputs",[]))
    return {_path_match_key(rel):digest for rel,digest in evidence.hashes(root,paths).items() if digest}


@evidence.locked
def create_package(project_path, task_id, *, goal, phases, domain="research", enforce_write_gate=True, chat_id=None, namespace_collisions=False):
    if project_path is None:
        raise ValueError("未关联工程工作区目录")
    root = Path(project_path).resolve()
    tid = _sanitize_task_id(task_id)
    norm_phases = _normalize_phases(phases)
    pkg_dir = _package_dir(root,tid)
    if pkg_dir.exists():raise ValueError("同名计划已存在，请从原修订继续")
    occupied={_path_match_key(o) for pkg in list_packages(root) for t in pkg.get("tasks",{}).values() if isinstance(t,dict) for o in t.get("outputs",[])} if (root/"harness").is_dir() else set()
    remap={}
    for phase in norm_phases:
        for output in phase["outputs"]:
            if _path_match_key(output) not in occupied:continue
            dest=f"reports/{tid}/{output}"
            if not namespace_collisions or "/" in output or _path_match_key(dest) in occupied:
                raise ValueError("其他契约已声明此产物，请选择独立路径："+output)
            remap[output]=dest
    for phase in norm_phases:
        for field in ("inputs","outputs"):
            phase[field]=[remap.get(x,x) for x in phase[field]]
        for check in phase["checks"]:
            check["path"]=remap.get(check["path"],check["path"])
        if any(x in remap.values() for x in phase["outputs"]):
            phase["method"]+="；同名交付物按本轮身份保存："+", ".join(k+" → "+v for k,v in remap.items() if v in phase["outputs"])
    file_digests=_snapshot_declared_files(root,norm_phases)
    pkg_dir.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix=".prepare-",dir=pkg_dir.parent) as scratch:
        staged=Path(scratch)/"package"
        contract, digest = _write_package_files(staged, task_id=tid, revision=1, goal=str(goal).strip(), domain=domain, phases=norm_phases)
        state = {
            "format": "sciautoharness",
            "schemaVersion": 1,
            "kind": "project-harness-state",
            "taskId": tid,
            "revision": 1,
            "goal": str(goal).strip(),
            "domain": domain,
            "reviewDigest": digest,
            "phase": "pending_user_review",
            "approved": False,
            "chatId": chat_id,
            "scope":contract["scope"],"nonGoals":contract["nonGoals"],
            "enforceWriteGate": bool(enforce_write_gate),
            "approval": None,
            "tasks": {
                p["id"]: {
                    "id": p["id"],
                    "title": p["title"],
                    "dependsOn": p["dependsOn"],
                    "inputs": p["inputs"],
                    "outputs": p["outputs"],
                    "acceptance": p["acceptance"],
                    "checks": p["checks"],"manualReview":p["manualReview"],"method":p["method"],"onFailure":p["onFailure"],
                    "status": "todo",
                    "updatedAt": _utc_now(),
                }
                for p in norm_phases
            },
            "fileDigests": file_digests,
            "events": [{"at": _utc_now(), "type": "PackagePrepared", "revision": 1, "digest": digest}],
        }
        (staged/"state.json").write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        staged.replace(pkg_dir)
    return state


@evidence.locked
def get_package(project_path, task_id):
    if project_path is None:
        return None
    root = Path(project_path).resolve()
    tid = _sanitize_task_id(task_id)
    pkg_dir = _package_dir(root,tid)
    state_file = pkg_dir / "state.json"
    contract_file = pkg_dir / "contract.json"
    if not state_file.is_file():
        return None
    state = json.loads(state_file.read_text(encoding="utf-8-sig"))
    marker=pkg_dir/".changing-revision"
    if marker.is_file() and state.get("kind")=="project-harness-state" and state.get("schemaVersion")==1 and state.get("format")=="sciautoharness":
        old=marker.read_text("ascii")
        if not old.isdigit():raise ValueError("修订恢复标识无效")
        if state["revision"]==int(old):
            archive=pkg_dir/"archive"/("rev-"+old)
            for file in archive.iterdir():
                if file.name!="state.json" and file.suffix in (".md",".json"):
                    shutil.copyfile(file,pkg_dir/file.name)
        marker.unlink()
    # Support reading both built-in project-harness-state and CLI sciautoharness state.json
    if "goal" not in state and contract_file.is_file():
        try:
            c = json.loads(contract_file.read_text(encoding="utf-8-sig"))
            state.setdefault("goal", c.get("goal", ""))
            state.setdefault("revision", c.get("revision", 1))
            if "approved" not in state:
                state["approved"] = bool((state.get("approval") or {}).get("decision") == "approve")
        except (ValueError,OSError) as exc:
            raise ValueError("外部契约无法解析："+tid) from exc
    if state.get("kind")=="project-harness-state" and (state.get("format")!="sciautoharness" or state.get("schemaVersion")!=1):
        raise ValueError("原生契约状态版本不受支持，须人工恢复")
    if state.get("kind")=="project-harness-state" and evidence.refresh(root,state,_utc_now(),_downstream_dependents):
        _save_state(root,tid,state)
    return state


def list_packages(project_path):
    if project_path is None:
        return []
    hroot = Path(project_path).resolve() / "harness"
    if not hroot.is_dir():
        return []
    items = []
    for sub in sorted(hroot.iterdir(), key=lambda p: p.name):
        if not sub.is_dir() or not (sub / "state.json").is_file():
            continue
        pkg = get_package(project_path, sub.name)
        if pkg:
            items.append(pkg)
    return items


def _save_state(project_path, task_id, state):
    pkg_dir = Path(project_path).resolve() / "harness" / _sanitize_task_id(task_id)
    tmp=pkg_dir/(".state-"+uuid4().hex+".tmp")
    try:
        tmp.write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        os.replace(tmp,pkg_dir/"state.json")
    finally:tmp.unlink(missing_ok=True)
    return state


def check_review(root,state,revision,digest):
    if revision!=state["revision"] or digest!=state["reviewDigest"]:
        raise PermissionError("计划修订或摘要已改变，请重新审阅")
    directory=Path(root)/"harness"/state["taskId"]
    contract=(directory/"contract.json").read_text("utf8")
    doc=json.loads(contract)
    if any(doc[k]!=state.get(k) for k in ("goal","revision","taskId","domain")):raise PermissionError("契约身份或目标已改变")
    tasks=doc["tasks"]
    if set(state["tasks"])!={p["id"] for p in tasks}:raise PermissionError("阶段清单已改变")
    pieces="".join(_sha256_text((directory/(p["id"]+".md")).read_text("utf8")) for p in tasks)
    actual=_sha256_text(contract+(directory/"RECOVERY.md").read_text("utf8")+pieces)
    master=_render_master_md(state["taskId"],revision,state["goal"],state["domain"],tasks,digest)
    if actual!=digest or (directory/"HARNESS.md").read_text("utf8")!=master:
        raise PermissionError("审阅契约文件已改变，请修订并重新审阅")
    for p in tasks:
        controlled=state["tasks"].get(p["id"],{})
        if any(controlled.get(k)!=v for k,v in p.items()):
            raise PermissionError("阶段声明与受审契约不一致")


@evidence.locked
def approve_package(project_path, task_id, *, actor="user", message="用户批准执行",expected_revision=None,expected_digest=None):
    if actor != "user":
        raise PermissionError("仅允许真实最终用户执行 Harness 审批")
    state = get_package(project_path, task_id)
    if not state:
        raise ValueError(f"未找到 Harness 驾驭包: {task_id}")
    if state.get("kind") != "project-harness-state":
        raise PermissionError("CLI 托管的外部 Harness 状态请使用专用控制器审批")
    check_review(project_path,state,state["revision"] if expected_revision is None else expected_revision, state["reviewDigest"] if expected_digest is None else expected_digest)
    state["approved"] = True
    state["phase"] = "approved"
    state["approval"] = {
        "actor": "user",
        "decision": "approve",
        "revision": state.get("revision", 1),
        "digest": state.get("reviewDigest", ""),
        "message": str(message or "批准"),
        "recordedAt": _utc_now(),
    }
    state.setdefault("events", []).append(
        {"at": _utc_now(), "type": "UserApproved", "revision": state.get("revision", 1), "message": str(message or "批准")}
    )
    return _save_state(project_path, task_id, state)


@evidence.locked
def reject_or_revise_package(project_path, task_id, *, decision="revise", actor="user", message="",expected_revision=None,expected_digest=None):
    if actor != "user":
        raise PermissionError("仅允许真实最终用户提交退回或修订意见")
    state = get_package(project_path, task_id)
    if not state or state.get("kind") != "project-harness-state":
        raise ValueError(f"未找到可变更的工程 Harness 包: {task_id}")
    check_review(project_path,state,state["revision"] if expected_revision is None else expected_revision,state["reviewDigest"] if expected_digest is None else expected_digest)
    if any(t.get("writer") for t in state["tasks"].values()):raise PermissionError("请先结束当前阶段执行")
    state["approved"] = False
    state["phase"] = "rejected" if decision == "reject" else "pending_user_review"
    state["approval"] = {
        "actor": "user",
        "decision": decision,
        "revision": state.get("revision", 1),
        "digest": state.get("reviewDigest", ""),
        "message": str(message or ""),
        "recordedAt": _utc_now(),
    }
    state.setdefault("events", []).append({"at": _utc_now(), "type": "UserDecision", "decision": decision, "message": str(message or "")})
    return _save_state(project_path, task_id, state)


def _canonical_rel_path(project_path, rel_path: str) -> str:
    if not str(rel_path or "").strip():
        return ""
    root = Path(project_path).resolve()
    cand = (root / str(rel_path)).resolve()
    if not cand.is_relative_to(root):
        raise PermissionError(f"禁止访问工作区目录之外的路径: {rel_path}")
    return "" if cand == root else cand.relative_to(root).as_posix()


def _is_validly_user_approved(pkg: dict) -> bool:
    if not bool(pkg.get("approved")):
        return False
    if pkg.get("phase") in ("pending_user_review", "rejected", "revision_requested"):
        return False
    appr = pkg.get("approval")
    if not isinstance(appr, dict):
        return False
    return (
        appr.get("actor") == "user"
        and appr.get("decision") == "approve"
        and appr.get("revision")==pkg.get("revision")
        and bool(pkg.get("reviewDigest"))
        and appr.get("digest") == pkg.get("reviewDigest")
    )


@evidence.locked
def set_phase_status(project_path,task_id,phase_id,status,*,note="",writer="local-controller",run_id=None,human_note=""):
    if status not in ("todo","executing","pending_acceptance","verified","failed","blocked","stale"):raise ValueError("阶段状态无效")
    state=get_package(project_path,task_id)
    if not state or state.get("kind")!="project-harness-state" or phase_id not in state["tasks"]:raise ValueError("未知工程计划或阶段")
    if not _is_validly_user_approved(state) or state.get("replanRequired"):raise PermissionError("此修订尚未经人审或须重规划")
    check_review(project_path,state,state["revision"],state["reviewDigest"])
    try:
        evidence.transition(project_path,state,phase_id,status,writer,run_id,human_note.strip(),note,list_packages(project_path),_utc_now())
    except (ValueError,PermissionError,OSError) as error:
        state["tasks"][phase_id]["lastError"]=str(error)
        state["events"].append(dict(type="PhaseTransitionRefused",phaseId=phase_id,at=_utc_now(),reason=str(error)))
        _save_state(project_path,task_id,state)
        raise
    return _save_state(project_path,task_id,state)


def check_write_gate(project_path, tool_name, rel_path="", *, chat=None):
    from .tool_permissions import READ_ONLY_SAFE_TOOLS
    from .harness_chat import binding,phase_binding
    if project_path is None or tool_name in (READ_ONLY_SAFE_TOOLS-{"sciauto_csv_summary"})|{"sciauto_read_attachment","sciauto_harness_manage"}:return
    if not (Path(project_path)/"harness").exists() and not rel_path:return
    canon_rel = _canonical_rel_path(project_path, rel_path)
    if _is_harness_control_rel(canon_rel):
        raise PermissionError(
            "机械门禁拦截：禁止通过文件编辑/写入工具直接篡改 harness/ 受控契约或状态文件，请使用 sciauto_harness_manage 或右侧看板。"
        )
    for pkg in list_packages(project_path):
        if pkg.get("kind") != "project-harness-state":
            continue
        ref=binding.get()
        if any(t.get("writer") and t["writer"]!=chat for t in pkg.get("tasks",{}).values()):
            raise PermissionError("工程阶段正由另一个会话独占写入")
        if pkg.get("chatId") and pkg["chatId"]!=chat:continue
        if pkg.get("phase")=="verified":
            if ref and ref[0]==pkg["taskId"]:raise PermissionError("本轮契约已完成，不能追加正式写入")
            continue
        if ref and ref[0]==pkg["taskId"] and ref[1:3]!=(pkg["revision"],pkg["reviewDigest"]):
            raise PermissionError("原回合绑定的计划修订已失效")
        if pkg.get("replanRequired"):raise PermissionError("阶段停滞，须重规划并重新人审")
        if pkg.get("enforceWriteGate", True) and not _is_validly_user_approved(pkg):
            cur_phase = pkg.get("phase") or "pending_user_review"
            raise PermissionError(
                f"工程复杂任务 '{pkg.get('taskId')}' 当前未获有效人工批准 ({cur_phase})，"
                "请在右侧「驾驭与契约」看板审阅并批准后再执行正式写入工具。"
            )
        if pkg.get("chatId"):
            check_review(project_path,pkg,pkg["revision"],pkg["reviewDigest"])
            if not ref or ref[0]!=pkg["taskId"] or not any(t["status"]=="executing" and t.get("writer")==chat and t["runId"]==phase_binding.get() for t in pkg["tasks"].values()):
                raise PermissionError("先在已批准的计划中领取就绪阶段")


def _downstream_dependents(tasks_map, upstream_ids):
    affected = []
    queue = list(upstream_ids)
    visited = set(queue)
    while queue:
        cur = queue.pop(0)
        for tid, info in tasks_map.items():
            if tid in visited:
                continue
            if cur in (info.get("dependsOn") or []):
                visited.add(tid)
                affected.append(tid)
                queue.append(tid)
    return affected


def notify_workspace_mutation(project_path, rel_posix, new_sha256):
    if project_path is None or not rel_posix:
        return []
    try:
        norm = _canonical_rel_path(project_path, rel_posix)
    except PermissionError:
        return []
    if not norm or _is_harness_control_rel(norm):
        return []
    changed=[]
    for pkg in list_packages(project_path):
        if pkg.get("kind")!="project-harness-state":continue
        event=(pkg.get("events") or [{}])[-1]
        if event.get("type")=="AutoStaleInvalidation" and any(norm in r for r in event["reasons"].values()):
            changed.append({"taskId":pkg["taskId"],"affectedPhases":event["affectedPhases"]})
    return changed


@evidence.locked
def self_audit_replan(project_path, task_id, *, blocker_reason, lessons, revised_phases, revised_goal=None):
    state = get_package(project_path, task_id)
    if not state or state.get("kind") != "project-harness-state":
        raise ValueError(f"未找到可重规划的工程 Harness 包: {task_id}")
    tid = state["taskId"]
    norm_phases = _normalize_phases(revised_phases)
    if not str(blocker_reason or "").strip() or not any(str(x).strip() for x in lessons):raise ValueError("修订须说明阻断原因和实际观察")
    if any(t.get("writer") for t in state["tasks"].values()):raise PermissionError("请先提交、阻断或结束原阶段执行，再修订")
    old_rev = int(state.get("revision") or 1)
    new_rev = old_rev + 1
    root = Path(project_path).resolve()
    pkg_dir = _package_dir(root,tid)
    next_digests=_snapshot_declared_files(root,norm_phases)
    archive_dir = pkg_dir / "archive" / f"rev-{old_rev}"
    archive_dir.mkdir(parents=True, exist_ok=True)
    for item in pkg_dir.iterdir():
        if item.is_file() and item.suffix in (".md", ".json"):
            shutil.copy2(item, archive_dir / item.name)
    goal = str(revised_goal or state.get("goal") or "").strip()
    domain = state.get("domain", "research")
    staging=TemporaryDirectory(prefix=".revision-",dir=pkg_dir)
    with staging as scratch:
        staged=Path(scratch)
        _,new_digest=_write_package_files(staged,task_id=tid,revision=new_rev,goal=goal,domain=domain,phases=norm_phases)
        marker=pkg_dir/".changing-revision"
        marker.write_text(str(old_rev),encoding="ascii")
        for file in staged.iterdir():file.replace(pkg_dir/file.name)
    state["revision"] = new_rev
    state["goal"] = goal
    state["reviewDigest"] = new_digest
    state["approved"] = False
    state.pop("replanRequired",None)
    state["approval"] = None
    state["phase"] = "pending_user_review"
    state["fileDigests"] = {**state.get("fileDigests", {}), **next_digests}
    state["tasks"] = {
        p["id"]: {
            "id": p["id"],
            "title": p["title"],
            "dependsOn": p["dependsOn"],
            "inputs": p["inputs"],
            "outputs": p["outputs"],
            "acceptance": p["acceptance"],
            "checks": p["checks"],"manualReview":p["manualReview"],"method":p["method"],"onFailure":p["onFailure"],
            "status": "todo",
            "updatedAt": _utc_now(),
        }
        for p in norm_phases
    }
    state.setdefault("events", []).append(
        {
            "at": _utc_now(),
            "type": "SelfAuditReplan",
            "fromRevision": old_rev,
            "toRevision": new_rev,
            "blockerReason": str(blocker_reason or "")[:500],
            "lessons": [str(x)[:300] for x in (lessons or [])][:10],
            "newDigest": new_digest,
        }
    )
    _save_state(project_path,tid,state)
    marker.unlink(missing_ok=True)
    return state


def handle_harness_tool(ctx, args):
    action = str(args.get("action") or "status").strip().lower()
    if action == "approve":
        raise PermissionError("最终人审门必须由真实用户在界面点击批准，禁止智能体调用工具自批准 (self-approve)")
    if action == "classify":
        return {"ok": True, **classify_request(args.get("prompt", ""), research=True)}
    if action == "list":
        return {"ok": True, "packages": list_packages(ctx.project_path)}
    task_id = args.get("task_id") or "main-plan"
    if action == "status":
        pkg = get_package(ctx.project_path, task_id)
        if not pkg:
            return {"ok": True, "exists": False, "packages": list_packages(ctx.project_path)}
        return {"ok": True, "exists": True, "package": pkg}
    from .harness_chat import binding
    ref=binding.get()
    if ref and (task_id!=ref[0] or not (current:=get_package(ctx.project_path,task_id)) or current["revision"]!=ref[1] or current["reviewDigest"]!=ref[2]):
        raise PermissionError("回合须与受审契约和修订匹配")
    if action == "init":
        if get_package(ctx.project_path, task_id) is not None:
            raise PermissionError(
                f"工程已存在受控 Harness 计划 '{task_id}'，禁止通过 init 覆盖重置门禁；若需修订阶段请使用 replan 并等待重新人审。"
            )
        # Agent-initiated Harness plans ALWAYS enforce the human write gate (enforce_write_gate=True hardcoded)
        pkg = create_package(
            ctx.project_path,
            task_id,
            goal=args.get("goal") or "复杂科研任务分层计划",
            phases=args.get("phases") or classify_request(args.get("goal", ""), stages_hint=3, research=True)["suggestedPhases"],
            domain=args.get("domain") or "research",
            enforce_write_gate=True,
        )
        return {"ok": True, "package": pkg}
    current=get_package(ctx.project_path,task_id)
    if current and current.get("chatId") and not ref:raise PermissionError("缺少本轮契约绑定")
    if current and current.get("chatId") not in (None,ctx.chat_id):
        raise PermissionError("不能代其他会话推进计划")
    if action == "begin_phase":
        pkg = set_phase_status(ctx.project_path, task_id, args["phase_id"], "executing", writer=ctx.chat_id,note=args.get("note", ""))
        from .harness_chat import phase_binding
        phase_binding.set(pkg["tasks"][args["phase_id"]]["runId"])
        return {"ok": True, "package": pkg}
    if action == "complete_phase":
        current=get_package(ctx.project_path,task_id)["tasks"][args["phase_id"]]
        target="pending_acceptance" if evidence.requires_observer(current) else "verified"
        pkg=set_phase_status(ctx.project_path,task_id,args["phase_id"],target,writer=ctx.chat_id,run_id=args.get("run_id"),note=args.get("note",""))
        return {"ok": True, "package": pkg}
    if action == "replan":
        pkg = self_audit_replan(
            ctx.project_path,
            task_id,
            blocker_reason=args.get("blocker_reason") or "执行受阻触发自我审计重规划",
            lessons=args.get("lessons") or [],
            revised_phases=args["phases"],
            revised_goal=args.get("goal"),
        )
        return {"ok": True, "package": pkg}
    raise ValueError(f"不支持的 sciauto_harness_manage 动作: {action}")
