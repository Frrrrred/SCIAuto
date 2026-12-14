"""Plan-mode answer structure check (office-hours forcing questions).

A plan worth approving states its premises, compares at least two alternatives, and says when to stop.
`check_plan_structure` reports which of the three parts are missing so the turn can append a visible note
instead of silently delivering an incomplete plan.
"""
from __future__ import annotations

import re

_PREMISE_RE = re.compile(r"前提|假设|已知条件|约束|premise|assumption|we assume|constraint", re.I)
_ALT_LABEL_RE = re.compile(r"(?:方案|选项|路线|option|alternative|approach|plan)\s*([A-Z一二三四五1-9])\b", re.I)
_ALT_WORD_RE = re.compile(r"备选|替代方案|另一种方案|alternatively|alternative", re.I)
_STOP_RE = re.compile(r"止损|停止条件|终止条件|放弃条件|何时停止|若.{0,20}则(?:停止|放弃|改用)|kill (?:criterion|criteria|line|switch)|stop(?:ping)? (?:rule|condition|criterion|criteria)|abort if|give up if", re.I)


def check_plan_structure(text: str) -> dict:
    src = str(text or "")
    labels = {m.group(1).upper() for m in _ALT_LABEL_RE.finditer(src)}
    has_alternatives = len(labels) >= 2 or (bool(_ALT_WORD_RE.search(src)) and bool(re.search(r"推荐|recommend", src, re.I)))
    missing = []
    if not _PREMISE_RE.search(src):
        missing.append("前提/假设")
    if not has_alternatives:
        missing.append("至少两个备选方案的对比")
    if not _STOP_RE.search(src):
        missing.append("止损/停止条件")
    return {"complete": not missing, "missing": missing}


def note_for_missing(missing: list[str]) -> str:
    return "[计划结构检查] 这份计划缺少：" + "、".join(missing) + "。批准前请要求补齐，或说明为何不需要。"
