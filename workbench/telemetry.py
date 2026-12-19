"""Unified reasoning (thinking) summaries, CC Switch wire usage observer, token/package quota ledger, and paid-relay block telemetry."""
from collections import OrderedDict
import io
import json
import select
import socket
from threading import Lock
import time

from sciauto import catalog, messages

_LOCK = Lock()
_PAIR_ROUNDS = {}
BALANCE_WATERMARK = 50_000
BALANCE_FAMILIES = {"agy-claude--": ("claude-opus", "claude-sonnet"), "agy-gemini--": ("gemini-4-",)}


def balance_eligible(model, pool):
    return any(model.startswith(pool + family) for family in BALANCE_FAMILIES.get(pool, ()))


_CHAT_TELEMETRY = OrderedDict()
_GATEWAY_TOTALS = {
    "rounds": 0,
    "totalInputTokens": 0,
    "totalOutputTokens": 0,
    "blockedPaidRequests": 0,
    "blockedModels": [],
    "unverifiedBlocks": 0,
    "dispatches": {},
    "poolDispatches": {},
    "observedPaidDispatches": 0,
    "recentRounds": [],
}
DEFAULT_TOKEN_BUDGET_WARN = 200_000
DEFAULT_POOL_SOFT_LIMIT = 500_000


def _classify_quota_pool(host: str, model: str) -> str:
    h = str(host or "").casefold()
    m = str(model or "").casefold()
    if h == "paired_host":
        from .cc_native import PREFIX
        if m.startswith(PREFIX):
            return "codex_oauth"
        h = "antigravity" if m.startswith("agy-") else "codex-oauth" if m.startswith("codex-oauth--") else "cc_switch"
    if h in {"cc_switch","cc-switch"}:
        return "cc_switch"
    if h in {"codex","codex-oauth","codex_oauth"}:
        return "codex_oauth"
    if h in {"antigravity","agy"}:
        if "claude" in m:
            return "agy_claude"
        if "gemini" in m:
            return "agy_gemini"
        return "agy_other"
    return h or "unknown"



def reset_all():
    with _LOCK:
        _CHAT_TELEMETRY.clear()
        _CHAT_EVENTS.clear()
        _CHAT_CHILDREN.clear()
        _PAIR_ROUNDS.clear()
        _GATEWAY_TOTALS["rounds"] = 0
        _GATEWAY_TOTALS["totalInputTokens"] = 0
        _GATEWAY_TOTALS["totalOutputTokens"] = 0
        _GATEWAY_TOTALS["blockedPaidRequests"] = 0
        _GATEWAY_TOTALS["blockedModels"] = []
        _GATEWAY_TOTALS["unverifiedBlocks"] = 0
        _GATEWAY_TOTALS["dispatches"] = {}
        _GATEWAY_TOTALS["poolDispatches"] = {}
        _GATEWAY_TOTALS["observedPaidDispatches"] = 0
        _GATEWAY_TOTALS["recentRounds"] = []


def record_blocked_paid(model_id):
    with _LOCK:
        _GATEWAY_TOTALS["blockedPaidRequests"] += 1
        if model_id and model_id not in _GATEWAY_TOTALS["blockedModels"]:
            _GATEWAY_TOTALS["blockedModels"].append(str(model_id))


def record_unverified_block():
    with _LOCK:
        _GATEWAY_TOTALS["unverifiedBlocks"] += 1


def _handle_admission_block(kind: str, model_id: str = "") -> None:
    if kind == "paid":
        record_blocked_paid(model_id)
    else:
        record_unverified_block()


from sciauto.contracts import register_admission_observer as _register_admission_observer
_register_admission_observer(_handle_admission_block)


def record_dispatch(host, model_id):
    # The adapter supplies its identity at the final send boundary.
    from sciauto.route_policy import paid
    key = host
    pool = _classify_quota_pool(host,model_id)
    with _LOCK:
        counts = _GATEWAY_TOTALS["dispatches"]
        counts[key] = counts.get(key, 0) + 1
        by_pool = _GATEWAY_TOTALS["poolDispatches"]
        by_pool[pool] = by_pool.get(pool,0)+1
        if paid(host,model_id):
            _GATEWAY_TOTALS["observedPaidDispatches"] += 1


def _cache_observation(amount, incoming):
    # Messages adapters already convert input to the inclusive prompt total.
    return amount if type(amount) is int and 0 <= amount <= incoming else None


def record_gateway_round(
    *,
    host,
    model,
    requested_model="",
    effort="default",
    input_tokens=None,
    output_tokens=None,
    cache_read_tokens=None,
    thinking="",
    tool_count=0,
    stream_mode="batched",
    paired_identity=None,
    estimated=False,
):
    in_tok = max(0, int(input_tokens or 0))
    out_tok = max(0, int(output_tokens or 0))
    cached_tok = _cache_observation(cache_read_tokens, in_tok)
    estimated_tokens = in_tok + out_tok if estimated else 0
    if estimated:
        in_tok = out_tok = 0
        cached_tok = None
    pool = _classify_quota_pool(host, model)
    entry = {
        "at": round(time.time(), 3),
        "host": str(host or "unknown"),
        "pool": pool,
        "model": str(model or ""),
        "requestedModel": str(requested_model or model or ""),
        "effort": str(effort or "default"),
        "streamMode": stream_mode if stream_mode in ("live","unobserved") else "batched",
        "usageObserved": not estimated and (input_tokens is not None or output_tokens is not None),
        "usagePartial": not estimated and ((input_tokens is None) != (output_tokens is None)),
        "usageEstimated": bool(estimated),
        "estimatedTokens": estimated_tokens,
        "inputTokens": in_tok,
        "outputTokens": out_tok,
        "cacheReadTokens": cached_tok or 0,
        "cacheReported": cached_tok is not None and input_tokens is not None,
        "inputReported": input_tokens is not None and not estimated,
        "outputReported": output_tokens is not None and not estimated,
        "totalTokens": in_tok + out_tok,
        "toolCount": int(tool_count or 0),
        "thinkingPreview": str(thinking or "").strip()[:600],
    }
    with _LOCK:
        if paired_identity is not None:
            pin, expires, call_id = paired_identity
            for old in [k for k, (end, _) in _PAIR_ROUNDS.items() if end <= time.time()]:
                del _PAIR_ROUNDS[old]
            _, seen = _PAIR_ROUNDS.setdefault(pin, (expires, set()))
            if (model, call_id) in seen:
                return
            seen.add((model, call_id))
        _GATEWAY_TOTALS["rounds"] += 1
        _GATEWAY_TOTALS["totalInputTokens"] += in_tok
        _GATEWAY_TOTALS["totalOutputTokens"] += out_tok
        _GATEWAY_TOTALS["recentRounds"].append(entry)
        if len(_GATEWAY_TOTALS["recentRounds"]) > 64:
            _GATEWAY_TOTALS["recentRounds"] = _GATEWAY_TOTALS["recentRounds"][-64:]
    return entry


def record_model_reply(task, model, usage, blocks=()):
    options = (getattr(task, "turn", None) or {}).get("options") or {}
    thinking = "\n".join(b.get("thinking", "") for b in blocks if b.get("type") == "thinking")
    record_turn_telemetry(task.chat, task.id, model=model, effort=options.get("effort", "default"),
                          requested_model=getattr(getattr(task, "model", None), "id", ""),
                          usage=usage, thinking=thinking, phase=options.get("mode", "solo"))


def _combined_tokens(snapshot):
    # Budget warnings and family rollups include estimates. The reported ledger never does.
    return snapshot.get("totalTokens", 0) + snapshot.get("estimatedTokens", 0)


def record_turn_telemetry(chat_id, job_id, *, model="", requested_model="", effort="default", thinking="", usage=None, phase="", budget_limit=DEFAULT_TOKEN_BUDGET_WARN):
    if not chat_id:
        return None
    usage = usage or {}
    in_tok = usage.get("input_tokens", usage.get("inputTokens"))
    out_tok = usage.get("output_tokens", usage.get("outputTokens"))
    estimated = bool(usage.get("estimated")) and not usage.get("reported_partial") and (in_tok is not None or out_tok is not None)
    incoming, outgoing = max(0, int(in_tok or 0)), max(0, int(out_tok or 0))
    with _LOCK:
        cur = _CHAT_TELEMETRY.get(chat_id)
        if cur is None:
            cur = {
                "chat": chat_id,
                "rounds": 0,
                "inputReportedRounds": 0,
                "outputReportedRounds": 0,
                "incompleteUsageRounds": 0,
                "estimatedRounds": 0,
                "estimatedTokens": 0,
                "inputTokens": 0,
                "outputTokens": 0,
                "totalTokens": 0,
                "lastModel": "",
                "lastEffort": "default",
                "lastThinking": "",
                "lastJob": "",
                "phase": "",
                "budgetLimit": int(budget_limit or DEFAULT_TOKEN_BUDGET_WARN),
                "budgetWarning": False,
                "updatedAt": 0.0,
            }
            _CHAT_TELEMETRY[chat_id] = cur
            while len(_CHAT_TELEMETRY) > 256:
                _CHAT_TELEMETRY.popitem(last=False)
        cur["rounds"] += 1
        cache_read = _cache_observation(usage.get("cache_read_input_tokens", usage.get("cacheReadTokens")), incoming)
        timeline = cur.setdefault("timeline", [])
        timeline.append({"round": cur["rounds"], "at": round(time.time(), 3), "job": str(job_id or ""),
                         "requestedModel": str(requested_model or model), "model": str(model),
                         "inputTokens": incoming if in_tok is not None else None,
                         "outputTokens": outgoing if out_tok is not None else None,
                         "cacheReadTokens": None if estimated or in_tok is None else cache_read,
                         "usageEstimated": estimated})
        del timeline[:-48]
        cur["incompleteUsageRounds"] += int(estimated or in_tok is None or out_tok is None)
        if estimated:
            cur["estimatedRounds"] += 1
            cur["estimatedTokens"] += incoming + outgoing
        else:
            cur["inputReportedRounds"] += int(in_tok is not None)
            cur["outputReportedRounds"] += int(out_tok is not None)
            cur["inputTokens"] += incoming
            cur["outputTokens"] += outgoing
        cur["totalTokens"] = cur["inputTokens"] + cur["outputTokens"]
        if model:
            cur["lastModel"] = str(model)
        if effort:
            cur["lastEffort"] = str(effort)
        if thinking and str(thinking).strip():
            cur["lastThinking"] = str(thinking).strip()[:1200]
        if job_id:
            cur["lastJob"] = str(job_id)
        if phase:
            cur["phase"] = str(phase)
        cur["budgetWarning"] = _combined_tokens(cur) >= cur["budgetLimit"]
        cur["updatedAt"] = round(time.time(), 3)
        return {k: (list(v) if isinstance(v, list) else v) for k, v in cur.items()}


_CHAT_EVENTS: dict[str, list] = {}
_CHAT_CHILDREN: dict[str, list] = {}
CONTEXT_EVENT_KINDS = ("skill_loaded", "output_spilled", "tools_changed", "compaction", "handoff", "subagent_started")


def record_context_event(chat_id, kind, detail=""):
    """Annotate the context timeline with what changed the window: a skill body loaded, an output spilled to
    disk, the offered tool list changed (prompt-cache break), a compaction or a handoff."""
    if not chat_id or kind not in CONTEXT_EVENT_KINDS:
        return None
    with _LOCK:
        rounds = int((_CHAT_TELEMETRY.get(chat_id) or {}).get("rounds") or 0)
        ev = {"kind": kind, "detail": str(detail or "")[:160], "afterRound": rounds, "at": round(time.time(), 3)}
        events = _CHAT_EVENTS.setdefault(str(chat_id), [])
        events.append(ev)
        del events[:-64]
        while len(_CHAT_EVENTS) > 256:
            _CHAT_EVENTS.pop(next(iter(_CHAT_EVENTS)))
    return ev


def register_child_chat(parent_chat, child_id):
    if not parent_chat or not child_id:
        return
    with _LOCK:
        kids = _CHAT_CHILDREN.setdefault(str(parent_chat), [])
        if str(child_id) not in kids:
            kids.append(str(child_id))
            del kids[:-32]


def chat_snapshot(chat_id):
    with _LOCK:
        cur = _CHAT_TELEMETRY.get(chat_id)
        return dict(cur) if cur else {
            "chat": str(chat_id or ""),
            "rounds": 0,
            "inputReportedRounds": 0,
            "outputReportedRounds": 0,
            "incompleteUsageRounds": 0,
            "estimatedRounds": 0,
            "estimatedTokens": 0,
            "inputTokens": 0,
            "outputTokens": 0,
            "totalTokens": 0,
            "lastModel": "",
            "lastEffort": "default",
            "lastThinking": "",
            "lastJob": "",
            "phase": "",
            "budgetLimit": DEFAULT_TOKEN_BUDGET_WARN,
            "budgetWarning": False,
        }


def gateway_snapshot():
    with _LOCK:
        return {
            "rounds": _GATEWAY_TOTALS["rounds"],
            "totalInputTokens": _GATEWAY_TOTALS["totalInputTokens"],
            "totalOutputTokens": _GATEWAY_TOTALS["totalOutputTokens"],
            "totalTokens": _GATEWAY_TOTALS["totalInputTokens"] + _GATEWAY_TOTALS["totalOutputTokens"],
            "blockedPaidRequests": _GATEWAY_TOTALS["blockedPaidRequests"],
            "blockedModels": list(_GATEWAY_TOTALS["blockedModels"]),
            "recentRounds": list(_GATEWAY_TOTALS["recentRounds"][-12:]),
        }


def quota_ledger_snapshot(soft_limit: int = DEFAULT_POOL_SOFT_LIMIT, *, cc_snapshot: dict | None = None) -> dict:
    limit = max(1, int(soft_limit or DEFAULT_POOL_SOFT_LIMIT))
    pools = {
        "agy_claude": {"label": "Antigravity · Claude", "rounds": 0, "usedTokens": 0, "cachedTokens": 0, "limitSource": "estimated"},
        "agy_gemini": {"label": "Antigravity · Gemini", "rounds": 0, "usedTokens": 0, "cachedTokens": 0, "limitSource": "estimated"},
        "codex_oauth": {"label": "OpenAI Codex OAuth", "rounds": 0, "usedTokens": 0, "cachedTokens": 0, "limitSource": "estimated"},
        "cc_switch": {"label": "统一模型网关", "rounds": 0, "usedTokens": 0, "cachedTokens": 0, "limitSource": "estimated"},
    }
    with _LOCK:
        rounds_copy = list(_GATEWAY_TOTALS["recentRounds"])
        dispatches = dict(_GATEWAY_TOTALS["dispatches"])
        by_pool = dict(_GATEWAY_TOTALS["poolDispatches"])
        paid_dispatches = _GATEWAY_TOTALS["observedPaidDispatches"]
        unverified = _GATEWAY_TOTALS["unverifiedBlocks"]
        blocked_count = int(_GATEWAY_TOTALS["blockedPaidRequests"])
        blocked_models = list(_GATEWAY_TOTALS["blockedModels"])
    for r in rounds_copy:
        key = r.get("pool") or _classify_quota_pool(r.get("host", ""), r.get("model", ""))
        bucket = pools.setdefault(
            key,
            {"label": key, "rounds": 0, "usedTokens": 0, "cachedTokens": 0, "limitSource": "estimated"},
        )
        bucket["unreportedRounds"] = bucket.get("unreportedRounds", 0) + int(not r["usageObserved"] and not r["usageEstimated"])
        bucket["estimatedRounds"] = bucket.get("estimatedRounds", 0) + int(r["usageEstimated"])
        bucket["estimatedTokens"] = bucket.get("estimatedTokens", 0) + r["estimatedTokens"]
        bucket["partialRounds"] = bucket.get("partialRounds", 0) + int(r["usagePartial"])
        bucket["rounds"] += 1
        bucket["usedTokens"] += int(r.get("totalTokens") or 0)
        bucket["cachedTokens"] += int(r.get("cacheReadTokens") or 0)
    for key, n in by_pool.items():
        bucket = pools.setdefault(key, {"label": key, "rounds": 0, "usedTokens": 0, "cachedTokens": 0, "limitSource": "estimated"})
        bucket["dispatchAttempts"] = n
    for bucket in pools.values():
        bucket.setdefault("dispatchAttempts", 0)
        bucket.setdefault("unreportedRounds", 0)
        bucket.setdefault("partialRounds", 0)
        bucket.setdefault("estimatedRounds", 0)
        bucket.setdefault("estimatedTokens", 0)
        bucket["softLimit"] = limit
        bucket["utilizationPct"] = min(100.0, round(bucket["usedTokens"] * 100.0 / limit, 2))

    usage_source = "本进程最近 64 个已记录回合，估算用量和缓存命中单列。供应商余额未知。"
    if isinstance(cc_snapshot, dict) and cc_snapshot.get("configured"):
        today_info = cc_snapshot.get("today") or {}
        month_info = cc_snapshot.get("month") or {}
        cc_pool = pools["cc_switch"]
        cc_pool["usedTokens"] = max(int(cc_pool.get("usedTokens") or 0), int(today_info.get("totalTokens") or 0))
        cc_pool["cachedTokens"] = max(int(cc_pool.get("cachedTokens") or 0), int(today_info.get("cacheReadTokens") or 0))
        cc_pool["rounds"] = max(int(cc_pool.get("rounds") or 0), int(today_info.get("requests") or 0))
        cc_pool["todayCostUsd"] = float(today_info.get("costUsd") or 0.0)
        cc_pool["todayLimitUsd"] = today_info.get("limitUsd")
        cc_pool["monthCostUsd"] = float(month_info.get("costUsd") or 0.0)
        cc_pool["monthLimitUsd"] = month_info.get("limitUsd")
        if today_info.get("utilizationPct") is not None:
            cc_pool["utilizationPct"] = float(today_info["utilizationPct"])
            cc_pool["limitSource"] = "cc_switch_package"
        for tier in cc_snapshot.get("quotaTiers") or ():
            if not isinstance(tier, dict):
                continue
            tid = str(tier.get("name") or tier.get("id") or "").casefold()
            pct = tier.get("utilizationPct") if tier.get("utilizationPct") is not None else tier.get("fiveHourUtilizationPct")
            if pct is None:
                continue
            target_key = (
                "agy_claude"
                if ("claude" in tid or "third_party" in tid)
                else "agy_gemini"
                if "gemini" in tid
                else "codex_oauth"
                if "codex" in tid
                else None
            )
            if target_key and target_key in pools:
                is_weekly = "weekly" in tid
                if is_weekly:
                    pools[target_key]["weeklyUtilizationPct"] = float(pct)
                else:
                    pools[target_key]["utilizationPct"] = float(pct)
                if tier.get("resetsAt") or tier.get("fiveHourResetsAt") or tier.get("weeklyResetsAt"):
                    pools[target_key]["resetsAt"] = tier.get("resetsAt") or tier.get("fiveHourResetsAt") or tier.get("weeklyResetsAt")
                pools[target_key]["limitSource"] = "cc_switch_quota_tier"
        usage_source = "已聚合统一模型网关只读流量账本（按日汇总 + 实时日志）、5h/周配额水位与当前会话实时增量。"

    return {
        "a6apiCount": paid_dispatches,
        "observationScope": "ccswitch-unified-ledger" if (isinstance(cc_snapshot, dict) and cc_snapshot.get("configured")) else "local-process-egress",
        "observedAtMs": int(time.time() * 1000),
        "windowRounds": 64,
        "providerRemaining": None,
        "usageSource": usage_source,
        "softLimitSource": f"本地软上限 {limit:,} token；相差 {BALANCE_WATERMARK:,} token 时仅在符合均衡资格的系列中调度（{', '.join(f for families in BALANCE_FAMILIES.values() for f in families)}）。",
        "dispatchAttempts": dispatches,
        "countSource": "发送尝试按本进程实际出口累计。受控模型网关按出口与型号标识统计。供应商下游与账单未观测。",
        "unverifiedBlockedCount": unverified,
        "a6apiBlockedCount": blocked_count,
        "a6apiBlockedModels": blocked_models,
        "pools": pools,
    }


class ForwardedReply(io.RawIOBase):
    """Forward upstream loopback reply bytes to the client socket while exposing a readable stream for usage observation."""

    def __init__(self, upstream, client):
        self.upstream = upstream
        self.client = client
        self.forwarded = False

    def readable(self):
        return True

    def readinto(self, dest):
        while True:
            ready, _, _ = select.select([self.upstream, self.client], [], [], 1.0)
            if self.client in ready and not self.client.recv(1, socket.MSG_PEEK):
                raise ConnectionAbortedError("local client closed its response")
            if self.upstream in ready:
                chunk = self.upstream.recv(len(dest))
                if chunk:
                    self.forwarded = True
                    self.client.sendall(chunk)
                    dest[: len(chunk)] = chunk
                return len(chunk)


def observe_cc_reply(reader, model: str) -> bool:
    code, media, headers = catalog.response_head(reader)
    if code != 200 or media not in (b"text/event-stream", b"application/json"):
        return False
    parts = catalog.body_parts(reader, headers, 1 << 20, require_eof=False)
    usage: dict = {}
    if media == b"text/event-stream":
        reason, _ = messages.parse_chunks(parts, model, lambda *_args: None, usage, strict_model=True)
        if not reason:
            return False
    else:
        obj = json.loads(b"".join(parts), object_pairs_hook=catalog._unique_fields)
        if not (
            isinstance(obj, dict)
            and obj.get("type") == "message"
            and obj.get("role") == "assistant"
            and messages.canonical_model(obj.get("model")) == messages.canonical_model(model)
            and isinstance(obj.get("content"), list)
            and isinstance(obj.get("stop_reason"), str)
            and obj["stop_reason"]
        ):
            return False
        usage = messages.message_usage(obj)
    record_gateway_round(
        host="cc_switch",
        model=model,
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        cache_read_tokens=usage.get("cache_read_input_tokens"),
        estimated=usage.get("estimated", False),
        stream_mode="unobserved",
    )
    return True


def relay_cc_reply(stream, model: str) -> None:
    with io.BufferedReader(stream) as reader:
        try:
            if observe_cc_reply(reader, model):
                return
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass
        while reader.read1(8192):
            pass


def _gateway_point(index, row):
    cached = row["cacheReadTokens"] if row.get("cacheReported") else None
    incoming = row["inputTokens"] if row.get("inputReported") else None
    return {
        "round": index, "at": row.get("at"), "model": row.get("model", ""),
        "requestedModel": row.get("requestedModel") or row.get("model", ""),
        "inputTokens": incoming, "outputTokens": row["outputTokens"] if row.get("outputReported") else None,
        "cacheReadTokens": cached, "usageEstimated": row["usageEstimated"],
        "cacheHitPct": round(cached * 100.0 / incoming, 2) if cached is not None and incoming else None,
    }


def _family_usage(chat_id, parent, children):
    snapshots = [parent, *(child for _, child in children)]
    reports = ("inputReportedRounds", "outputReportedRounds", "estimatedRounds")
    return {
        "parent": chat_id, "parentTokens": _combined_tokens(parent),
        "children": [
            {"chat": c, "totalTokens": _combined_tokens(s), "rounds": s.get("rounds", 0),
             "estimatedTokens": s.get("estimatedTokens", 0), "usageEstimated": bool(s.get("estimatedRounds"))}
            for c, s in children
        ],
        "familyTotalTokens": sum(map(_combined_tokens, snapshots)),
        "estimatedTokens": sum(s.get("estimatedTokens", 0) for s in snapshots),
        "hasUsage": any(s.get(key) for s in snapshots for key in reports),
        "incompleteUsageRounds": sum(s.get("incompleteUsageRounds", 0) for s in snapshots),
    }


def context_efficiency_snapshot(chat_id: str = "") -> dict:
    """`dsh-context` Context Timeline, Prompt Cache-Hit %, and Parent + Subagent Fleet Token Roll-up."""
    with _LOCK:
        rounds_copy = list(_GATEWAY_TOTALS["recentRounds"])
        chat_snap = dict(_CHAT_TELEMETRY.get(chat_id, {}))
        turns = list(chat_snap.pop("timeline", ()))
        fleet_total = sum(map(_combined_tokens, _CHAT_TELEMETRY.values()))
        events = list(_CHAT_EVENTS.get(chat_id, ()))
        children = [(c, dict(_CHAT_TELEMETRY.get(c, {}))) for c in _CHAT_CHILDREN.get(chat_id, ())]
    chat_timeline = [dict(r, events=[e for e in events if e["afterRound"] == r["round"]]) for r in turns]
    family = _family_usage(chat_id, chat_snap, children) if chat_id else None
    total_in = sum(r["inputTokens"] for r in rounds_copy)
    total_out = sum(r["outputTokens"] for r in rounds_copy)
    total_cached = sum(r["cacheReadTokens"] for r in rounds_copy)
    denom = sum(r["inputTokens"] for r in rounds_copy if r.get("cacheReported"))
    cache_hit_pct = round(total_cached * 100.0 / denom, 2) if denom else None
    timeline = [_gateway_point(i, r) for i, r in enumerate(rounds_copy[-24:], 1)]
    return {
        "ok": True,
        "roundsObserved": len(rounds_copy),
        "totalInputTokens": total_in,
        "totalOutputTokens": total_out,
        "totalCacheReadTokens": total_cached,
        "cacheHitPct": cache_hit_pct,
        "fleetTotalTokens": max(fleet_total, total_in + total_out),
        "activeChat": {key: value for key, value in chat_snap.items() if key not in ("lastThinking", "lastJob")},
        "timeline": timeline,
        "chatTimeline": chat_timeline,
        "events": events,
        "family": family,
    }
