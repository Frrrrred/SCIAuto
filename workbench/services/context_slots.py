"""Prefix-Pinned KV Prompt-Cache `ContextSlotRegistry` (`workbench/services/context_slots.py`).

Enforces strict cache-aware prompt layout (`TokenEconomizer` / `dsh-context` / Anthropic prompt caching):
1. **Prefix-Pinned Slot (`system` + `tools`)**:
   - Deterministic `AGENTS.md` + hierarchical instructions + compact skill router index (`build_compact_skill_index`).
   - Constant core + router + `sciauto_dag_workflow` tool definitions across turns (never flickering on/off per user prompt!).
2. **Turn-Tail Ephemeral Slot (`messages[-1]`)**:
   - Dynamic `RepoMicroSkillStore` prompt block, live phase/plan summary, and expanded attachment text are appended
     to the tail of the latest user turn so the static `system` + `tools` prefix stays 100% byte-identical across turns!
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

RESPONSE_STYLE_DIRECTIVES: dict[str, str] = {
    "concise": "【表达风格槽位：精炼直达 — 省去寒暄与套话铺垫，直接给出核心结论、关键公式、量化数值与可执行步骤】",
    "rigorous": "【表达风格槽位：严谨推导 — 明确陈述前提假设、完整数学/统计推导步骤、量纲核对与适用误差边界】",
    "reviewer": "【表达风格槽位：审稿人视角 — 按国际顶刊同行评审尺度审视实验设计、潜在混淆变量、统计检验力缺口与替代解释】",
    "feynman": "【表达风格槽位：费曼启发 — 先建立清晰的物理或机制直觉类比，再严谨衔接数学形式化表达与实证检验】",
}

_RESPONSE_STYLE_ALIASES: dict[str, str] = {
    "": "",
    "default": "",
    "normal": "",
    "concise": "concise",
    "rigorous": "rigorous",
    "formal_sci": "rigorous",
    "reviewer": "reviewer",
    "feynman": "feynman",
    "explanatory": "feynman",
}


def normalize_response_style(raw_style: Any) -> str:
    if raw_style is None:
        return ""
    if not isinstance(raw_style, str):
        raise ValueError("responseStyle must be a string")
    key = raw_style.strip().lower()
    if key not in _RESPONSE_STYLE_ALIASES:
        raise ValueError(f"Unsupported responseStyle: {raw_style}")
    return _RESPONSE_STYLE_ALIASES[key]


def resolve_response_style_directive(raw_style: Any) -> str:
    try:
        norm = normalize_response_style(raw_style)
    except ValueError:
        return ""
    return RESPONSE_STYLE_DIRECTIVES.get(norm, "")


def build_stable_system_prefix(
    base_system: str,
    *,
    project_path: str | Path | None = None,
    include_skill_index: bool = True,
) -> str:
    """Assemble the deterministic prefix-pinned `system` prompt with the compact skill router index."""
    raw_base = str(base_system or "")
    if not include_skill_index:
        return raw_base
    parts: list[str] = []
    clean_base = raw_base.strip()
    if clean_base:
        parts.append(clean_base)
    from workbench import skill_router

    idx_block = skill_router.build_compact_skill_index(project_path)
    if idx_block and "sciauto_activate_skill" not in clean_base:
        parts.append(idx_block.strip())
    return "\n\n".join(parts)


def append_ephemeral_turn_tail(
    messages: list[dict[str, Any]],
    *,
    micro_skills_block: str = "",
    live_plan_prompt: str = "",
    expanded_context: str = "",
    response_style: str = "",
) -> list[dict[str, Any]]:
    """Return a shallow-copied message list with turn-local dynamic blocks appended to the final user turn."""
    out = [dict(m) for m in (messages or ())]
    if not out:
        return out
    tail_blocks: list[str] = []
    style_directive = resolve_response_style_directive(response_style)
    if style_directive:
        tail_blocks.append(style_directive)
    if live_plan_prompt and str(live_plan_prompt).strip():
        tail_blocks.append(str(live_plan_prompt).strip())
    if micro_skills_block and str(micro_skills_block).strip():
        tail_blocks.append(str(micro_skills_block).strip())
    if expanded_context and str(expanded_context).strip():
        tail_blocks.append("【附加超大附件全文】\n" + str(expanded_context).strip())
    if not tail_blocks:
        return out

    suffix = "\n\n" + "\n\n".join(tail_blocks)
    last = dict(out[-1])
    if last.get("role") == "user":
        cur_c = last.get("content")
        if isinstance(cur_c, str):
            if suffix.strip() not in cur_c:
                last["content"] = cur_c + suffix
        elif isinstance(cur_c, list):
            last["content"] = [*cur_c, {"type": "text", "text": suffix.strip()}]
        out[-1] = last
    return out
