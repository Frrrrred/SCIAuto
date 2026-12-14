"""Neighbour matrix for idea novelty checks (Mechanism x Task x Assumption).

Given the proposed idea and candidate neighbour papers, this module records which of the idea's mechanisms,
task and assumptions each neighbour already covers. A neighbour is `verified` only when its method text
(e.g. the method section extracted from arXiv LaTeX via `paper_fetch_arxiv_tex`) was supplied; otherwise it
is marked `neighbour_unverified`, because titles and abstracts routinely omit the mechanism details.

A+B stitching risk: every mechanism of the idea is already present in some neighbour, yet the idea gives no
interaction mechanism or ablation that shows the combination does more than the parts.
"""
from __future__ import annotations

import re

_STOP = frozenset({"the", "and", "for", "with", "using", "based", "via", "from", "into", "method", "model", "approach", "towards", "learning"})
_INTERACTION_RE = re.compile(
    r"interact\w*|synerg\w*|coupl\w*|joint(?:ly)?|ablat\w*|cross[- ]term|why .* together|互作|协同|耦合|交互|消融|联合优化",
    re.I,
)


def _terms(text: str) -> set[str]:
    words = {w for w in re.findall(r"[a-z][a-z0-9\-]{2,}", str(text or "").lower()) if w not in _STOP}
    stems = {re.sub(r"(?:ing|ed|es|s)$", "", w) for w in words}
    cjk = set()
    for span in re.findall(r"[\u4e00-\u9fff]+", str(text or "")):
        cjk.update(span[i : i + 2] for i in range(max(1, len(span) - 1)))
    return stems | cjk


def _covers(phrase: str, haystack_terms: set[str], *, min_ratio: float = 0.6) -> bool:
    p = _terms(phrase)
    if not p:
        return False
    return len(p & haystack_terms) / len(p) >= min_ratio


def build_neighbour_matrix(idea: dict, neighbours: list[dict], *, root=None,ctx=None) -> dict:
    mechanisms = [str(m).strip() for m in (idea.get("mechanisms") or ()) if str(m).strip()]
    task = str(idea.get("task") or "").strip()
    assumptions = [str(a).strip() for a in (idea.get("assumptions") or ()) if str(a).strip()]
    if not mechanisms or not task:
        raise ValueError("idea 需要至少一个 mechanisms 与 task")
    rows = []
    covered_mech: set[str] = set()
    unverified = 0
    for n in neighbours or ():
        if not isinstance(n, dict) or not str(n.get("title") or "").strip():
            continue
        from .study_records import located_source
        paper_id = n.get("doi") or n.get("arxivId") or n.get("id")
        source = located_source(root,n.get("source"),paper_id,ctx) if root and paper_id else None
        method_text = source["quote"] if source else str(n.get("methodText") or "")
        hay = _terms(method_text if source else " ".join((str(n.get("title") or ""), str(n.get("abstract") or ""), method_text)))
        mech_hits = [m for m in mechanisms if _covers(m, hay)]
        covered_mech.update(mech_hits)
        status = "verified" if source else "neighbour_unverified"
        unverified += status == "neighbour_unverified"
        rows.append(
            {
                "title": str(n["title"]),
                "id": str(n.get("doi") or n.get("arxivId") or ""),
                "mechanisms": mech_hits,
                "task": _covers(task, hay, min_ratio=0.5),
                "assumptions": [a for a in assumptions if _covers(a, hay, min_ratio=0.5)],
                "verification": status,
                "source": source,
                "followupQuery": None if source else " ".join((n["title"],task,"method")),
            }
        )
    uncovered = [m for m in mechanisms if m not in covered_mech]
    interaction_text = " ".join(str(idea.get(k) or "") for k in ("interaction", "ablation", "rationale"))
    stitching = len(mechanisms) >= 2 and not uncovered and not _INTERACTION_RE.search(interaction_text)
    closest = sorted(rows, key=lambda r: (len(r["mechanisms"]), r["task"], len(r["assumptions"])), reverse=True)[:3]
    warnings = []
    if stitching:
        warnings.append("A+B 缝合风险：每个机制都已在近邻工作中出现，但没有说明交互机制或给出证明组合增益的消融。")
    if unverified:
        warnings.append(f"{unverified} 篇近邻仅凭标题/摘要比对（neighbour_unverified），请取方法节原文再判断。")
    if not uncovered and not stitching:
        warnings.append("所有机制均已被近邻覆盖，增量需由新的交互、任务或放宽的假设支撑。")
    return {
        "ok": True,
        "matrix": rows,
        "uncoveredMechanisms": uncovered,
        "closestNeighbours": closest,
        "stitchingRisk": stitching,
        "unverifiedCount": unverified,
        "warnings": warnings,
    }
