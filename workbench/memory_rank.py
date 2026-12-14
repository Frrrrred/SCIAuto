"""Rank passages from one project. The CPU encoder runs inside the local research image."""
import re

# A related passage about an explicitly opposite change is a poor paraphrase.
# Abstain when the statement is negated, conditional on multiple trends, or ambiguous.
_COMPARATIVE = r"(?:变得?|更(?:加)?|趋于|愈发|越发|越来越|日益|逐渐)"
_INCREASE = re.compile(r"上升|升高|增[长加高大强多厚宽]|加[快剧重速]|升温|恶化|伸长|扩[张大]|提升|攀升|上涨|"
                       + _COMPARATIVE + r"(?:高|大|快|多|长|强|厚|热|迅速|严重)|accelerat|increas|expand|faster|longer", re.I)
_DECREASE = re.compile(r"下降|降[温低]|减[少慢轻弱速小薄]|缓解|抑制|缩[短小]|收缩|衰退|下跌|"
                       + _COMPARATIVE + r"(?:低|小|慢|少|短|弱|薄|冷|缓慢)|decreas|decelerat|shrink|slower|shorter", re.I)
_RETAIN = re.compile(r"保留|留用|纳入|保管|收录|保有|\b(?:retain|keep|include)\b", re.I)
_DISCARD = re.compile(r"弃[用置]|丢弃|废弃|报废|舍弃|剔除|排除|\b(?:discard|exclude|omit)\b", re.I)
_QUALIFIED = re.compile(r"没有|并未|未能|未见|不再|不会|并不|是否|不一定|未必|\b(?:not|never|whether)\b", re.I)
_CONDITION = re.compile(r"^.{1,100}?(?:时|后|前|下)[，,]\s*")
MIN_SIMILARITY = 0.60
NEAR_BEST = 0.06


def conclusion(text):
    clause = re.split(r"反而|然而|实际(?:上|观察到)|实测(?:结果)?|但(?:是)?", _CONDITION.sub("", text))[-1]
    if _QUALIFIED.search(clause):
        return ""
    return re.split(r"使得|导致|致使|造成|使(?!用)|应当|必须|可以|须", clause)[-1]


def stance(text):
    result = conclusion(text)
    return tuple(int(bool(pos.search(result))) - int(bool(neg.search(result)))
                 for pos, neg in ((_INCREASE, _DECREASE), (_RETAIN, _DISCARD)))


def compatible(query_stance, passage):
    return all(a*b >= 0 for a, b in zip(query_stance, stance(passage)))


def passages(document):
    # Cover the end of long notes; overlap protects phrases across slice boundaries.
    for line in document.splitlines():
        for start in range(0, len(line), 256):
            yield line[start:start + 320]
            if start + 320 >= len(line):
                break


def candidates(document, direction):
    body = [part for part in passages(document["body"]) if compatible(direction, part)]
    if body:
        yield from (part for part in passages(document["heading"]) if compatible(direction, part))
        yield from body


def relevant(scores, anchor=0.0):
    best = max(anchor, max((s for s in scores if s is not None), default=0))
    floor = max(MIN_SIMILARITY, best - NEAR_BEST)
    return [i for i in sorted(range(len(scores)), key=lambda i: scores[i] or 0, reverse=True)
            if scores[i] is not None and scores[i] >= floor]


def _lexical_tokens(text: str) -> set[str]:
    low = str(text or "").casefold()
    words = set(re.findall(r"[a-z0-9_.-]{2,}", low))
    for blk in re.findall(r"[\u4e00-\u9fff]+", low):
        if len(blk) == 1:
            words.add(blk)
        else:
            words.update(blk[i : i + 2] for i in range(len(blk) - 1))
    return words


def soft_rerank_passages(document, query_text, base_scores=None, *, opposite_penalty=0.18, aligned_boost=0.08):
    """Soft causal reranking: retains all passages from mixed-trend scientific notes while boosting aligned causal polarity."""
    q_stance = stance(str(query_text or ""))
    all_parts = list(passages(document.get("body", "")))
    if not all_parts:
        all_parts = list(passages(document.get("heading", "")))
    q_words = _lexical_tokens(str(query_text or ""))
    rows = []
    for idx, part in enumerate(all_parts):
        p_stance = stance(part)
        has_conflict = any(a * b < 0 for a, b in zip(q_stance, p_stance))
        has_align = any(a * b > 0 for a, b in zip(q_stance, p_stance))
        mult = (1.0 - opposite_penalty) if has_conflict else ((1.0 + aligned_boost) if has_align else 1.0)
        if base_scores is not None and idx < len(base_scores) and base_scores[idx] is not None:
            raw_s = float(base_scores[idx])
        else:
            p_words = _lexical_tokens(part)
            raw_s = (len(q_words & p_words) / max(len(q_words), 1)) if q_words else 0.5
        rows.append({
            "index": idx,
            "text": part,
            "stance": p_stance,
            "causalMultiplier": round(mult, 4),
            "score": round(raw_s * mult, 4),
        })
    rows.sort(key=lambda r: r["score"], reverse=True)
    return rows

