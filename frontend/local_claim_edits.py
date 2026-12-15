"""Rebuild a selection from immutable, manually bound numeric positions."""
from collections import defaultdict
import re

from local_proposal_text import chapters
from local_recompute_compare import _number


def ordered(indices, size):
    return (isinstance(indices,list) and len(indices)<=size
            and all(type(i) is int and 0<=i<size for i in indices)
            and indices==sorted(set(indices)))


# Preserve historical matches for tracing. Editing needs a narrower boundary.
_CODE = re.compile(r"\\(?:verb|lstinline|newcommand|renewcommand|def|edef|providecommand|DeclareRobustCommand)\b"
                   r"|#(?!table\s*\(|figure\s*\()|[\x60]|\\begin\{(?:verbatim|lstlisting|minted)\}")
_CONTINUED = re.compile(r"\s*(?:[:：×÷+*/^−–=<>±%％-]|\\(?:times|div|cdot|pm)\b)")


def manual_reason(line, end):
    if _CODE.search(line) or _CONTINUED.match(line,end):
        return "疑似代码、比值或表达式，请在稿件编辑器中手动核对。"
    return ""


def _line(line, positions, bindings, selected):
    cursor = shift = 0
    chunks = []
    for column, index in sorted(positions):
        hit = bindings[index]
        old, after = hit["literal"], hit["after"]
        start = column-1
        if start<cursor or not line.startswith(old,start) or _number(after) is None:
            raise ValueError("数字与原审阅位置不符")
        hit["column"] = column+shift
        if index in selected:
            if manual_reason(line,start+len(old)):
                raise ValueError("代码或复合表达式不可直接替换")
            chunks.extend((line[cursor:start],after))
            cursor = start+len(old)
            shift += len(after)-len(old)
            hit.update(original=old,literal=after,corrected=True)
    return "".join([*chunks,line[cursor:]])


def rebuild(kind, original, selected):
    """Positions always refer to the first reviewed draft, never to a transformed string."""
    source, package, bound = original
    if not ordered(selected,len(bound)):
        raise ValueError("修订选择无效")
    bindings = [dict(hit) for hit in bound]
    paths = defaultdict(lambda:defaultdict(list))
    for i,hit in enumerate(bindings):
        paths[hit["file"]][hit["line"]].append((hit["column"],i))
    files = dict(package["files"])
    texts = chapters(kind,source,package)
    for name, positions in paths.items():
        lines = texts[name].splitlines(keepends=True)
        for n,items in positions.items():
            if not 1<=n<=len(lines):
                raise ValueError("修订行号已变化")
            lines[n-1] = _line(lines[n-1],items,bindings,selected)
        if name==package["entry"]:
            source = "".join(lines)
        else:
            files[name] = "".join(lines)
    return source, dict(package,files=files), bindings


def options(kind, source, package, rows):
    texts = chapters(kind,source,package)
    lines = {}
    items = []
    for index,row in enumerate(rows):
        name, line = row["file"], row["line"]
        if name not in lines:
            lines[name] = texts[name].splitlines()
        value = lines[name][line-1]
        start = row["column"]-1
        context = value[max(0,start-90):start+len(row["literal"])+90]
        reason = manual_reason(value,start+len(row["literal"]))
        items.append(dict(row,index=index,corrected=row.get("corrected",False),context=context,manualReason=reason))
    return items
