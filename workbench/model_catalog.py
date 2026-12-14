"""Stage-Aware Scientific Model Routing with Silent-Downgrade Guard (`workbench/model_catalog.py`).

Pure MIT L1 Workbench module. Zero hardcoded fake preset catalogs: all models come dynamically
from the user's verified CC Switch proxy/stack (or optional local fallback endpoint).
"""
from __future__ import annotations

import json
from pathlib import Path
import re

from sciauto.route_policy import paid as _is_paid_relay

DEFAULT_STAGE_POLICIES: dict[str, dict] = {
    "literature_screen": {
        "prefer": (
            "gemini-3.8-flash",
            "gpt-6-luna",
            "gpt-6-astra",
            "claude-fable-5-2",
            "claude-sonnet-5-5",
            "deepseek-chat",
        ),
        "allow_downgrade": True,
    },
    "coding_edit": {
        "prefer": (
            "claude-opus-5-5",
            "gpt-6.2-sol",
            "gpt-6.1-sol",
            "claude-fable-5-2",
            "claude-sonnet-5-5",
            "deepseek-reasoner",
        ),
        "allow_downgrade": True,
    },
    "architecture_plan": {
        "prefer": (
            "claude-opus-5-5",
            "gpt-6.2-sol",
            "gpt-6.2-astra",
            "gemini-4-neon",
            "deepseek-reasoner",
        ),
        "allow_downgrade": False,
    },
    "statistical_inference": {
        "prefer": (
            "claude-opus-5-5",
            "gpt-6.2-sol",
            "gpt-6.1-sol",
            "gemini-4-carbon",
            "deepseek-reasoner",
        ),
        "allow_downgrade": False,
    },
    "final_review": {
        "prefer": (
            "gemini-4-carbon",
            "claude-opus-5-5",
            "gpt-6.2-sol",
            "claude-fable-5-2",
        ),
        "allow_downgrade": False,
    },
}


class DowngradeForbiddenError(PermissionError):
    """Raised when a critical scientific phase lacks all preferred models or backend silently downgrades."""


_VALID_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9._:\[\]-]*(?:/[a-z0-9][a-z0-9._:\[\]-]*)*", re.I)
_LOW_TIER_SUFFIX_RE = re.compile(r"(?:^|[-_])(?:low|lite|mini|nano)(?:$|[-_\[])", re.I)
_WINDOW_BRACKET_RE = re.compile(r"\[[^\]]+\]$")


def normalize_model_identity(model_id_or_slug: str) -> str:
    """Normalize a canonical model ID (including CC Switch `ccs-*--slug[1m]`) for comparison."""
    s = str(model_id_or_slug or "").strip().casefold()
    if "--" in s:
        s = s.split("--", 1)[1]
    s = _WINDOW_BRACKET_RE.sub("", s).strip()
    if s in ("claude-opus-5-5", "claude-opus-5-5-high"):
        return "claude-opus-5-5"
    if s in ("claude-sonnet-5-5", "claude-sonnet-5-5-high"):
        return "claude-sonnet-5-5"
    return s


def models_equivalent(requested: str, actual: str) -> bool:
    r = normalize_model_identity(requested)
    a = normalize_model_identity(actual)
    return bool(r and a and r == a)


def decode_routing_policy(raw: bytes) -> dict:
    if len(raw) > 65536:
        raise ValueError("路由配置过大")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or set(data) != {"phases"} or not isinstance(data["phases"], dict):
        raise ValueError("路由配置格式不受支持")
    for stage, rule in data["phases"].items():
        if (
            not isinstance(stage, str)
            or not stage
            or not isinstance(rule, dict)
            or set(rule) - {"prefer", "allow_downgrade"}
            or not isinstance(rule.get("prefer", []), list)
            or not all(isinstance(model, str) and model.strip() for model in rule.get("prefer", []))
            or type(rule.get("allow_downgrade", False)) is not bool
        ):
            raise ValueError("路由配置包含无法迁移的阶段设置")
    return data


def load_project_routing_policy(workspace_path: Path | None) -> dict[str, dict]:
    merged = {k: dict(v) for k, v in DEFAULT_STAGE_POLICIES.items()}
    if workspace_path is None:
        return merged
    cfg_json = Path(workspace_path) / ".sciauto" / "routing.json"
    if cfg_json.is_file():
        try:
            with cfg_json.open("rb") as stream:
                data = decode_routing_policy(stream.read(65537))
            for stage, spec in (data.get("phases") or {}).items():
                if isinstance(spec, dict):
                    base_spec = DEFAULT_STAGE_POLICIES.get(stage)
                    base_default = base_spec.get("allow_downgrade", False) if base_spec else False
                    cfg_allow = bool(spec.get("allow_downgrade", base_default))
                    raw_prefer = tuple(
                        str(p).strip()
                        for p in (spec.get("prefer") or merged.get(stage, {}).get("prefer") or ())
                        if str(p).strip() and not _is_paid_relay(str(p))
                    )
                    if base_spec and not base_spec["allow_downgrade"]:
                        cfg_allow = False
                        vetted_prefer = tuple(
                            tok
                            for tok in raw_prefer
                            if not _LOW_TIER_SUFFIX_RE.search(tok)
                            and len(tok) <= 512 and _VALID_SLUG_RE.fullmatch(tok)
                        )
                        raw_prefer = vetted_prefer or tuple(base_spec["prefer"])
                    merged[stage] = {
                        "prefer": raw_prefer,
                        "allow_downgrade": cfg_allow,
                    }
        except (OSError, ValueError, TypeError) as exc:
            raise ValueError(f"路由配置无法读取: {exc}") from exc
    return merged


def _matches_preferred_token(model_id: str, tok: str, *, allow_downgrade: bool) -> bool:
    if "--" in tok:
        # An explicit published route must not match the same slug on another channel.
        return model_id == tok
    slug_part = normalize_model_identity(model_id)
    mid_low = str(model_id or "").strip().casefold()
    tok_low = normalize_model_identity(tok)
    if not tok_low:
        return False
    if not allow_downgrade and _LOW_TIER_SUFFIX_RE.search(slug_part) and not _LOW_TIER_SUFFIX_RE.search(tok_low):
        return False
    return slug_part == tok_low or slug_part.startswith(tok_low + "-") or mid_low == tok_low


def route_model_for_stage(
    *,
    stage: str,
    available_ids: list[str] | tuple[str, ...],
    workspace_path: Path | None = None,
    allow_emergency_downgrade: bool = False,
    discovery_verified: bool = True,
    policies: dict | None = None,
) -> dict:
    clean_ids = [mid for mid in available_ids if mid and not _is_paid_relay(mid)]
    if not clean_ids:
        raise ValueError("当前目录中没有可用的已准入模型")

    if policies is None:
        policies = load_project_routing_policy(workspace_path)
    if stage not in policies:
        raise ValueError(f"未知的科研路由阶段 `{stage}`（请显式指定已登记阶段）")
    spec = policies[stage]
    prefer_tokens = tuple(spec.get("prefer") or ())
    allow_downgrade = bool(spec.get("allow_downgrade", False))

    if not allow_downgrade and not discovery_verified and not allow_emergency_downgrade:
        raise DowngradeForbiddenError(
            f"关键科研阶段 `{stage}` 当前缺少经核验的模型目录，已阻断未验证路由。"
        )

    for tok in prefer_tokens:
        for mid in clean_ids:
            if _matches_preferred_token(mid, tok, allow_downgrade=allow_downgrade):
                return {
                    "stage": stage,
                    "selectedModel": mid,
                    "matchedPreference": tok,
                    "downgraded": False,
                    "bannerWarning": "",
                }

    if not allow_downgrade and not allow_emergency_downgrade:
        raise DowngradeForbiddenError(
            f"关键科研阶段 `{stage}` 未找到任何首选高阶推理模型 {prefer_tokens}，已按策略阻断静默降级。"
        )

    fallback = clean_ids[0]
    warning = (
        f"阶段 `{stage}` 首选高阶模型暂不可用，已显式应急切换至 `{fallback}`（请重点复核本轮统计或审稿结论）。"
        if not allow_downgrade
        else ""
    )
    return {
        "stage": stage,
        "selectedModel": fallback,
        "matchedPreference": None,
        "downgraded": True,
        "bannerWarning": warning,
    }
