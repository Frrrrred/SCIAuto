"""Human Supervision, Watermarks, Process.md Handoff, Blind Vault & AttentionQueue RPC Router (`frontend/rpc/supervision_rpc.py`)."""
from __future__ import annotations

import json
import re
from uuid import uuid4

from sciauto.contracts import DomainError
from workbench import dag_executor, experience_evolver, handoff_policy, memory_fabric, process_handoff, provenance, turns


def _policy_response(values):
    bounds = dict(minSoft=handoff_policy.MIN_SOFT_PCT, maxSoft=handoff_policy.MAX_SOFT_PCT,
                  maxHard=handoff_policy.MAX_HARD_PCT)
    return dict(ok=True, watermarkBounds=bounds, **values)


def _handle_watermarks(lib, _key, _args: dict) -> dict:
    import local_host_desktop

    prefs = local_host_desktop.preferences(lib)
    if _key:
        with lib.selected(_key) as (p,lease,_), p.transaction() as db:
            p.authorize(db,lease)
            return _policy_response(handoff_policy.effective(db, prefs))
    return _personal_policy(prefs)


def _personal_policy(prefs):
    return _policy_response({key: prefs[key] for key in ("softWatermarkPct", "hardWatermarkPct", "autoHandoff", "version")})


def _handle_set_watermarks(lib, _key, args: dict) -> dict:
    import local_host_desktop

    if "autoHandoff" in args and type(args["autoHandoff"]) is not bool:
        raise DomainError("invalid_auto_handoff", "autoHandoff 必须是 JSON 布尔值", http_status=422)
    prefs = local_host_desktop.preferences(lib)
    if _key:
        with lib.selected(_key) as (p,lease,_), p.transaction(write=True) as db:
            p.authorize(db,lease,"write")
            return _policy_response(handoff_policy.save(db, prefs, args))
    changes = {k: args[k] for k in ("softWatermarkPct", "hardWatermarkPct", "autoHandoff") if k in args}
    return _personal_policy(local_host_desktop.set_preferences(lib, changes, args.get("version", prefs["version"])))


def _handle_process_md(lib, key, _args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        return process_handoff.read_process_md(project.path)


def _handle_save_process_md(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "write")
        ws = project.path
        chat_id = str(args.get("chat") or "").strip()
        raw_content = str(args.get("content") or "")
        if not raw_content.strip():
            prefs = lib.preferences()
            with project.transaction() as db:
                project.authorize(db, lease, "write")
                if chat_id:
                    _jobs._chat(db, lease, chat_id)
                policy = handoff_policy.effective(db, prefs, chat_id)
            res_m = process_handoff.auto_maintain_process_md(ws, chat_id=chat_id, policy=policy)
            lib._publish_event("files", project=target_key)
            return res_m
        res_s = process_handoff.save_process_md(
            ws,
            raw_content,
            sync_docs_handoff=True,
            expected_sha256=args.get("expectedSha256"),
            expected_mirror_sha256=args.get("expectedMirrorSha256"),
        )
        lib._publish_event("files", project=target_key)
        return res_s


def _handle_chat_bootstrap(lib, key, args: dict) -> dict:
    import local_turns

    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        ws = project.path
        chat_id = str(args.get("chat") or "").strip()
        with project.transaction() as db:
            project.authorize(db,lease)
            _jobs._chat(db,lease,chat_id)
        boot = local_turns.get_chat_bootstrap(ws,chat_id)
        return {
            "ok": boot is not None,
            "chatId": chat_id,
            "bootstrapPrompt": (boot or {}).get("bootstrapPrompt", ""),
            "sourceChat": (boot or {}).get("sourceChat", ""),
            "handoffPath": (boot or {}).get("handoffPath", "Process.md"),
            "relayedWorkflows": (boot or {}).get("relayedWorkflows", []),
        }


def _handle_clean_window_handoff(lib, key, args: dict) -> dict:
    import local_turns

    auto_run = args.get("autoContinue", False)
    if type(auto_run) is not bool:
        raise DomainError("invalid_auto_continue", "autoContinue 必须是 JSON 布尔值", http_status=422)
    intent_hex = args["intent"] if "intent" in args else uuid4().hex
    if not isinstance(intent_hex, str) or not re.fullmatch(r"[0-9a-f]{32}", intent_hex):
        raise DomainError("invalid_handoff_intent", "交接请求标识须为 32 位小写十六进制字符串", http_status=422)
    target_key = lib._home_target_key(key)
    src_chat = str(args.get("chat") or "").strip()
    note = str(args.get("customNote") or args.get("note") or "")
    job_id = str(args.get("job") or "").strip() or None
    relayed = local_turns.handoff_clean_chat(
        lib,
        target_key,
        src_chat,
        intent_hex,
        custom_note=note,
        job=job_id,
        auto_continue=auto_run,
    )
    return {"ok": True, "targetChatId": relayed["id"], **relayed}


def _handle_blind_vault(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        ws = project.path
        vault_op = str(args.get("vaultOp") or "status").strip().lower()
        project.check(lease, "read" if vault_op == "status" else "write")
        led = provenance.ProvenanceLedger(ws)
        if vault_op == "status":
            return led.blind_vault_snapshot()
        if vault_op == "seal":
            receipt = led.set_blind_lock(
                str(args.get("path") or ""),
                reason=str(args.get("reason") or "分析方案冻结前盲法封存"),
                actor=str(args.get("actor") or "user"),
            )
            lib._publish_event("files", project=target_key)
            return {"ok": True, "receipt": receipt, "lockedPaths": led.list_blind_locks()}
        if vault_op == "unseal":
            receipt = led.unblind(
                str(args.get("path") or ""),
                approved_by=str(args.get("approvedBy") or ""),
                rationale=str(args.get("rationale") or ""),
            )
            lib._publish_event("files", project=target_key)
            return {"ok": True, "receipt": receipt, "lockedPaths": led.list_blind_locks()}
        raise DomainError("unknown_vault_op", f"未知的盲法保管库操作: {vault_op}", http_status=400)


def _handle_attention_queue(lib, key, args: dict) -> dict:
    """Unified zero-polling `AttentionQueue` snapshot aggregating all blocking human checkpoints."""
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        ws = project.path
        chat_id = str(args.get("chat") or "").strip()
        items: list[dict] = []

        # 1. Active DAG human gates (`awaiting_human_gate`)
        for wf in dag_executor.list_active_workflows(ws, chat_id=chat_id):
            if wf.get("status") == "awaiting_human_gate":
                items.append(
                    {
                        "id": f"dag_gate:{wf['id']}",
                        "checkpoint": 2,
                        "kind": "dag_breakpoint",
                        "severity": "action_required",
                        "title": f"实验工作流断点待确认：{wf.get('objective') or wf['id']}",
                        "targetSurface": "/lab",
                        "anchorSelector": "[data-dag-approve-gate]",
                        "workflowId": wf["id"],
                    }
                )

        # 2. Blind vault sealed holdout datasets
        led = provenance.ProvenanceLedger(ws)
        locked_paths = led.list_blind_locks()
        if locked_paths:
            items.append(
                {
                    "id": "blind_vault:sealed",
                    "checkpoint": 3,
                    "kind": "blind_vault",
                    "severity": "info",
                    "title": f"盲法测试集封存保护中（{len(locked_paths)} 份）",
                    "targetSurface": "/lab",
                    "anchorSelector": "[data-blind-vault]",
                    "lockedCount": len(locked_paths),
                }
            )

        # 3. Candidate micro-skills & hypothesis evolution proposals
        ms_snap = experience_evolver.RepoMicroSkillStore(ws).snapshot()
        fab = memory_fabric.MemoryFabric(ws)
        proposals = fab.list_hypothesis_proposals()
        cand_total = len(ms_snap.get("candidates") or ()) + len(proposals)
        if cand_total > 0:
            items.append(
                {
                    "id": "evolution:pending_review",
                    "checkpoint": 4,
                    "kind": "evolution_review",
                    "severity": "action_required",
                    "title": f"待审阅经验与假设演化提案（{cand_total} 项）",
                    "targetSurface": "/",
                    "rightTab": "memory",
                    "anchorSelector": "[data-candidate-review-card]",
                    "count": cand_total,
                }
            )

        return {"ok": True, "count": len(items), "items": items}


def register_actions(reg) -> None:
    from .registry import RpcActionSpec

    reg.register(RpcActionSpec("watermarks", _handle_watermarks, requires_project=False, access_mode="read", domain="supervision"))
    reg.register(RpcActionSpec("set-watermarks", _handle_set_watermarks, requires_project=False, access_mode="write", domain="supervision"))
    reg.register(RpcActionSpec("process-md", _handle_process_md, access_mode="read", domain="supervision"))
    reg.register(RpcActionSpec("save-process-md", _handle_save_process_md, access_mode="write", domain="supervision"))
    reg.register(RpcActionSpec("chat-bootstrap", _handle_chat_bootstrap, access_mode="read", domain="supervision"))
    reg.register(RpcActionSpec("clean-window-handoff", _handle_clean_window_handoff, access_mode="write", domain="supervision"))
    reg.register(RpcActionSpec("blind-vault", _handle_blind_vault, access_mode="write", domain="supervision"))
    reg.register(RpcActionSpec("attention-queue", _handle_attention_queue, access_mode="read", domain="supervision"))
