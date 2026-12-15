"""Live `TurnOrchestrator` (`workbench/services/turn_orchestrator.py`):
- Reversible outbound secret masking (`{{SCIAUTO_SECRET_<hash8>}}`) so raw API keys/tokens never leave the host wire.
- Mid-turn `429 / 503` admitted-pool model failover strictly within non-paid CCSwitch models (`sciauto/route_policy.py`).
- Per-project quantile-calibrated turn budget envelope (`1.25 * P90`).
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable

# High-confidence secret patterns (OpenAI/Anthropic/GitHub/HuggingFace/AWS/Slack/Bearer JWTs)
_SECRET_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_-])("
    r"sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{24,}"
    r"|github_pat_[A-Za-z0-9_]{28,}"
    r"|hf_[A-Za-z0-9]{24,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{20,}"
    r")(?![A-Za-z0-9_-])"
)
_PLACEHOLDER_RE = re.compile(r"\{\{SCIAUTO_SECRET_[0-9a-f]{8}\}\}")


def mask_outbound_secrets(obj: Any, vault: dict[str, str] | None = None) -> tuple[Any, dict[str, str]]:
    """Recursively replace raw secret tokens in outbound model payloads with `{{SCIAUTO_SECRET_<hash8>}}`."""
    mapping = vault if vault is not None else {}

    def _walk(val: Any) -> Any:
        if isinstance(val, str):
            def _sub(match: re.Match) -> str:
                raw_tok = match.group(1)
                h8 = hashlib.sha256(raw_tok.encode("utf-8")).hexdigest()[:8]
                ph = f"{{{{SCIAUTO_SECRET_{h8}}}}}"
                mapping[ph] = raw_tok
                return ph

            return _SECRET_TOKEN_RE.sub(_sub, val)
        if isinstance(val, list):
            return [_walk(x) for x in val]
        if isinstance(val, tuple):
            return [_walk(x) for x in val]
        if isinstance(val, dict):
            return {k: (_walk(v) if k != "model" else v) for k, v in val.items()}
        return val

    return _walk(obj), mapping


def unmask_secrets_in_obj(obj: Any, vault: dict[str, str] | None) -> Any:
    """Restore `{{SCIAUTO_SECRET_<hash8>}}` placeholders inside local tool inputs before local execution."""
    if not vault:
        return obj

    def _walk(val: Any) -> Any:
        if isinstance(val, str) and "{{SCIAUTO_SECRET_" in val:
            return _PLACEHOLDER_RE.sub(lambda m: vault.get(m.group(0), m.group(0)), val)
        if isinstance(val, list):
            return [_walk(x) for x in val]
        if isinstance(val, dict):
            return {k: _walk(v) for k, v in val.items()}
        return val

    return _walk(obj)


def _is_transient_capacity_error(exc: BaseException) -> bool:
    code = getattr(exc, "status", None) or getattr(exc, "code", None) or getattr(exc, "http_status", None)
    if code in (429, 502, 503, 504, 529):
        return True
    msg = str(exc or "").lower()
    return any(
        tok in msg
        for tok in (
            "429",
            "503",
            "529",
            "rate limit",
            "rate_limit",
            "overloaded",
            "service unavailable",
            "capacity",
            "too many requests",
        )
    )


def select_admitted_failover_models(primary_model_id: str, catalogue: Any) -> list[str]:
    """Return ordered fallback model IDs strictly from the admitted non-paid CCSwitch catalogue."""
    # Neither authenticated CLI route grants permission to forward data to another account.
    if primary_model_id.startswith(("ccs-via-official--", "hub-scidsh-")) or not getattr(catalogue, "items", None):
        return []
    from sciauto import route_policy

    candidates: list[str] = []
    for item in catalogue.items:
        mid = str(getattr(item, "id", "") or "")
        label = str(getattr(item, "display_name", mid) or mid)
        if not mid or mid == primary_model_id:
            continue
        if not mid.startswith(("agy-claude--", "agy-gemini--", "codex-oauth--")):
            continue
        if route_policy.paid(mid, label, allow_ccswitch_managed=False):
            continue
        candidates.append(mid)
    return candidates


def request_with_admitted_failover(
    body: dict[str, Any],
    request_fn: Callable[[dict[str, Any]], tuple[str, list[dict]]],
    *,
    catalogue: Any = None,
    allow_failover: bool = True,
) -> tuple[str, list[dict]]:
    """Execute one model round with automatic mid-turn `429/503` failover across admitted non-paid CCSwitch models."""
    primary_id = str(body.get("model") or "")
    try:
        return request_fn(body)
    except Exception as exc:
        if not allow_failover or not _is_transient_capacity_error(exc):
            raise
        fallbacks = select_admitted_failover_models(primary_id, catalogue)
        if not fallbacks:
            raise
        last_exc: Exception = exc
        for backup_id in fallbacks[:2]:
            try:
                return request_fn({**body, "model": backup_id})
            except Exception as next_exc:
                last_exc = next_exc
                if not _is_transient_capacity_error(next_exc):
                    raise
        raise last_exc


def calibrate_project_turn_envelope(workspace_path: str | Path | None, *, default_max: int = 20) -> int:
    """Compute `1.25 * P90(resolved_turn_counts)` from `project.sqlite3` `conversation_turns` when >=5 turns exist."""
    if workspace_path is None:
        return default_max
    db_file = Path(workspace_path).resolve() / ".sciauto" / "project.sqlite3"
    if not db_file.is_file():
        return default_max
    try:
        from workbench import experience_evolver

        with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True, timeout=2.0)) as db:
            row_tbl = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='conversation_turns'"
            ).fetchone()
            if not row_tbl:
                return default_max
            rows = db.execute(
                "SELECT result FROM conversation_turns WHERE finished IS NOT NULL ORDER BY rowid DESC LIMIT 40"
            ).fetchall()
        counts: list[int] = []
        for (raw_res,) in rows:
            if not raw_res or not isinstance(raw_res, str) or not raw_res.startswith("["):
                continue
            try:
                parsed = json.loads(raw_res)
                if isinstance(parsed, list) and len(parsed) > 0:
                    counts.append(len(parsed) + 1)
            except ValueError:
                continue
        if len(counts) < 5:
            return default_max
        return max(default_max, min(48, experience_evolver.compute_turn_envelope(counts, default_envelope=default_max)))
    except Exception:
        return default_max
