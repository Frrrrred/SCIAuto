"""Bounded numeric evidence for human review. Never rewrite claims or infer p values."""
from collections import defaultdict
import re

from local_proposal_text import chapters
from local_recompute_compare import _number

MAX_CHARS = 4 << 20
MAX_HITS = 40
LABELS = {
    "slope": ("slope", "斜率"), "intercept": ("intercept", "截距"),
    "n": ("n", "sample size", "样本量"), "mean": ("mean", "均值", "平均值"),
    "sd": ("sd", "standard deviation", "标准差"), "sse": ("sse", "残差平方和"),
    "r2": ("r2", "r²", "r^2", "决定系数"),
}
NAMES = {word:metric for metric,words in LABELS.items() for word in words}
# A label must be followed by a literal, never a prefix of another number.
MENTION = re.compile(
    r"(?<![a-z0-9_])(" + "|".join(map(re.escape,NAMES)) + r")(?![a-z0-9_])"
    r"[\s$*}]{0,16}(?:=|:|：|为|是|was|is|&|\]\s{0,8},\s{0,8}\[)[\s{$]{0,16}"
    r"([+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:e[+-]?[0-9]+)?)"
    r"(?![a-z0-9_]|[.,][0-9])", re.I | re.ASCII)
# Do not attribute a coefficient, ratio, bound or percentage to a standalone estimate.
EXPRESSION = re.compile(
    r"(?:\s|\\[,;!]|\\(?:quad|thinspace)\b)*"
    r"(?:\\?[%％]|[×·÷/^≤≥<>]|\\(?:times|cdot|div|leq?|geq?)\b|[-–−+*]\s*[0-9.])")
TYP_SKIP = re.compile(r'"(?:\\.|[^"\\])*"|\x60[^\x60]*\x60|/\*.*?\*/|//.*')
TEX_SKIP = re.compile(r"(?<!\\)%.*|\\(?:label|ref|cite|includegraphics)\{[^}]*\}")


def _metrics(charts):
    index = defaultdict(list)
    for chart in {f["id"]:f for f in charts}.values():
        for stat in chart["stats"]:
            key = stat["name"].split(" · ")[-1]
            before, after = _number(stat["before"]), _number(stat["after"])
            if key in LABELS and before is not None and after is not None and before != after:
                index[key,before].append(dict(figureId=chart["id"], path=chart["path"], metric=stat["name"],
                                              before=str(stat["before"]), after=str(stat["after"])))
    return index


def _lines(text, kind):
    skip = None
    mask = TYP_SKIP if kind == "typ" else TEX_SKIP
    for number, line in enumerate(text.splitlines(), 1):
        if skip:
            if skip in line:
                skip = None
            continue
        clean = mask.sub(lambda match:" "*len(match[0]),line)
        if kind == "typ" and line.lstrip().startswith("\x60\x60\x60"):
            skip = "\x60\x60\x60"
        elif kind == "typ" and "/*" in clean:
            skip = "*/"
        elif kind == "tex" and r"\begin{verbatim}" in clean:
            skip = r"\end{verbatim}"
        else:
            yield number, clean


def _hits(text, kind, path, index):
    for line, content in _lines(text,kind):
        for match in MENTION.finditer(content):
            label, literal = match.groups()
            candidates = index.get((NAMES[label.lower()],_number(literal)), ())
            if not candidates or EXPRESSION.match(content, match.end()):
                continue
            where = "body"
            if "caption" in content or "图注" in content:
                where = "caption"
            elif "&" in content or "#table" in content or "]," in match[0]:
                where = "table"
            yield candidates, dict(file=path,line=line,column=match.start(2)+1,literal=literal,
                                   where=where,ambiguous=len(candidates)>1)


def bind(report, updates, indexes):
    """Resolve user selections against this exact server-side snapshot, never a client value."""
    hits = report["hits"]
    if not isinstance(indexes,list) or len(indexes)>len(hits):
        raise ValueError("来源选择无效")
    charts = {update["originalId"]:update for update in updates}
    unique = {}
    for index in indexes:
        if type(index) is not int or not 0<=index<len(hits):
            raise ValueError("未知的数值位置")
        hit = hits[index]
        position = hit["file"],hit["line"],hit["column"]
        update = charts.get(hit["figureId"])
        if position in unique or not update or hit["path"]!=update["dataPath"]:
            raise ValueError("同一位置只能关联一个已核对的数据来源")
        unique[position] = dict(hit,adoptedId=update["figureId"],version=update["version"],
                                dataSha256=update["dataSha256"])
    return list(unique.values())


def review(kind, source, package, charts):
    index = _metrics(charts)
    count, hits, scanned, partial = 0, [], [], False
    budget = MAX_CHARS
    for path, text in chapters(kind,source,package).items():
        if len(text) > budget or text.count("\n") > 150000:
            partial = True
            continue
        budget -= len(text)
        scanned.append(path)
        for candidates, row in _hits(text,kind,path,index):
            count += len(candidates)
            hits.extend({**row,**item} for item in candidates[:MAX_HITS-len(hits)])
    return dict(count=count,hits=hits,partial=partial,truncated=count>len(hits),files=scanned)
