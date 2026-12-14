"""Two-phase conversation-leakage cleaner for manuscripts and repository prose.

Standalone-readability test: a sentence must make sense to a reader who never saw the conversation.

Phase 1 protects spans that must never change: code/math/quoted spans (shared protected-span regex),
license headers, numbered TODOs, citations and DOIs.
Phase 2 finds sentences that open with session or review choreography ("As we discussed in the previous
session, ...", "根据上次讨论，..."). If the remainder still states a fact or constraint, the opening clause is
dropped and the remainder is kept as a standalone statement. If the remainder is only process narration
("Let me now update the script."), the sentence is removed.
"""
from __future__ import annotations

import difflib
import re

_EN_CUE = re.compile(
    r"^(?:"
    r"As (?:we|I) (?:discussed|agreed|decided|noted|mentioned)(?: (?:earlier|above|before|previously|in (?:the|our) (?:last|previous|earlier) (?:session|turn|round|message|conversation)))?"
    r"|Per (?:your|the reviewer'?s?|reviewer \d+'?s?) (?:request|comment|feedback|suggestion)"
    r"|Following (?:the|our) (?:previous|earlier|last) (?:discussion|session|round|conversation)"
    r"|In (?:this|the previous|the last|an earlier) (?:turn|session|round|iteration)"
    r"|As (?:requested|suggested) by (?:the )?(?:user|reviewer(?: \d+)?|you)"
    r"|Earlier in (?:this|our) (?:conversation|chat|session)"
    r"|Now I will|I will now|Let me(?: now)?|Next,? I will|We will now"
    r")\b\s*[,，:：]?\s*",
    re.I,
)
_ZH_CUE = re.compile(
    r"^(?:如(?:上次|之前|前面|刚才)(?:所述|讨论的|商定的|约定的)|根据(?:上次|之前|刚才|上一轮)的?(?:讨论|对话|会话|要求|反馈)"
    r"|按照(?:审稿人|您|你)的?(?:要求|意见|建议)|在(?:本轮|上一轮|这一轮|上次会话)中?|接下来我(?:将|会|来)|下面我(?:将|来|会)|刚才我们)"
    r"\s*[，,：:]?\s*"
)
_LINE_PROTECT = re.compile(r"SPDX-License-Identifier|Copyright|\bLicen[cs]e\b|TODO\s*\(#?\d+\)|TODO\s*#\d+|\\cite\w*\{|doi\.org|\bDOI\b", re.I)
# A sentence ends at .!? followed by whitespace/end, or at a CJK terminator (CJK text has no separating spaces).
_SENT_RE = re.compile(r".*?(?:[.!?](?=\s|$)|[。！？]|$)(\s*)")


def _split_sentences(line: str) -> list[tuple[str, str]]:
    out = []
    for m in _SENT_RE.finditer(line):
        if not m.group(0):
            continue
        sep = m.group(1)
        out.append((m.group(0)[: len(m.group(0)) - len(sep)], sep))
    return out


def _protected_spans(text: str):
    from .academic_deliverables import _PROTECTED_PROSE_SPAN_RE

    return [(m.start(), m.end()) for m in _PROTECTED_PROSE_SPAN_RE.finditer(text)]


def _clean_sentence(sent: str) -> tuple[str, str]:
    """Return (action, new_text): action in keep / rewrite / remove."""
    stripped = sent.strip()
    m = _EN_CUE.match(stripped) or _ZH_CUE.match(stripped)
    if not m:
        return "keep", sent
    rest = stripped[m.end():].strip()
    if not rest.strip(" .。!！") or re.fullmatch(r"(?:update|edit|revise) (?:the |this )?(?:script|draft|text)[.!]?|(?:修改|更新)(?:脚本|草稿)[。！]?", rest, re.I):
        return "remove", ""
    if rest[0].isalpha() and rest[0].islower():
        rest = rest[0].upper() + rest[1:]
    lead = sent[: len(sent) - len(sent.lstrip())]
    return "rewrite", lead + rest


def _clean_segment(segment: str, rewritten: list, removed: list) -> str:
    out_lines = []
    for line in segment.split("\n"):
        if _LINE_PROTECT.search(line):
            out_lines.append(line)
            continue
        rebuilt: list[str] = []
        for sent, sep in _split_sentences(line):
            action, new = _clean_sentence(sent)
            if action == "rewrite":
                rewritten.append({"before": sent.strip(), "after": new.strip()})
                rebuilt.append(new + sep)
            elif action == "remove":
                removed.append(sent.strip())
            else:
                rebuilt.append(sent + sep)
        new_line = "".join(rebuilt)
        if line.strip() and not new_line.strip():
            continue
        out_lines.append(new_line.rstrip() if new_line != line else line)
    return "\n".join(out_lines)


def clean_session_leakage(text: str) -> dict:
    src = str(text or "")
    rewritten: list[dict] = []
    removed: list[str] = []
    pieces = []
    cursor = 0
    for start, end in _protected_spans(src):
        pieces.append(_clean_segment(src[cursor:start], rewritten, removed))
        pieces.append(src[start:end])
        cursor = end
    pieces.append(_clean_segment(src[cursor:], rewritten, removed))
    cleaned = "".join(pieces)
    diff = list(difflib.unified_diff(src.splitlines(), cleaned.splitlines(), "before", "after", lineterm="", n=1))
    return {
        "cleanedText": cleaned,
        "rewrittenSentences": rewritten,
        "removedSentences": removed,
        "diffPreview": "\n".join(diff[:120]),
    }
