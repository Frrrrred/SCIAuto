"""R14 Live Session Plan, Dual-Track Supervised Memory Evolution, Instruction Suggestions & Context Rail API."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from . import builtin_harness, instruction_layers, memory_candidates, memory_fabric, process_monitor, turns
from .jobs import Jobs
from .project import Busy

ALLOWED_STEP_STATUSES = frozenset({"todo", "in_progress", "pending_review", "completed", "blocked"})

PLAN_SCHEMA = "CREATE TABLE IF NOT EXISTS session_plans (chat TEXT NOT NULL REFERENCES chats(id), actor TEXT NOT NULL, generation INTEGER NOT NULL, revision INTEGER NOT NULL, title TEXT NOT NULL, steps_json TEXT NOT NULL, harness_task_id TEXT NOT NULL DEFAULT '', updated_ms INTEGER NOT NULL, PRIMARY KEY(chat, actor, generation))"
SUGGESTION_SCHEMA = "CREATE TABLE IF NOT EXISTS session_instruction_suggestions (id TEXT PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id), actor TEXT NOT NULL, generation INTEGER NOT NULL, scope TEXT NOT NULL, text TEXT NOT NULL, source_turn TEXT NOT NULL, status TEXT NOT NULL, created_ms INTEGER NOT NULL)"
PREF_AUTO_SCHEMA = "CREATE TABLE IF NOT EXISTS session_memory_prefs (actor TEXT NOT NULL, generation INTEGER NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(actor, generation))"
CUSTOM_PERSONA_SCHEMA = "CREATE TABLE IF NOT EXISTS custom_personas (id TEXT PRIMARY KEY, title TEXT NOT NULL, summary TEXT NOT NULL, content TEXT NOT NULL, updated_ms INTEGER NOT NULL)"

PERSONA_PRESETS = (
    {"id": "rigorous_reviewer", "title": "严谨审稿人", "summary": "强调样本独立性、多重比较校正、效应量与假阳性反证。", "content": "行事风格：严谨方法学与统计学审稿视角。所有统计检验必须报告精确检验统计量、自由度、双侧 P 值及 95% 置信区间；主动排查伪重复与数据泄漏。"},
    {"id": "quantitative_modeler", "title": "数理建模搭档", "summary": "优先明确变量量纲、边界条件、随机种子与数值稳定性。", "content": "行事风格：定量建模与可复现计算搭档。先定义符号表、量纲与约束条件，代码固定随机种子并校核收敛残差与极端边界输入。"},
    {"id": "nature_editor", "title": "学术精炼编辑", "summary": "紧凑、证据锚定、去套话的顶刊图表与正文表达。", "content": "行事风格：Nature/Science 子刊学术润色风格。结论严格贴合实测证据边界，删去空洞修饰词，图表字号、色盲友好配色与图注自洽。"},
    {"id": "socratic_mentor", "title": "启发式导师", "summary": "分步拆解机制直觉、判别实验设计与备选解释。", "content": "行事风格：苏格拉底式科研导师。针对关键假设给出正反竞争解释与最小可判别对照设计，清晰解释每步推演依据。"},
)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _require_chat_scope(db, lease, chat_id: str) -> dict:
    if not chat_id or lease is None:
        raise PermissionError("缺少有效的会话或授权身份")
    return Jobs._chat(db, lease, str(chat_id))


def _summarize_steps(steps: list[dict]) -> dict:
    counts = {"total": len(steps), "completed": 0, "inProgress": 0, "pendingReview": 0, "blocked": 0}
    key_map = {"completed": "completed", "in_progress": "inProgress", "pending_review": "pendingReview", "blocked": "blocked"}
    for item in steps:
        mapped = key_map.get(item.get("status"))
        if mapped:
            counts[mapped] += 1
    return counts


def _coalesce_str(val, fallback: str) -> str:
    s = str(val or "").strip()
    return s if s else fallback


def _sanitize_step_id(raw_id, idx: int) -> str:
    if raw_id is None or raw_id == "":
        return uuid4().hex
    if not isinstance(raw_id, str) or not raw_id.strip() or len(raw_id) > 256:
        raise ValueError("步骤 ID 必须是 1 至 256 个字符")
    return raw_id


def _normalize_step(raw: dict, idx: int, default_owner: str = "agent", default_source: str = "agent") -> dict:
    title = _coalesce_str(raw.get("title"), "")[:240]
    if not title:
        raise ValueError("计划步骤标题不能为空")
    raw_status = _coalesce_str(raw.get("status"), "todo")
    status = raw_status if raw_status in ALLOWED_STEP_STATUSES else "todo"
    return {
        "id": _sanitize_step_id(raw.get("id"), idx),
        "title": title,
        "status": status,
        "gate": bool(raw.get("gate", False)),
        "owner": _coalesce_str(raw.get("owner"), default_owner),
        "source": _coalesce_str(raw.get("source"), default_source),
        "note": _coalesce_str(raw.get("note"), "")[:300],
    }


def _read_steps(rows):
    ids = [s["id"] for s in rows]
    used = set(ids)
    for idx, step in enumerate(rows):
        old = step["id"]
        if ids.count(old) < 2:
            continue
        token = hashlib.sha256(json.dumps([old, idx]).encode()).hexdigest()
        key = "legacy-" + token
        while key in used:
            key += "_"
        used.add(key)
        step["legacyIdentity"] = {k: step.get(k) for k in ("id", "status", "gate")}
        step["id"] = key
        if step.get("status") == "completed" or step.get("gate"):
            step.update(gate=True, status="pending_review")
    return rows


def _check_steps(steps):
    if len(steps) > 24:
        raise ValueError("计划最多支持 24 步")
    ids = [step["id"] for step in steps]
    if len(set(ids)) != len(ids):
        raise ValueError("步骤 ID 重复")


def _identify_steps(previous, incoming, owner):
    if len(incoming) > 24:
        raise ValueError("计划最多支持 24 步")
    by_id = {s["id"]: s for s in previous}
    result = []
    for i, raw in enumerate(incoming):
        step = _normalize_step(raw, i, owner, owner)
        if not raw.get("id"):
            matches = [s for s in previous if (s["title"], s["note"]) == (step["title"], step["note"])]
            if len(matches) > 1:
                raise ValueError("无法唯一匹配旧步骤，请使用步骤 ID")
            if matches:
                step["id"] = matches[0]["id"]
        prior = by_id.get(step["id"])
        if prior and "legacyIdentity" in prior:
            step["legacyIdentity"] = prior["legacyIdentity"]
        result.append(step)
    _check_steps(result)
    return result


def _empty_plan() -> dict:
    return {"revision": 0, "title": "", "steps": [], "harnessTaskId": "", "updatedMs": 0}


def _read_raw_plan(db, lease, chat_id: str) -> dict:
    if not turns.exists(db, "session_plans"):
        return _empty_plan()
    row = db.execute(
        "SELECT revision, title, steps_json, harness_task_id, updated_ms FROM session_plans WHERE chat=? AND actor=? AND generation=?",
        (chat_id, lease.sid, lease.generation),
    ).fetchone()
    if not row:
        return _empty_plan()
    return {
        "revision": int(row[0]),
        "title": str(row[1] or ""),
        "steps": _read_steps(json.loads(row[2] or "[]")),
        "harnessTaskId": str(row[3] or ""),
        "updatedMs": int(row[4] or 0),
    }


def _write_raw_plan(db, lease, chat_id: str, revision: int, title: str, steps: list[dict], harness_task_id: str) -> dict:
    _check_steps(steps)
    db.execute(PLAN_SCHEMA)
    updated_ms = _now_ms()
    clean_title = _coalesce_str(title, "")[:200]
    clean_hid = _coalesce_str(harness_task_id, "")[:64]
    db.execute(
        "INSERT OR REPLACE INTO session_plans VALUES(?,?,?,?,?,?,?,?)",
        (chat_id, lease.sid, lease.generation, int(revision), clean_title, json.dumps(steps, ensure_ascii=False), clean_hid, updated_ms),
    )
    return {
        "revision": int(revision),
        "title": clean_title,
        "steps": steps,
        "harnessTaskId": clean_hid,
        "updatedMs": updated_ms,
        "summary": _summarize_steps(steps),
    }


def _chat_harness_packages(workspace_path: str | Path | None, chat_id: str) -> list[dict]:
    if workspace_path is None:
        return []
    return [p for p in builtin_harness.list_packages(workspace_path) if not p.get("chatId") or p.get("chatId") == chat_id]


def get_plan(db, lease, chat_id: str, workspace_path: str | Path | None = None) -> dict:
    _require_chat_scope(db, lease, chat_id)
    cur = _read_raw_plan(db, lease, chat_id)
    return {
        **cur,
        "summary": _summarize_steps(cur["steps"]),
        "activeHarnessPackages": _chat_harness_packages(workspace_path, chat_id),
    }


def _apply_gate_guard(norm: dict, prior: dict | None) -> dict:
    if not prior or not prior.get("gate"):
        if norm.get("gate") and norm.get("status")=="completed":
            norm["status"]="pending_review"
        return norm
    norm["gate"] = True
    norm["owner"] = prior.get("owner", "human")
    if prior.get("status") == "completed":
        norm["status"] = "completed" if all(norm.get(k)==prior.get(k) for k in ("title","note")) else "pending_review"
    elif norm["status"] == "completed":
        norm["status"] = "pending_review"
    return norm


def _merge_agent_steps_with_gates(prev_steps: list[dict], incoming_raw: list[dict]) -> list[dict]:
    prev_by_id = {s["id"]: s for s in prev_steps}
    merged: list[dict] = []
    seen_ids: set[str] = set()
    for step in _identify_steps(prev_steps, incoming_raw, "agent"):
        norm = _apply_gate_guard(step, prev_by_id.get(step["id"]))
        merged.append(norm)
        seen_ids.add(norm["id"])
    for prior in prev_steps:
        if (prior.get("gate") or prior.get("source")=="human") and prior["id"] not in seen_ids:
            merged.append(dict(prior))
    return merged


def update_plan_from_agent(db, lease, chat_id: str, args: dict, workspace_path: str | Path | None = None) -> dict:
    _require_chat_scope(db, lease, chat_id)
    cur = _read_raw_plan(db, lease, chat_id)
    raw_title = args.get("title") if args.get("title") is not None else cur["title"]
    title = _coalesce_str(raw_title, "当前会话研究计划")
    raw_steps = args.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError("sciauto_plan_update 需要提供非空的 steps 列表")
    steps = _merge_agent_steps_with_gates(cur["steps"], raw_steps)
    saved = _write_raw_plan(db, lease, chat_id, cur["revision"] + 1, title, steps, cur["harnessTaskId"])
    return {**saved, "activeHarnessPackages": _chat_harness_packages(workspace_path, chat_id)}


def _op_delete_step(out: list[dict], idx: int, _kw: dict) -> None:
    out.pop(idx)


def _op_toggle_gate(out: list[dict], idx: int, _kw: dict) -> None:
    out[idx]["gate"] = not bool(out[idx].get("gate"))
    out[idx]["owner"] = "human"


def _op_set_status(out: list[dict], idx: int, kw: dict) -> None:
    st = _coalesce_str(kw.get("status"), "todo")
    if st not in ALLOWED_STEP_STATUSES:
        raise ValueError(f"无效的步骤状态: {st}")
    out[idx]["status"] = st


def _op_rename_step(out: list[dict], idx: int, kw: dict) -> None:
    new_title = _coalesce_str(kw.get("step_title"), "")[:240]
    if not new_title:
        raise ValueError("步骤标题不能为空")
    prior = (out[idx]["title"], out[idx]["note"])
    out[idx]["title"] = new_title
    if kw.get("note") is not None:
        out[idx]["note"] = str(kw["note"]).strip()[:300]
    if out[idx].get("gate") and out[idx]["status"] == "completed" and prior != (new_title, out[idx]["note"]):
        out[idx]["status"] = "pending_review"
    out[idx]["owner"] = "human"


def _op_reorder_step(out: list[dict], idx: int, kw: dict) -> None:
    target = idx + (-1 if kw.get("direction") == "up" else 1)
    if 0 <= target < len(out):
        out[idx], out[target] = out[target], out[idx]


_STEP_MUTATORS = {
    "delete_step": _op_delete_step,
    "toggle_gate": _op_toggle_gate,
    "set_status": _op_set_status,
    "rename_step": _op_rename_step,
    "reorder_step": _op_reorder_step,
}


def _find_step_index(steps: list[dict], step_id: str) -> int:
    for idx, item in enumerate(steps):
        if item["id"] == step_id:
            return idx
    raise KeyError(f"未找到计划步骤: {step_id}")


def _apply_human_step_op(steps: list[dict], op: str, kw: dict) -> list[dict]:
    out = [dict(s) for s in steps]
    if op == "add_step":
        raw = dict(kw.get("step") or {})
        raw.setdefault("id", f"h_{uuid4().hex[:6]}")
        out.append(_normalize_step(raw, len(out), default_owner="human", default_source="human"))
        return out
    mutator = _STEP_MUTATORS.get(op)
    if mutator is None:
        raise ValueError(f"不支持的计划编辑操作: {op}")
    idx = _find_step_index(out, _coalesce_str(kw.get("step_id"), ""))
    mutator(out, idx, kw)
    return out


def _resolve_human_next_steps(cur_steps: list[dict], op: str, steps: list[dict] | None, kw: dict) -> list[dict]:
    if op == "replace" and steps is not None:
        result = _identify_steps(cur_steps, steps, "human")
        previous = {s["id"]: s for s in cur_steps}
        for step in result:
            prior = previous.get(step["id"])
            if prior and prior.get("gate") and prior["status"] == "completed":
                if (step["title"], step["note"]) != (prior["title"], prior["note"]):
                    step.update(status="pending_review", gate=True)
        return result
    if op == "set_title":
        return cur_steps
    return _apply_human_step_op(cur_steps, op, kw)


def save_plan_from_human(db, lease, chat_id: str, *, expected_revision: int, title: str | None = None, steps: list[dict] | None = None, op: str = "replace", workspace_path: str | Path | None = None, **kw) -> dict:
    _require_chat_scope(db, lease, chat_id)
    cur = _read_raw_plan(db, lease, chat_id)
    if cur["revision"] != int(expected_revision):
        raise Busy("会话计划已更新，请先刷新最新版本")
    next_title = _coalesce_str(title if title is not None else cur["title"], "当前会话研究计划")
    next_steps = _resolve_human_next_steps(cur["steps"], op, steps, kw)
    saved = _write_raw_plan(db, lease, chat_id, cur["revision"] + 1, next_title, next_steps, cur["harnessTaskId"])
    return {**saved, "activeHarnessPackages": _chat_harness_packages(workspace_path, chat_id)}


def _first_non_empty(inp: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        val = inp.get(key)
        if val:
            return str(val)[:48]
    return ""


def _describe_tool_call(call: dict) -> str:
    from . import agent_tools
    name = _coalesce_str(call.get("name"), "tool")
    inp = call.get("input") if isinstance(call.get("input"), dict) else {}
    base = agent_tools.LABELS.get(name, name)
    hint = _first_non_empty(inp, ("path", "notebook_path", "query", "role"))
    return f"{base}（{hint}）" if hint else base


def _is_nonplan_tool_use(block) -> bool:
    if not isinstance(block, dict):
        return False
    return block.get("type") == "tool_use" and block.get("name") != "sciauto_plan_update"


def _pair_tool_blocks(pair) -> list[dict]:
    first = pair[0] if isinstance(pair, list) and pair else None
    content = first.get("content") if isinstance(first, dict) else None
    return [b for b in (content or ()) if _is_nonplan_tool_use(b)]


def sync_trajectory_steps(db, lease, chat_id: str, exchanges: list, job_id: str) -> dict:
    _require_chat_scope(db, lease, chat_id)
    cur = _read_raw_plan(db, lease, chat_id)
    if any(s.get("source") in ("agent", "human") for s in cur["steps"]):
        return {**cur, "summary": _summarize_steps(cur["steps"])}
    extracted = []
    for pair in exchanges or ():
        returned = pair[1].get("content", []) if len(pair) > 1 else []
        receipts = {b.get("tool_use_id"): b for b in returned if isinstance(b, dict) and b.get("type") == "tool_result"}
        for block in _pair_tool_blocks(pair):
            receipt = receipts.get(block.get("id"))
            status = "todo"
            if receipt:
                result = receipt.get("content")
                try:
                    result = json.loads(result) if isinstance(result, str) else result
                except ValueError:
                    pass
                failed = receipt.get("is_error") or isinstance(result, dict) and (result.get("ok") is False or result.get("error"))
                status = "blocked" if failed else "completed"
            extracted.append({"id": f"traj_{len(extracted)+1}", "title": _describe_tool_call(block),
                              "status": status, "gate": False, "owner": "agent", "source": "trajectory",
                              "note": f"@turn:{job_id} call:{block.get('id','')}"})
    if not extracted:
        return {**cur, "summary": _summarize_steps(cur["steps"])}
    extracted = extracted[:16]
    title = _coalesce_str(cur["title"], "多步工具执行脉络")
    return _write_raw_plan(db, lease, chat_id, cur["revision"] + 1, title, extracted, cur["harnessTaskId"])


def _build_harness_phases(steps: list[dict], tid: str) -> list[dict]:
    phases = []
    prev_id = None
    for idx, step in enumerate(steps):
        slug = re.sub(r"[^a-z0-9]+", "-", step["id"].lower()).strip("-")
        pid = f"p{idx + 1}-{slug if slug else 'step'}"[:40]
        phases.append(
            {
                "id": pid,
                "title": step["title"],
                "dependsOn": [prev_id] if prev_id else [],
                "outputs": [f"reports/{tid}/{pid}.md"],
                "acceptance": _coalesce_str(step.get("note"), f"完成并核验：{step['title']}"),
                "manualReview": bool(step.get("gate", True)),
            }
        )
        prev_id = pid
    return phases


def promote_to_harness(db, lease, chat_id: str, workspace_path: str | Path, *, expected_revision: int, task_id: str | None = None, domain: str = "research") -> dict:
    _require_chat_scope(db, lease, chat_id)
    cur = _read_raw_plan(db, lease, chat_id)
    if cur["revision"] != int(expected_revision):
        raise Busy("会话计划已更新，请先刷新后再升级契约")
    if not cur["steps"]:
        raise ValueError("当前会话尚无计划步骤，请先添加至少一步后再升级为正式契约")
    raw_tid = _coalesce_str(task_id, _coalesce_str(cur["harnessTaskId"], f"plan-{chat_id[:8]}-{cur['revision']}"))
    tid = builtin_harness._sanitize_task_id(raw_tid)
    goal = _coalesce_str(cur["title"], "会话升级科研契约计划")
    pkg = builtin_harness.create_package(
        workspace_path,
        tid,
        goal=goal,
        phases=_build_harness_phases(cur["steps"], tid),
        domain=domain,
        enforce_write_gate=True,
        chat_id=chat_id,
        namespace_collisions=True,
    )
    saved = _write_raw_plan(db, lease, chat_id, cur["revision"] + 1, goal, cur["steps"], pkg["taskId"])
    return {"package": pkg, "plan": {**saved, "activeHarnessPackages": _chat_harness_packages(workspace_path, chat_id)}}


def render_plan_system_context(db, lease, chat_id: str) -> str:
    if not chat_id or lease is None or not turns.exists(db, "session_plans"):
        return ""
    cur = _read_raw_plan(db, lease, chat_id)
    if not cur["steps"]:
        return ""
    lines = [f"【当前会话实时计划：{_coalesce_str(cur['title'], '研究计划')}（修订 r{cur['revision']}）】"]
    for idx, s in enumerate(cur["steps"], 1):
        gate_tag = " [必经人工放行门]" if s.get("gate") else ""
        lines.append(f"{idx}. [{s['status']}] {s['title']} (id={s['id']}){gate_tag}")
    lines.append("执行要求：按上述最新顺序推进；标记为 [必经人工放行门] 的步骤在完成计算后停靠汇报，由人工核验确认。")
    return "\n".join(lines)


def get_auto_adopt_preferences(db, lease) -> bool:
    if lease is None or not turns.exists(db, "session_memory_prefs"):
        return False
    row = db.execute(
        "SELECT enabled FROM session_memory_prefs WHERE actor=? AND generation=?",
        (lease.sid, lease.generation),
    ).fetchone()
    return bool(row[0]) if row else False


def set_auto_adopt_preferences(db, lease, enabled: bool) -> dict:
    db.execute(PREF_AUTO_SCHEMA)
    cur = db.execute(
        "SELECT revision FROM session_memory_prefs WHERE actor=? AND generation=?",
        (lease.sid, lease.generation),
    ).fetchone()
    rev = (int(cur[0]) if cur else 0) + 1
    db.execute(
        "INSERT OR REPLACE INTO session_memory_prefs VALUES(?,?,?,?)",
        (lease.sid, lease.generation, 1 if enabled else 0, rev),
    )
    return {"enabled": bool(enabled), "revision": rev}


def list_instruction_suggestions(db, lease, chat_id: str) -> list[dict]:
    _require_chat_scope(db, lease, chat_id)
    if not turns.exists(db, "session_instruction_suggestions"):
        return []
    rows = db.execute(
        "SELECT id, scope, text, source_turn, status, created_ms FROM session_instruction_suggestions "
        "WHERE chat=? AND actor=? AND generation=? AND status='pending' ORDER BY created_ms DESC LIMIT 8",
        (chat_id, lease.sid, lease.generation),
    ).fetchall()
    return [
        {"id": r[0], "scope": r[1], "text": r[2], "sourceTurn": r[3], "status": r[4], "createdMs": r[5]}
        for r in rows
    ]


def _original_draft(db, actor, chat_id, job_id, fallback=""):
    # Legacy callers without a turns table supply the original prompt directly.
    if not turns.exists(db, "conversation_turns"):
        return fallback
    row = db.execute(
        "SELECT t.draft FROM conversation_turns t JOIN jobs j ON j.id=t.job "
        "JOIN grants g ON g.sid=j.actor AND g.generation=j.generation "
        "WHERE j.id=? AND j.chat=? AND j.actor=? AND length(t.draft)<=2048",
        (job_id, chat_id, actor),
    ).fetchone()
    return row[0] if row else ""


def _record_instruction_suggestions(db, lease, chat_id: str, job_id: str, hits: list[str]) -> list[dict]:
    if not hits:
        return []
    db.execute(SUGGESTION_SCHEMA)
    rows = db.execute("SELECT text FROM session_instruction_suggestions WHERE chat=? AND actor=? AND generation=?",
                      (chat_id, lease.sid, lease.generation))
    existing = {memory_candidates.key(r[0]) for r in rows}
    created = []
    for item in hits:
        if memory_candidates.key(item) not in existing:
            sid = f"sug_{hashlib.sha256(f'{chat_id}:{job_id}:{item}'.encode()).hexdigest()[:12]}"
            db.execute(
                "INSERT OR IGNORE INTO session_instruction_suggestions VALUES(?,?,?,?,?,?,?,'pending',?)",
                (sid, chat_id, lease.sid, lease.generation, "chat", item, f"@turn:{job_id}", _now_ms()),
            )
            created.append({"id": sid, "scope": "chat", "text": item, "sourceTurn": f"@turn:{job_id}", "status": "pending"})
    return created


def _extract_sha_map(file_changes: list, exchanges=()) -> dict[str, str]:
    out: dict[str, str] = {}
    for fc in file_changes or ():
        if isinstance(fc, dict) and fc.get("path"):
            sha = str(fc.get("newsha") or "").lower()
            if re.fullmatch(r"[0-9a-f]{64}", sha):
                out[str(fc["path"])] = sha
    for pair in exchanges:
        if not isinstance(pair,list) or len(pair)!=2:
            continue
        calls={b.get("id") for b in pair[0].get("content",[]) if isinstance(b,dict) and b.get("type")=="tool_use" and b.get("name")=="sciauto_read_file"}
        for result in pair[1].get("content",[]):
            if not isinstance(result,dict) or result.get("tool_use_id") not in calls or result.get("is_error"):
                continue
            try:
                read=json.loads(result["content"])
            except (KeyError,ValueError,TypeError):
                continue
            if (isinstance(read, dict) and read.get("ok") is True and isinstance(read.get("path"), str)
                    and re.fullmatch(r"[0-9a-f]{64}", str(read.get("sourceSha256", "")))):
                out[read["path"]]=read["sourceSha256"]
    return out


def _try_auto_approve_pref(fab, prop: dict, enabled: bool) -> dict:
    if not enabled:
        return prop
    try:
        return fab.decide_proposal(prop["id"], action="approve", reviewer="policy:auto-preference", expected_revision=prop["revision"])
    except memory_fabric.memory_sources.EvidenceMissing:
        return prop


def _verified_sources(ws, sha_map):
    # Bound file verification during turn completion. Large analyses can use manual proposals.
    if not sha_map or len(sha_map) > 8:
        return False
    if any(memory_candidates.exclude_source(name, 512) for name in sha_map):
        return False
    cache = {}
    sources = memory_fabric.memory_sources
    try:
        sources.prepare_first_ledger(ws)
        size = sum(sources.source_size(ws, name, cache) for name in sha_map)
        if size > 8 * 1024 * 1024:
            return False
        sources.resolve(ws, {"data_sha256": sha_map}, cache)
        return True
    except (ValueError, OSError, sqlite3.Error):
        return False


def _negative_reports(workspace_path, final_text, file_changes, exchanges):
    negatives = memory_candidates.negative_candidates(final_text)
    if not negatives:
        return [], {}
    sha_map = _extract_sha_map(file_changes, exchanges)
    return (negatives, sha_map) if _verified_sources(workspace_path, sha_map) else ([], {})


def _preference_title(body):
    return re.sub(r"\s+", " ", f"会话偏好：{body[:26]}").strip()


def _extract_turn_memories(db, lease, chat_id: str, job_id: str, workspace_path: Path,
                           preferences: list[str], final_text: str, file_changes: list, exchanges=()) -> list[dict]:
    negatives, sha_map = _negative_reports(workspace_path, final_text, file_changes, exchanges)
    if not preferences and not negatives:
        return []
    fab = memory_fabric.MemoryFabric(workspace_path)
    existing = {memory_candidates.key(e["body"]) for e in fab.list_entries(auto_refresh=False)}
    turn_ref = _coalesce_str(re.sub(r"[^A-Za-z0-9_-]", "_", str(job_id or "turn"))[:60], "turn")
    base_prov: dict = {"turn": f"@turn:{turn_ref}"}
    auto_pref = get_auto_adopt_preferences(db, lease)
    created = []
    for body in preferences:
        if memory_candidates.key(body) not in existing:
            prop = fab.propose_memory(title=_preference_title(body), body=body, claim_type="preference",
                                      provenance=base_prov, origin_chat=chat_id, origin_actor=lease.sid)
            created.append(_try_auto_approve_pref(fab, prop, auto_pref))
    neg_prov = {**base_prov, "data_sha256": sha_map}
    for body in negatives:
        if memory_candidates.key(body) not in existing:
            prop = fab.propose_memory(title=f"阴性/证伪记录：{body[:24]}", body=body, claim_type="negative_result", provenance=neg_prov, origin_chat=chat_id, origin_actor=lease.sid, created_by="agent")
            created.append(prop)
    return created


def _eligible_memory_ws(workspace_path: str | Path | None) -> Path | None:
    if workspace_path is None:
        return None
    ws = Path(workspace_path)
    return ws if ws.is_dir() and not ws.name.startswith(".personal-") else None


def evolve_from_turn(db, lease, chat_id: str, job_id: str, workspace_path: str | Path | None, *, prompt: str = "", final_text: str = "", exchanges: list | tuple = (), file_changes: list | tuple = ()) -> dict:
    try:
        _require_chat_scope(db, lease, chat_id)
    except Exception:
        return {"plan": None, "instructionSuggestions": [], "memories": []}
    jid = _coalesce_str(job_id, "turn")
    plan_state = sync_trajectory_steps(db, lease, chat_id, list(exchanges or ()), jid)
    if process_monitor.project_safe_mode(workspace_path):
        return {"plan": plan_state, "instructionSuggestions": [], "memories": []}
    draft = _original_draft(db, lease.sid, chat_id, jid, prompt)
    candidates = memory_candidates.from_draft(draft)
    if candidates is None:
        return {"plan": plan_state, "instructionSuggestions": [], "memories": []}
    preferences, directives = candidates
    suggestions = _record_instruction_suggestions(db, lease, chat_id, jid, directives)
    ws = _eligible_memory_ws(workspace_path)
    memories = _extract_turn_memories(db, lease, chat_id, jid, ws, preferences, final_text, list(file_changes or ()), exchanges) if ws else []
    return {"plan": plan_state, "instructionSuggestions": suggestions, "memories": memories}


def _open_standalone_db(project_path: str | Path):
    proj_db = Path(project_path).resolve() / ".sciauto" / "project.sqlite3"
    conn = sqlite3.connect(proj_db, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def tool_plan_update(ctx, args: dict) -> dict:
    if ctx.project_path is None or not ctx.chat_id or ctx.lease is None:
        raise ValueError("当前上下文缺少有效的工程会话绑定，无法更新会话计划")
    bound_db = getattr(ctx, "bound_db", None)
    if bound_db is not None:
        return {"ok": True, "plan": update_plan_from_agent(bound_db, ctx.lease, ctx.chat_id, args, ctx.project_path)}
    with closing(_open_standalone_db(ctx.project_path)) as wdb, wdb:
        return {"ok": True, "plan": update_plan_from_agent(wdb, ctx.lease, ctx.chat_id, args, ctx.project_path)}


def _list_delegated_history(db, lease, chat_id: str) -> list[dict]:
    if not chat_id or not turns.exists(db, "research_assignments"):
        return []
    rows = db.execute(
        "SELECT r.child, r.name, r.objective, r.prompt, c.model, c.label "
        "FROM research_assignments r JOIN chats c ON c.id = r.child "
        "WHERE r.parent=? AND r.generation=? AND c.actor=? ORDER BY r.rowid DESC LIMIT 20",
        (chat_id, lease.generation, lease.sid),
    ).fetchall()
    return [
        {"child": r[0], "role": r[1], "objective": r[2], "prompt": r[3], "model": r[4], "modelLabel": r[5]}
        for r in rows
    ]


def _lookup_assigned_child(db, lease, chat_id: str, cid: str) -> dict | None:
    if not turns.exists(db, "research_assignments"):
        return None
    row = db.execute(
        "SELECT r.child, r.name, r.objective, r.prompt, c.model, c.label "
        "FROM research_assignments r JOIN chats c ON c.id = r.child "
        "WHERE r.child=? AND r.parent=? AND r.generation=? AND c.actor=?",
        (cid, chat_id, lease.generation, lease.sid),
    ).fetchone()
    if not row:
        return None
    return {
        "childId": row[0],
        "role": row[1],
        "objective": row[2],
        "prompt": row[3],
        "model": row[4],
        "modelLabel": row[5],
        "status": "completed",
        "messages": turns.history(db, cid, display=True, evidence=True),
    }


def _lookup_parallel_lane_child(db, lease, chat_id: str, cid: str, workspace_path: Path | None) -> dict | None:
    if workspace_path is None:
        return None
    from . import parallel_subagents, tool_permissions
    runs = tool_permissions.session_run_ids(db, chat_id, lease, "") - {""}
    for lane in parallel_subagents.latest_lane_snapshot(workspace_path, runs).get("lanes", ()):
        if lane.get("childId") == cid:
            return {
                "childId": cid,
                "role": lane.get("role", cid),
                "objective": lane.get("objective", ""),
                "prompt": lane.get("systemPrompt", ""),
                "model": lane.get("model", ""),
                "modelLabel": lane.get("model", ""),
                "status": lane.get("status", "running"),
                "messages": [
                    {"role": "user", "content": _coalesce_str(lane.get("objective"), "并行只读专家审查子任务")},
                    {"role": "assistant", "content": _coalesce_str(lane.get("summary") or lane.get("liveText"), "正在执行只读核查…")},
                ],
                "lane": lane,
            }
    return None


def read_subagent_transcript(db, lease, chat_id: str, child_id: str, workspace_path: Path | None = None) -> dict:
    _require_chat_scope(db, lease, chat_id)
    cid = _coalesce_str(child_id, "")
    if not cid:
        raise ValueError("缺少子智能体标识")
    found = _lookup_assigned_child(db, lease, chat_id, cid) or _lookup_parallel_lane_child(db, lease, chat_id, cid, workspace_path)
    if found is None:
        raise PermissionError("该子智能体记录不属于当前会话或无权访问")
    return found


def _append_text(existing: str, addition: str, prefix: str = "", sep: str = "\n") -> str:
    base = str(existing or "").rstrip()
    formatted = f"{prefix}{addition}"
    return f"{base}{sep}{formatted}".strip() if base else formatted


def _decide_suggestion(backend, target_key: str, chat_id: str, args: dict) -> dict:
    sid = _coalesce_str(args.get("suggestionId"), "")
    decision = _coalesce_str(args.get("decision"), "dismiss")
    if decision not in ("adopt_chat", "adopt_project", "dismiss"):
        raise ValueError("无效的指令建议操作")
    from .event_log import get_workspace_guard_lock
    with backend.selected(target_key) as (project,lease,_), get_workspace_guard_lock(project.path):
        with project.transaction(write=True) as db:
            project.authorize(db,lease,"manage" if decision=="adopt_project" else "write")
            _require_chat_scope(db,lease,chat_id)
            row=db.execute("SELECT text,status FROM session_instruction_suggestions WHERE id=? AND chat=? AND actor=? AND generation=?",
                           (sid,chat_id,lease.sid,lease.generation)).fetchone() if turns.exists(db,"session_instruction_suggestions") else None
            if not row:
                raise PermissionError("该指令建议不属于当前会话")
            if row["status"] != "pending":
                if row["status"] != decision:
                    raise Busy("指令建议已处理")
                return {"ok":True,"suggestionId":sid,"decision":decision}
            text=_coalesce_str(args.get("editedText"),row["text"])
            if decision=="adopt_chat":
                cur=instruction_layers.current(db,lease,chat_id)
                snap=instruction_layers.snapshot(lease,chat_id,cur)
                instruction_layers.save(db,lease,chat_id,args.get("expectedVersion",snap["version"]),_append_text(cur,text,prefix="- ",sep="\n"))
            if decision!="adopt_project":
                db.execute("UPDATE session_instruction_suggestions SET status=? WHERE id=?",(decision,sid))
            else:
                db.execute("CREATE TABLE IF NOT EXISTS suggestion_publications(id TEXT PRIMARY KEY,version TEXT,body TEXT)")
                prior=db.execute("SELECT version,body FROM suggestion_publications WHERE id=?",(sid,)).fetchone()
        if decision=="adopt_project":
            import hashlib
            current=backend.project_instructions(target_key)
            # A previous publication may have reached disk before SQL settlement.
            already=prior and hashlib.sha256(prior["body"].encode()).hexdigest()==current["version"]
            if not already:
                expected=args.get("expectedVersion",current["version"])
                if expected!=current["version"]:
                    raise Busy("工程指令版本已改变，请刷新")
                body=_append_text(current["content"],text,prefix="- ",sep="\n")
                with project.transaction(write=True) as db:
                    db.execute("INSERT OR REPLACE INTO suggestion_publications VALUES(?,?,?)",(sid,expected,body))
                backend.save_project_instructions(target_key,expected,body)
            with project.transaction(write=True) as db:
                project.authorize(db,lease,"manage")
                db.execute("UPDATE session_instruction_suggestions SET status=? WHERE id=? AND status='pending'",(decision,sid))
                db.execute("DELETE FROM suggestion_publications WHERE id=?",(sid,))
    return {"ok": True, "suggestionId": sid, "decision": decision}


def _latest_sent_hits(db, lease, chat_id: str) -> list:
    if not chat_id or not turns.exists(db, "instruction_receipts"):
        return []
    row = db.execute(
        "SELECT r.sources FROM jobs j LEFT JOIN instruction_receipts r ON j.id=r.job "
        "WHERE j.chat=? AND j.actor=? AND j.generation=? AND j.status IN ('sent','done') "
        "ORDER BY j.rowid DESC LIMIT 1",
        (chat_id, lease.sid, lease.generation),
    ).fetchone()
    return json.loads(row[0]) if row and row[0] else []


def list_personas(db) -> list[dict]:
    items = [dict(p, builtin=True) for p in PERSONA_PRESETS]
    if db is not None and turns.exists(db, "custom_personas"):
        rows = db.execute("SELECT id, title, summary, content FROM custom_personas ORDER BY updated_ms DESC").fetchall()
        items.extend({"id": r[0], "title": r[1], "summary": r[2], "content": r[3], "builtin": False} for r in rows)
    return items


def save_custom_persona(db, *, title: str, summary: str, content: str, persona_id: str | None = None) -> dict:
    clean_title = _coalesce_str(title, "")[:80]
    clean_content = _coalesce_str(content, "")[:4000]
    clean_summary = _coalesce_str(summary, clean_content[:100])[:200]
    if not clean_title or not clean_content:
        raise ValueError("自定义学科人格需要非空的名称与正文指令")
    pid = re.sub(r"[^A-Za-z0-9_-]", "_", _coalesce_str(persona_id, f"custom_{uuid4().hex[:10]}"))[:48]
    if any(p["id"] == pid for p in PERSONA_PRESETS):
        pid = f"custom_{pid}"
    db.execute(CUSTOM_PERSONA_SCHEMA)
    db.execute("INSERT OR REPLACE INTO custom_personas VALUES(?,?,?,?,?)", (pid, clean_title, clean_summary, clean_content, _now_ms()))
    return {"id": pid, "title": clean_title, "summary": clean_summary, "content": clean_content, "builtin": False}


def delete_custom_persona(db, persona_id: str) -> dict:
    if turns.exists(db, "custom_personas"):
        db.execute("DELETE FROM custom_personas WHERE id=?", (str(persona_id or ""),))
    return {"ok": True, "deletedId": str(persona_id or "")}


def _read_db_rail_part(project, lease, chat_id: str) -> dict:
    from .event_log import get_workspace_guard_lock
    # Reading attached packages can acquire the workspace guard inside get_plan.
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db, lease, "read")
        ws = project.path
        plan = get_plan(db, lease, chat_id, ws) if chat_id else {**_empty_plan(), "summary": _summarize_steps([]), "activeHarnessPackages": builtin_harness.list_packages(ws)}
        chat_inst = instruction_layers.snapshot(lease, chat_id, instruction_layers.current(db, lease, chat_id)) if chat_id else {"exists": False, "content": "", "version": ""}
        chat_row = db.execute("SELECT model, label FROM chats WHERE id=?", (chat_id,)).fetchone() if chat_id else None
        return {
            "ws": ws,
            "writable": lease.role != "reader",
            "plan": plan,
            "chatInst": chat_inst,
            "suggestions": list_instruction_suggestions(db, lease, chat_id) if chat_id else [],
            "personas": list_personas(db),
            "autoPref": get_auto_adopt_preferences(db, lease),
            "delegated": _list_delegated_history(db, lease, chat_id) if chat_id else [],
            "reviewerPol": turns.reviewer_choice(db, chat_id) if chat_id else {"mode": "auto"},
            "leadModel": {"id": chat_row[0], "label": chat_row[1]} if chat_row else None,
            "sentHits": _latest_sent_hits(db, lease, chat_id),
        }


def _pending_preference_turn(item, chat, actor):
    """The opt-in covers the generated preference alone, never additional tool content."""
    prov = item["provenance"]
    if item["claim_type"] != "preference" or item["created_by"] != "agent" or item["scope"] != "project":
        return None
    if prov.get("_origin") != {"chat": chat, "actor": actor} or set(prov) != {"turn", "_origin", "_classification"}:
        return None
    if item["title"] != _preference_title(item["body"]) or not isinstance(prov["turn"], str):
        return None
    return prov["turn"].removeprefix("@turn:")


def _settle_pending_auto_prefs(ws, enabled, chat, actor):
    if not enabled or not chat or process_monitor.project_safe_mode(ws):
        return
    fab = memory_fabric.MemoryFabric(ws)
    prefs = [(i, turn) for i in fab.list_entries(review_state="proposed", auto_refresh=False)
             if (turn := _pending_preference_turn(i, chat, actor))]
    if not prefs:
        return
    path = Path(ws).resolve() / ".sciauto" / "project.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        for item, turn in prefs:
            draft = _original_draft(db, actor, chat, turn)
            candidates = memory_candidates.from_draft(draft)
            if candidates and item["body"] in candidates[0]:
                _try_auto_approve_pref(fab, item, True)


def _build_rail_snapshot(backend, target_key: str, chat_id: str, args: dict) -> dict:
    with backend.selected(target_key) as (project, lease, _):
        result = _selected_rail_snapshot(backend, target_key, project, lease, chat_id, args)
        project.check(lease)
        return result


def _selected_rail_snapshot(backend, target_key, project, lease, chat_id, args):
    from . import subagent_profiles
    db_part = _read_db_rail_part(project, lease, chat_id)
    ws = db_part["ws"]
    is_personal = ws == backend.personal_path
    if not is_personal:
        from .event_log import get_workspace_guard_lock
        with get_workspace_guard_lock(ws):
            if db_part["autoPref"] and lease.role in ("owner","editor"):
                project.check(lease,"write")
                _settle_pending_auto_prefs(ws,True,chat_id,lease.sid)
    proj_inst = backend.project_instructions(target_key) if not is_personal else {"exists": False, "content": "", "version": "", "canWrite": False}
    host_inst = backend.agent_file()
    rules = instruction_layers.inspect_rules(
        project, lease,
        target_paths=list(args.get("targetPaths") or ()),
        prompt_text="",
        host_text=host_inst.get("content", ""),
        project_text=proj_inst.get("content", ""),
        chat_text=db_part["chatInst"].get("content", ""),
    )
    builtin_profs = subagent_profiles.builtin_summaries(ws)
    return {
        "writable": db_part["writable"],
        "plan": db_part["plan"],
        "persona": {
            "hostInstruction": {"exists": bool(host_inst.get("content")), "preview": str(host_inst.get("content") or "")[:280]},
            "projectInstruction": proj_inst,
            "chatInstruction": {**db_part["chatInst"], "canWrite": db_part["writable"]},
            "hits": rules["hits"],
            "sentHits": db_part["sentHits"],
            "externalCandidates": rules["externalCandidates"],
            "suggestions": db_part["suggestions"],
            "presets": db_part["personas"],
        },
        "memory": {
            "directory": backend.memories(target_key) if not is_personal else {"entries": [], "canWrite": False},
            "policy": backend.memory_policy(target_key) if not is_personal else {"project": {"enabled": False, "revision": 0}, "notes": {}},
            "autoAdoptPreferences": db_part["autoPref"],
            "fabric": backend.lab_resources(target_key, "r12-memory-proposal", {"action": "list", "chat": chat_id}),
        },
        "agents": {
            "leadModel": db_part["leadModel"],
            "reviewerPolicy": db_part["reviewerPol"],
            "observedReviewer": backend.observed_reviewer(ws),
            "customAgents": backend.subagents(target_key) if not is_personal else {"items": [], "canWrite": False, "skills": []},
            "builtinProfiles": builtin_profs,
            "delegatedHistory": db_part["delegated"],
        },
    }


def _rail_plan_save(backend, target_key: str, chat_id: str, args: dict) -> dict:
    with backend.selected(target_key) as (project, lease, _), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        return {
            "plan": save_plan_from_human(
                db,
                lease,
                chat_id,
                expected_revision=int(args.get("expectedRevision") or 0),
                title=args.get("title"),
                steps=args.get("steps"),
                op=_coalesce_str(args.get("op"), "replace"),
                step=args.get("step"),
                step_id=args.get("stepId"),
                step_title=args.get("stepTitle"),
                status=args.get("status"),
                note=args.get("note"),
                direction=args.get("direction"),
                workspace_path=project.path,
            )
        }


def _rail_plan_promote(backend, target_key: str, chat_id: str, args: dict) -> dict:
    with backend.selected(target_key) as (project, lease, _), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        return promote_to_harness(
            db,
            lease,
            chat_id,
            project.path,
            expected_revision=int(args.get("expectedRevision") or 0),
            task_id=args.get("taskId"),
            domain=_coalesce_str(args.get("domain"), "research"),
        )


def _with_backend_tx(backend, target_key: str, write: bool, fn):
    with backend.selected(target_key) as (project, lease, _), project.transaction(write=write) as db:
        project.authorize(db, lease, "write" if write else "read")
        return fn(project, lease, db)


def _rail_apply_preset(backend, target_key: str, chat_id: str, args: dict) -> dict:
    preset_id = _coalesce_str(args.get("presetId"), "")
    preset = _with_backend_tx(backend, target_key, False, lambda _p, _l, db: next((p for p in list_personas(db) if p["id"] == preset_id), None))
    if preset is None:
        raise ValueError(f"未知的学科人格预设: {preset_id}")
    if _coalesce_str(args.get("scope"), "chat") == "project":
        cur_proj = backend.project_instructions(target_key)
        expected = _coalesce_str(args.get("expectedVersion"), cur_proj["version"])
        return {"projectInstruction": backend.save_project_instructions(target_key, expected, _append_text(cur_proj.get("content", ""), preset["content"], sep="\n\n"))}
    def _save_chat( _project, lease, db):
        _require_chat_scope(db, lease, chat_id)
        cur_txt = instruction_layers.current(db, lease, chat_id)
        cur_snap = instruction_layers.snapshot(lease, chat_id, cur_txt)
        expected = _coalesce_str(args.get("expectedVersion"), cur_snap["version"])
        return {"chatInstruction": instruction_layers.save(db, lease, chat_id, expected, _append_text(cur_txt, preset["content"], sep="\n\n")) | {"canWrite": True}}
    return _with_backend_tx(backend, target_key, True, _save_chat)


_RAIL_HANDLERS = {
    "snapshot": _build_rail_snapshot,
    "plan-save": _rail_plan_save,
    "plan-promote": _rail_plan_promote,
    "persona-apply-preset": _rail_apply_preset,
    "persona-save-custom": lambda b, k, _c, a: _with_backend_tx(b, k, True, lambda _p, _l, db: {"persona": save_custom_persona(db, title=a.get("title", ""), summary=a.get("summary", ""), content=a.get("content", ""), persona_id=a.get("id")), "presets": list_personas(db)}),
    "persona-delete-custom": lambda b, k, _c, a: _with_backend_tx(b, k, True, lambda _p, _l, db: delete_custom_persona(db, a.get("id", "")) | {"presets": list_personas(db)}),
    "persona-decide-suggestion": _decide_suggestion,
    "memory-toggle-pref-auto": lambda b, k, _c, a: _with_backend_tx(b, k, True, lambda _p, l, db: set_auto_adopt_preferences(db, l, bool(a.get("enabled")))),
    "subagent-transcript": lambda b, k, c, a: _with_backend_tx(b, k, False, lambda p, l, db: read_subagent_transcript(db, l, c, _coalesce_str(a.get("childId"), ""), p.path)),
}


def handle_context_rail_op(backend, target_key: str, args: dict) -> dict:
    action = _coalesce_str(args.get("action"), "snapshot")
    handler = _RAIL_HANDLERS.get(action)
    if handler is None:
        raise ValueError(f"未知的 r14-context-rail 操作: {action}")
    return handler(backend, target_key, _coalesce_str(args.get("chat"), ""), args)
