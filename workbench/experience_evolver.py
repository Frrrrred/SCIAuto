"""Dynamic Experience Distillation, Candidate Review Pool, Exponential Decay, and Trajectory-to-Benchmark Exporter.

Implements clean-room mechanisms inspired by:
- Microsoft TokenEconomizer (`CANDIDATE -> ACTIVE` promotion, $0.8^{\\Delta t}$ decay, high-stakes `HARD_KILL`, and P90 LoopGuard envelope)
- Magpie (`To review` candidate pool + SHA-256 hand-edit immunity so user-authored rules are never overwritten)
- Superpowers / PDF #2 §6 (3-Fix Circuit Breaker & dual-perspective stop-loss escalation)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from .event_log import host_control_write_scope, record_host_file_digest
from .identity import atomic_write_bytes

MAX_MICRO_SKILLS = 3
GAMMA_DECAY = 0.8
LAMBDA_PENALTY = 5.0
K_PROMOTE = 3
CASE_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")


def _rule_sha(text: str) -> str:
    return hashlib.sha256(str(text or "").strip().encode("utf-8")).hexdigest()


class RepoMicroSkillStore:
    """Maintains project-scoped verified micro-skills plus a `candidates` review pool."""

    def __init__(self, workspace_path: str | Path, *, max_skills: int = MAX_MICRO_SKILLS) -> None:
        self.root = Path(workspace_path).resolve()
        self.max_skills = max(1, min(int(max_skills), 8))
        self.ctrl_dir = self.root / ".sciauto"
        self.ctrl_dir.mkdir(parents=True, exist_ok=True)
        self.store_path = self.ctrl_dir / "micro_skills.json"

    def _load_state(self) -> dict:
        if not self.store_path.is_file():
            return {"active": [], "candidates": [], "evicted": [], "seq": 0}
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("active"), list):
                data.setdefault("candidates", [])
                data.setdefault("evicted", [])
                data.setdefault("seq", 0)
                # Detect user hand-edits on disk via `ruleSha256` -> promote to `user_edited` immunity!
                for item in data["active"]:
                    saved_sha = item.get("ruleSha256")
                    if saved_sha and _rule_sha(item.get("rule", "")) != saved_sha:
                        item["origin"] = "user_edited"
                        item["ruleSha256"] = _rule_sha(item.get("rule", ""))
                return data
        except (OSError, ValueError, TypeError):
            pass
        return {"active": [], "candidates": [], "evicted": [], "seq": 0}

    def _save_state(self, state: dict) -> None:
        raw = (json.dumps(state, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        with host_control_write_scope(self.store_path):
            atomic_write_bytes(self.store_path, raw, retry_perm=True)
            record_host_file_digest(self.store_path, sha, raw)

    def list_active(self) -> list[dict]:
        return list(self._load_state()["active"])

    def list_candidates(self) -> list[dict]:
        return list(self._load_state()["candidates"])

    def snapshot(self) -> dict:
        raw = self._load_state()
        return {
            "active": list(raw.get("active") or ()),
            "candidates": list(raw.get("candidates") or ()),
            "evicted": list((raw.get("evicted") or ())[-6:]),
            "maxSkills": self.max_skills,
        }

    @staticmethod
    def _is_user_protected(item: dict) -> bool:
        return str(item.get("origin") or "") in ("user", "user_edited", "user_promoted")

    @staticmethod
    def _decay_score(item: dict, now_seq: int) -> float:
        confirms = item.get("confirmSeqs") or [int(item.get("admittedSeq") or now_seq)]
        contradicts = item.get("contradictSeqs") or []
        pos = sum(GAMMA_DECAY ** max(0, now_seq - int(s)) for s in confirms)
        neg = LAMBDA_PENALTY * sum(GAMMA_DECAY ** max(0, now_seq - int(s)) for s in contradicts)
        return round(pos - neg, 4)

    def admit_skill(
        self,
        *,
        skill_id: str,
        title: str,
        slot: str,
        trigger_keywords: list[str],
        rule: str,
        verification_passed: bool,
        evidence_ref: str,
        contradicts_id: str = "",
        high_stakes: bool = False,
        origin: str = "verified",
    ) -> dict:
        if not verification_passed or not str(evidence_ref or "").strip():
            raise ValueError("微技能准入被拒：必须附带已通过的验证证据 (verification_passed=True 且非空 evidence_ref)")
        sid = str(skill_id or "").strip()
        clean_title = str(title or "").strip()[:120]
        clean_slot = str(slot or sid).strip().lower()[:64]
        clean_rule = str(rule or "").strip()[:600]
        kws = [str(k).strip().casefold() for k in (trigger_keywords or ()) if str(k).strip()]
        if not sid or not clean_title or not clean_rule:
            raise ValueError("微技能须提供非空 skill_id, title 与 rule")

        state = self._load_state()
        seq = int(state.get("seq") or 0) + 1
        state["seq"] = seq
        active: list[dict] = list(state.get("active") or [])
        evicted: list[dict] = list(state.get("evicted") or [])

        kept: list[dict] = []
        for item in active:
            if item["id"] in (sid, contradicts_id) or (clean_slot and item.get("slot") == clean_slot):
                if self._is_user_protected(item) and origin not in ("user", "user_edited", "user_promoted") and item["id"] != sid:
                    kept.append(item)
                else:
                    evicted.append({**item, "evictedReason": f"superseded_by:{sid}", "evictedSeq": seq})
            else:
                kept.append(item)
        active = kept

        non_protected = [x for x in active if not self._is_user_protected(x)]
        while len(active) >= self.max_skills and non_protected:
            victim = min(non_protected, key=lambda x: (int(x.get("hits") or 0), self._decay_score(x, seq), int(x.get("admittedSeq") or 0)))
            active.remove(victim)
            non_protected.remove(victim)
            evicted.append({**victim, "evictedReason": "capacity_k_cap", "evictedSeq": seq})

        entry = {
            "id": sid,
            "title": clean_title,
            "slot": clean_slot,
            "triggerKeywords": kws,
            "rule": clean_rule,
            "ruleSha256": _rule_sha(clean_rule),
            "evidenceRef": str(evidence_ref).strip()[:240],
            "highStakes": bool(high_stakes),
            "origin": str(origin or "verified"),
            "hits": 0,
            "admittedSeq": seq,
            "confirmSeqs": [seq],
            "contradictSeqs": [],
            "updatedAt": round(time.time(), 3),
        }
        active.append(entry)
        state["active"] = active
        state["evicted"] = evicted[-24:]
        self._save_state(state)
        return entry

    @staticmethod
    def _normalize_exchange_steps(exchanges: list | tuple) -> list[dict]:
        steps: list[dict] = []
        for entry in exchanges or ():
            if isinstance(entry, dict) and ("tool" in entry or "result" in entry):
                steps.append(entry)
                continue
            if isinstance(entry, (list, tuple)) and len(entry) == 2:
                asst_msg, user_msg = entry[0], entry[1]
                if not isinstance(asst_msg, dict) or not isinstance(user_msg, dict):
                    continue
                calls_by_id: dict[str, dict] = {}
                for blk in asst_msg.get("content") or ():
                    if isinstance(blk, dict) and blk.get("type") == "tool_use" and blk.get("id"):
                        calls_by_id[str(blk["id"])] = blk
                for res_blk in user_msg.get("content") or ():
                    if isinstance(res_blk, dict) and res_blk.get("type") == "tool_result":
                        cid = str(res_blk.get("tool_use_id") or "")
                        call_blk = calls_by_id.get(cid, {})
                        steps.append(
                            {
                                "tool": str(call_blk.get("name") or ""),
                                "args": call_blk.get("input") if isinstance(call_blk.get("input"), dict) else {},
                                "result": res_blk.get("content"),
                                "is_error": bool(res_blk.get("is_error")),
                            }
                        )
        return steps

    def observe_turn_trajectory(
        self,
        *,
        job_id: str,
        exchanges: list | tuple,
        prompt: str = "",
        session_id: str = "",
    ) -> dict | None:
        """Zero-LLM deterministic distiller (`EnvFactsDistiller` pattern):
        1) Parses BOTH live `[assistant_msg, user_msg]` exchange pairs AND flat test step dicts.
        2) Automatically calls `record_contradiction` on any active micro-skill matched by `prompt` when the turn hits a tool failure.
        3) Captures real `(failed_args, error_sig, fixed_args)` recovery pairs into `candidates`.
        4) With `session_id`, tracks failure signatures across sessions (TokenEconomizer k=3, see `_observe_session_failures`).
        """
        ex_list = self._normalize_exchange_steps(exchanges)
        if not ex_list:
            return None
        if session_id:
            self._observe_session_failures(str(session_id), ex_list)

        last_fail = None
        recovery = None
        any_failed_err = ""
        for item in ex_list:
            res = item.get("result")
            if isinstance(res, str):
                try:
                    res = json.loads(res)
                except Exception:
                    res = {"ok": not bool(item.get("is_error")), "error": res[:200] if item.get("is_error") else ""}
            if not isinstance(res, dict):
                continue
            failed = bool(item.get("is_error")) or res.get("ok") is False or (res.get("exitCode") not in (None, 0))
            if failed:
                last_fail = (item, res)
                if not any_failed_err:
                    any_failed_err = str(res.get("stderr") or res.get("error") or "tool_error")[:100]
            elif last_fail is not None and (res.get("ok") is True or res.get("exitCode") == 0):
                if item.get("tool") == last_fail[0].get("tool"):
                    recovery = (last_fail[0], last_fail[1], item, res)
                    break

        low_prompt = str(prompt or "").casefold()
        if any_failed_err and low_prompt:
            for active_item in list(self.list_active()):
                kws = active_item.get("triggerKeywords") or []
                if kws and any(kw in low_prompt for kw in kws):
                    self.record_contradiction(active_item["id"], reason=f"{job_id}: {any_failed_err}")

        if recovery is None:
            return None

        fail_call, fail_res, ok_call, _ = recovery
        tool_name = str(ok_call.get("tool") or "tool")
        err_text = str(fail_res.get("stderr") or fail_res.get("error") or "")[:140].strip()
        fail_args = fail_call.get("args") or fail_call.get("input") or {}
        ok_args = ok_call.get("args") or ok_call.get("input") or {}
        if tool_name == "sciauto_run_command" and isinstance(ok_args.get("argv"), list):
            bad_cmd = " ".join(str(x) for x in (fail_args.get("argv") or ())[:6])
            cmd_str = " ".join(str(x) for x in ok_args["argv"][:6])
            kws = [str(x).lower() for x in ok_args["argv"][:3] if len(str(x)) >= 2 and not str(x).startswith("-")]
            title = f"命令环境修正：{cmd_str[:48]}"
            bad_hint = f"（替代失败参数 `{bad_cmd}`）" if bad_cmd and bad_cmd != cmd_str else ""
            rule = f"当执行命令遇到 `{err_text[:80] or '环境路径异常'}` 时{bad_hint}，优先使用已验证调用格式：`{cmd_str}`。"
            slot = f"cmd:{(kws[0] if kws else 'exec')}"
        else:
            kws = [tool_name.replace("sciauto_", "")]
            title = f"工具调用经验：{tool_name}"
            bad_summary = json.dumps(fail_args, ensure_ascii=False, sort_keys=True)[:80]
            ok_summary = json.dumps(ok_args, ensure_ascii=False, sort_keys=True)[:80]
            rule = f"调用 `{tool_name}` 遇到 `{err_text[:80] or '参数/路径报错'}`（原参数 `{bad_summary}`）后，使用 `{ok_summary}` 完成验证。"
            slot = f"tool:{tool_name}"

        cid = "cand_" + hashlib.sha256(f"{slot}:{rule}".encode("utf-8")).hexdigest()[:10]
        state = self._load_state()
        seq = int(state.get("seq") or 0) + 1
        state["seq"] = seq
        candidates: list[dict] = list(state.get("candidates") or [])
        existing = next((c for c in candidates if c["id"] == cid), None)
        if existing is not None:
            refs = list(dict.fromkeys([*(existing.get("evidenceRefs") or []), str(job_id)]))
            existing["evidenceRefs"] = refs
            existing["confirmCount"] = len(refs)
            existing["updatedAt"] = round(time.time(), 3)
            self._save_state(state)
            if existing["confirmCount"] >= K_PROMOTE:
                return self.promote_candidate(cid, actor="auto_k_promote")
            return existing

        cand = {
            "id": cid,
            "title": title,
            "slot": slot,
            "triggerKeywords": kws or ["run"],
            "rule": rule,
            "evidenceRef": str(job_id),
            "evidenceRefs": [str(job_id)],
            "confirmCount": 1,
            "status": "candidate",
            "createdAt": round(time.time(), 3),
        }
        candidates.append(cand)
        state["candidates"] = candidates[-16:]
        self._save_state(state)
        return cand

    @staticmethod
    def _failure_signature(step: dict) -> str | None:
        res = step.get("result")
        if isinstance(res, str):
            try:
                res = json.loads(res)
            except ValueError:
                res = {"ok": not bool(step.get("is_error")), "error": res[:200]}
        if not isinstance(res, dict):
            return None
        if not (bool(step.get("is_error")) or res.get("ok") is False or res.get("exitCode") not in (None, 0)):
            return None
        err = str(res.get("stderr") or res.get("error") or "tool_error")
        err = re.sub(r"(?:[A-Za-z]:\\|/)[^\s'\"`]+", "<path>", err)
        err = re.sub(r"\d+", "#", err)
        return f"{step.get('tool') or 'tool'}|{' '.join(err.split())[:80]}"

    def _observe_session_failures(self, session_id: str, steps: list[dict]) -> list[dict]:
        """TokenEconomizer k=3: remember which failure signatures each session hit. Every time 3 new distinct
        sessions have been seen, signatures that recur in >=2 of those 3 sessions become review candidates
        ("check this precondition first"). A later session that uses the same tool without hitting the signature
        counts as a contradiction; a candidate whose contradictions reach its confirmations is withdrawn."""
        state = self._load_state()
        econ = state.setdefault("economizer", {"sessions": [], "signatures": {}, "pendingWindow": []})
        sigs = {s for s in (self._failure_signature(st) for st in steps) if s}
        ok_tools = {str(st.get("tool")) for st in steps if self._failure_signature(st) is None}
        for sig in sigs:
            seen = econ["signatures"].setdefault(sig, [])
            if session_id not in seen:
                seen.append(session_id)
                econ["signatures"][sig] = seen[-12:]
        promoted: list[dict] = []
        candidates = list(state.get("candidates") or [])
        for cand in candidates:
            sig = cand.get("failureSignature")
            if sig and sig.split("|", 1)[0] in ok_tools and sig not in sigs and session_id not in cand.setdefault("contradictSessions", []):
                cand["contradictSessions"].append(session_id)
        candidates = [c for c in candidates if not c.get("failureSignature") or len(c.get("contradictSessions") or ()) < len(c.get("sessions") or ())]
        if session_id not in econ["sessions"]:
            econ["sessions"] = [*econ["sessions"], session_id][-30:]
            econ["pendingWindow"] = [*econ.get("pendingWindow", []), session_id]
        if len(econ["pendingWindow"]) >= K_PROMOTE:
            window = set(econ["pendingWindow"][-K_PROMOTE:])
            econ["pendingWindow"] = []
            for sig, sessions in econ["signatures"].items():
                hit = sorted(window & set(sessions))
                if len(hit) < 2:
                    continue
                cid = "cand_econ_" + hashlib.sha256(sig.encode("utf-8")).hexdigest()[:10]
                if any(c["id"] == cid for c in candidates):
                    continue
                tool, err = sig.split("|", 1)
                cand = {
                    "id": cid,
                    "title": f"反复出现的失败：{tool}",
                    "slot": f"econ:{tool}",
                    "triggerKeywords": [tool.replace("sciauto_", "")],
                    "rule": f"调用 `{tool}` 在最近 {K_PROMOTE} 个会话中有 {len(hit)} 个遇到 `{err}`：调用前先核对这一前提。",
                    "evidenceRef": hit[0],
                    "evidenceRefs": hit,
                    "sessions": hit,
                    "contradictSessions": [],
                    "failureSignature": sig,
                    "confirmCount": len(hit),
                    "status": "candidate",
                    "origin": "recurring_failure",
                    "createdAt": round(time.time(), 3),
                }
                candidates.append(cand)
                promoted.append(cand)
        state["candidates"] = candidates[-16:]
        self._save_state(state)
        return promoted

    def promote_candidate(self, candidate_id: str, *, actor: str = "user", edited_rule: str | None = None) -> dict:
        from sciauto import fs_atomic

        with fs_atomic.cross_process_lock(self.store_path):
            state = self._load_state()
            candidates = list(state.get("candidates") or [])
            target = next((c for c in candidates if c["id"] == candidate_id), None)
            if target is None:
                raise KeyError(f"未找到待审经验条目: {candidate_id}")
            state["candidates"] = [c for c in candidates if c["id"] != candidate_id]
            self._save_state(state)
            origin = "user_edited" if (edited_rule and str(edited_rule).strip() != target["rule"]) else ("user_promoted" if actor == "user" else "verified")
            final_rule = str(edited_rule).strip() if (edited_rule and str(edited_rule).strip()) else target["rule"]
            admitted = self.admit_skill(
                skill_id=target["id"],
                title=target["title"],
                slot=target["slot"],
                trigger_keywords=target.get("triggerKeywords") or [],
                rule=final_rule,
                verification_passed=True,
                evidence_ref=target.get("evidenceRef") or "verified_turn",
                origin=origin,
            )
            return {"ok": True, "skill": admitted, **admitted}

    def dismiss_candidate(self, candidate_id: str) -> bool:
        state = self._load_state()
        before = len(state.get("candidates") or [])
        state["candidates"] = [c for c in (state.get("candidates") or []) if c["id"] != candidate_id]
        if len(state["candidates"]) != before:
            self._save_state(state)
            return True
        return False

    def record_contradiction(self, skill_id: str, *, reason: str = "") -> bool:
        state = self._load_state()
        seq = int(state.get("seq") or 0) + 1
        state["seq"] = seq
        active = list(state.get("active") or [])
        evicted = list(state.get("evicted") or [])
        changed = False
        kept = []
        for item in active:
            if item["id"] != skill_id:
                kept.append(item)
                continue
            changed = True
            if self._is_user_protected(item):
                item["flaggedWarning"] = str(reason or "观测到潜在反例，请人工复核")[:200]
                kept.append(item)
                continue
            c_seqs = list(item.get("contradictSeqs") or [])
            c_seqs.append(seq)
            item["contradictSeqs"] = c_seqs
            if item.get("highStakes") or self._decay_score(item, seq) < 0.0:
                evicted.append({**item, "evictedReason": f"contradicted:{reason[:80]}", "evictedSeq": seq})
            else:
                kept.append(item)
        if changed:
            state["active"] = kept
            state["evicted"] = evicted[-24:]
            self._save_state(state)
        return changed

    def record_hit(self, skill_id: str) -> bool:
        state = self._load_state()
        matched = False
        for item in state["active"]:
            if item["id"] == skill_id:
                item["hits"] = int(item.get("hits") or 0) + 1
                item["updatedAt"] = round(time.time(), 3)
                matched = True
        if matched:
            self._save_state(state)
        return matched

    def render_prompt_block(self, prompt: str = "", *, injection=None) -> str:
        active = self.list_active()
        if not active:
            return ""
        low = str(prompt or "").casefold()
        matched = [
            it
            for it in active
            if not it.get("triggerKeywords") or not low or any(kw in low for kw in it["triggerKeywords"])
        ]
        if not matched:
            return ""
        for it in matched:
            self.record_hit(it["id"])
        if injection is not None:
            injection.extend(dict(id=it["id"],ruleSha=_rule_sha(it["rule"]),evidence=it["evidenceRef"]) for it in matched[:self.max_skills])
        bullets = [f"- [{it['title']}] {it['rule']}（验证记录：`{it['evidenceRef']}`）" for it in matched[: self.max_skills]]
        return "【本课题已验证经验规则】\n" + "\n".join(bullets)


def compute_turn_envelope(resolved_turn_counts: list[int] | tuple[int, ...], *, default_envelope: int = 18) -> int:
    """Quantile-calibrated per-project LoopGuard envelope: `1.25 * P90(resolved_turns)`."""
    clean = sorted(int(x) for x in (resolved_turn_counts or ()) if int(x) > 0)
    if len(clean) < 5:
        return int(default_envelope)
    idx = min(len(clean) - 1, max(0, math.ceil(0.90 * len(clean)) - 1))
    p90 = clean[idx]
    return max(8, math.ceil(1.25 * p90))


def evaluate_circuit_breaker(
    *,
    consecutive_failures: int,
    confidence_scores: list[float] | tuple[float, ...] = (),
) -> dict:
    """3-Fix Circuit Breaker + Dual-Model `<0.60` Confidence Stop-Loss Escalation."""
    fails = int(consecutive_failures or 0)
    scores = [float(s) for s in (confidence_scores or ())]
    low_conf = len(scores) >= 2 and all(s < 0.60 for s in scores)
    tripped = fails >= 3 or low_conf
    return {
        "tripped": tripped,
        "consecutiveFailures": fails,
        "lowDualConfidence": low_conf,
        "recommendedAction": (
            "pause_for_human_stop_loss"
            if tripped
            else ("gentle_pivot" if fails == 2 else "continue")
        ),
        "userMessage": (
            "连续多次修复未收敛（或双视角诊断信心均低于 60%），已暂停盲目重试，请人工选择切换备选路线（Fallback）、补充约束或止损。"
            if tripped
            else ""
        ),
    }


def detect_gentle_loop_redirect(call_fingerprints: list[str], *, last_was_error: bool = False) -> str | None:
    """Trigger a gentle loop redirect at `r=1` consecutive identical failed/non-progressing call fingerprints."""
    if len(call_fingerprints) < 2:
        return None
    last_fp = call_fingerprints[-1]
    prev_fp = call_fingerprints[-2]
    if last_fp == prev_fp and (last_was_error or call_fingerprints.count(last_fp) >= 2):
        tool_name = last_fp.split(":", 1)[0]
        return (
            f"【系统纠偏提示 (r=1)】检测到工具 `{tool_name}` 连续以相同参数重复调用且未取得新进展。"
            "请勿原样重试同一调用；请先核查前置路径/依赖假设、改用只读诊断检查根因，或切换备选求解路径。"
        )
    return None


def export_trajectory_benchmark_case(workspace_path, *, case_id, prompt, initial_files, oracle_files, verifier_code):
    from . import benchmark_runtime
    return benchmark_runtime.export(workspace_path,case_id,prompt,initial_files,oracle_files,verifier_code,require_failure=False)
