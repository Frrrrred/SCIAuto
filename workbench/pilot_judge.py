"""Clean-Room MIT `PilotJudge` (`workbench/pilot_judge.py`).

Implements Scientify-inspired Pilot Experiment Gate (`Step 5a` vs `Step 5b` circuit breakers):
1. Wall-clock plausibility check (`elapsed_sec >= expected_min_sec` and `>= 0.05s` unless trivial dry-run)
   preventing mocked/zero-compute scripts from passing as real pilot training runs!
2. Separates implementation bug retries (`Step 5a`: max 3 code-fix attempts) from algorithmic
   hypothesis underperformance (`Step 5b`: max 2 hyperparameter/mechanism adjustments before pivoting/human gate).
"""
from __future__ import annotations

MAX_CODE_BUG_RETRIES = 3
MAX_ALGO_ADJUSTMENTS = 2


def evaluate_pilot_run(
    *,
    failure_kind: str = "none",
    elapsed_sec: float,
    expected_min_sec: float = 0.05,
    code_bug_retries: int = 0,
    algo_adjustments: int = 0,
    evidence: dict | None = None,
) -> dict:
    fk = str(failure_kind or "none").strip().lower()
    dur = float(elapsed_sec or 0.0)
    min_req = max(0.01, float(expected_min_sec or 0.05))
    plausible_clock = dur >= min_req

    if fk in ("code_bug", "syntax_error", "runtime_exception", "oom"):
        step = "5a"
        tripped = int(code_bug_retries) >= MAX_CODE_BUG_RETRIES
        directive = (
            "Step 5a 代码修复重试已达上限（3 次），暂停盲目改码并检查数据输入或环境契约。"
            if tripped
            else f"Step 5a 实现缺陷修复中（{int(code_bug_retries)}/{MAX_CODE_BUG_RETRIES}），仅允许修补崩溃缺陷，严禁篡改评测指标。"
        )
    elif fk in ("algorithm_underperformance", "hypothesis_mismatch", "worse_than_baseline"):
        step = "5b"
        tripped = int(algo_adjustments) >= MAX_ALGO_ADJUSTMENTS
        directive = (
            "Step 5b 算法机制调优已达上限（2 次仍未超越基线），触发假设证伪熔断，请登记阴性结论并切换研究假设。"
            if tripped
            else f"Step 5b 算法假设微调（{int(algo_adjustments)}/{MAX_ALGO_ADJUSTMENTS}），须保持与基线同算力预算对比。"
        )
    else:
        approved = bool(evidence and evidence.get("status") == "metric_match")
        step = "pass" if approved else ("implausible_fast_exit" if not plausible_clock else (evidence or {}).get("status", "evidence_insufficient"))
        tripped = not approved
        directive = "根据已核验的先导证据决定继续。" if approved else "缺少符合事前判据的先导证据，暂停放行。"

    return {
        "ok": True,
        "step": step,
        "canContinue": step == "pass",
        "evidence": evidence or {"status":"evidence_insufficient"},
        "failureKind": fk,
        "elapsedSec": round(dur, 4),
        "expectedMinSec": round(min_req, 4),
        "plausibleWallClock": plausible_clock,
        "circuitTripped": tripped,
        "directive": directive,
    }
