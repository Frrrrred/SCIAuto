"""Line changes, 16 MiB hunk-level partial apply, semantic SVG/CSV diff, and byte-preserving text."""
from __future__ import annotations

from codecs import BOM_UTF8
from collections import Counter
import csv
from difflib import SequenceMatcher
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
import io
import math
import re
import xml.etree.ElementTree as ET

LEGACY_MAX_BYTES = 65536
MAX_EDIT_BYTES = 16 * 1024 * 1024


class TextSizeLimit(ValueError):
    def __init__(self,limit):
        size=f"{limit} 字节"
        for unit,name in ((1024**2,"MiB"),(1024,"KiB")):
            if limit and limit%unit==0:
                size=f"{limit//unit} {name}"
                break
        super().__init__(f"文本超出 {size} 大小限制")


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def lines(text: str) -> list[str]:
    return re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z", text)


def ending(line: str) -> str:
    return line[len(line.rstrip("\r\n")) :]


def eol_styles(before: list[str], after: list[str]) -> list[str]:
    endings = [ending(s) for s in before]
    common = Counter(e for e in endings if e).most_common(1)
    default = common[0][0] if common else "\n"
    styles = [default] * len(after)
    if len(set(endings) - {""}) > 1:
        match = SequenceMatcher(None, [s.rstrip("\r\n") for s in before], [s.rstrip("\n") for s in after], autojunk=max(len(before),len(after))>4096)
        for operation, left, left_end, right, right_end in match.get_opcodes():
            if operation in ("equal", "replace"):
                count = min(left_end - left, right_end - right)
                styles[right:right + count] = endings[left:left + count]
    return [style or default for style in styles]


def _restore_endings(original: str, text: str) -> str:
    # A browser textarea normalizes all three newline conventions to LF.
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\r" not in original:
        return normalized
    if "\n" not in original:
        return normalized.replace("\n", "\r")
    if original.count("\r") == original.count("\n") == original.count("\r\n"):
        return normalized.replace("\n", "\r\n")
    if original.replace("\r\n", "\n").replace("\r", "\n") == normalized:
        return original
    after = lines(normalized)
    return restored_lines(after, eol_styles(lines(original), after))


def encoded(old: bytes, text: str, *, max_bytes: int = LEGACY_MAX_BYTES) -> bytes:
    if not isinstance(text, str) or "\0" in text:
        raise ValueError("请选择 UTF-8 文本")
    if len(text) > max_bytes:
        raise TextSizeLimit(max_bytes)
    value = _restore_endings(old.decode("utf-8-sig"), text)
    data = (BOM_UTF8 if old.startswith(BOM_UTF8) else b"") + value.encode("utf8")
    if len(data) > max_bytes:
        raise TextSizeLimit(max_bytes)
    return data


def encoded_large(old: bytes, text: str) -> bytes:
    """Encode up to 16 MiB while preserving UTF-8 BOM and mixed CRLF/LF line endings."""
    return encoded(old, text, max_bytes=MAX_EDIT_BYTES)


def restored_lines(after: list[str], styles: list[str]) -> str:
    return "".join(s[:-1] + style if s.endswith("\n") else s for s, style in zip(after, styles))


def changes(before: bytes, after: bytes) -> dict:
    if max(len(before),len(after))>LEGACY_MAX_BYTES:
        page=review_page(before,after)
        return dict(added=page.get("added",0),removed=page.get("removed",0),lines=page["hunks"][0]["lines"] if page["hunks"] else [],
                    paged=True,count=page["count"])
    a, b = lines(before.decode("utf8")), lines(after.decode("utf8"))
    rows = []
    added = removed = 0
    for op, i, j, k, l in SequenceMatcher(None, a, b, autojunk=max(len(a),len(b))>4096).get_opcodes():
        if op == "equal":
            rows.extend(line_rows("ctx", a, i, j))
            continue
        rows.extend(line_rows("del", a, i, j))
        rows.extend(line_rows("add", b, k, l))
        added += l - k
        removed += j - i
    return {"added": added, "removed": removed, "lines": rows}


def line_rows(kind: str, source: list[str], start: int, stop: int):
    return ({"type": kind, "text": s.rstrip("\r\n"), "ending": ending(s)} for s in source[start:stop])


def _strip_bom(raw: bytes) -> tuple[bytes, str]:
    if raw.startswith(BOM_UTF8):
        return BOM_UTF8, raw[len(BOM_UTF8) :].decode("utf-8", errors="replace")
    return b"", raw.decode("utf-8", errors="replace")


def _hunk_identity(index: int, group: list[tuple[str, int, int, int, int]], a: list[str], b: list[str]) -> str:
    sig_parts = [f"hunk:{index}"]
    for tag, i1, i2, j1, j2 in group:
        if tag != "equal":
            sig_parts.append(f"{tag}:{i1}:{i2}:{j1}:{j2}")
            sig_parts.extend(a[i1:i2])
            sig_parts.extend(b[j1:j2])
    return "hunk-" + sha256("\x1f".join(sig_parts).encode("utf-8")).hexdigest()[:12]


_WORD_TOK_RE = re.compile(r"[A-Za-z0-9_.-]+|[\u3400-\u9fff]|\s+|.")


def _coalesce_tokens(raw_tokens: list[dict]) -> list[dict]:
    merged: list[dict] = []
    for item in raw_tokens:
        if not item["text"]:
            continue
        if merged and merged[-1]["changed"] == item["changed"]:
            merged[-1]["text"] += item["text"]
        else:
            merged.append({"text": item["text"], "changed": bool(item["changed"])})
    return merged


def intraline_tokens(old_line: str, new_line: str) -> tuple[list[dict], list[dict]]:
    """Compute word/identifier-granular intraline diff segments for a modified line pair."""
    toks_a = _WORD_TOK_RE.findall(str(old_line or ""))
    toks_b = _WORD_TOK_RE.findall(str(new_line or ""))
    left_out: list[dict] = []
    right_out: list[dict] = []
    matcher = SequenceMatcher(None, toks_a, toks_b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            seg = "".join(toks_a[i1:i2])
            left_out.append({"text": seg, "changed": False})
            right_out.append({"text": seg, "changed": False})
        else:
            if i2 > i1:
                left_out.append({"text": "".join(toks_a[i1:i2]), "changed": True})
            if j2 > j1:
                right_out.append({"text": "".join(toks_b[j1:j2]), "changed": True})
    return _coalesce_tokens(left_out), _coalesce_tokens(right_out)


def _build_split_rows_from_lines(hunk_rows: list[dict]) -> list[dict]:
    split_rows: list[dict] = []
    i = 0
    n = len(hunk_rows)
    while i < n:
        row = hunk_rows[i]
        rtype = row.get("type")
        if rtype == "ctx":
            txt = str(row.get("text") or "")
            plain = [{"text": txt, "changed": False}] if txt else []
            split_rows.append(
                {
                    "kind": "ctx",
                    "leftLine": row.get("oldLine"),
                    "leftText": txt,
                    "leftTokens": plain,
                    "rightLine": row.get("newLine"),
                    "rightText": txt,
                    "rightTokens": [dict(t) for t in plain],
                }
            )
            i += 1
            continue
        dels: list[dict] = []
        adds: list[dict] = []
        while i < n and hunk_rows[i].get("type") == "del":
            dels.append(hunk_rows[i])
            i += 1
        while i < n and hunk_rows[i].get("type") == "add":
            adds.append(hunk_rows[i])
            i += 1
        paired = min(len(dels), len(adds))
        for p in range(paired):
            d_txt = str(dels[p].get("text") or "")
            a_txt = str(adds[p].get("text") or "")
            l_toks, r_toks = intraline_tokens(d_txt, a_txt)
            split_rows.append(
                {
                    "kind": "pair",
                    "leftLine": dels[p].get("oldLine"),
                    "leftText": d_txt,
                    "leftTokens": l_toks,
                    "rightLine": adds[p].get("newLine"),
                    "rightText": a_txt,
                    "rightTokens": r_toks,
                }
            )
        for p in range(paired, len(dels)):
            d_txt = str(dels[p].get("text") or "")
            split_rows.append(
                {
                    "kind": "del",
                    "leftLine": dels[p].get("oldLine"),
                    "leftText": d_txt,
                    "leftTokens": [{"text": d_txt, "changed": True}] if d_txt else [],
                    "rightLine": None,
                    "rightText": None,
                    "rightTokens": [],
                }
            )
        for p in range(paired, len(adds)):
            a_txt = str(adds[p].get("text") or "")
            split_rows.append(
                {
                    "kind": "add",
                    "leftLine": None,
                    "leftText": None,
                    "leftTokens": [],
                    "rightLine": adds[p].get("newLine"),
                    "rightText": a_txt,
                    "rightTokens": [{"text": a_txt, "changed": True}] if a_txt else [],
                }
            )
    return split_rows


def hunks(before: bytes, after: bytes, *, context_lines: int = 3) -> list[dict]:
    """Segment unified diff into deterministic, independently reviewable hunks up to 16 MiB."""
    _, text_a = _strip_bom(before)
    _, text_b = _strip_bom(after)
    a, b = lines(text_a), lines(text_b)
    if a == b:
        return []
    matcher = SequenceMatcher(None, a, b, autojunk=max(len(a),len(b))>4096)
    out: list[dict] = []
    for idx, group in enumerate(matcher.get_grouped_opcodes(max(0, int(context_lines)))):
        if not group:
            continue
        old_start = group[0][1] + 1
        old_count = group[-1][2] - group[0][1]
        new_start = group[0][3] + 1
        new_count = group[-1][4] - group[0][3]
        hid = _hunk_identity(idx, group, a, b)
        hunk_rows: list[dict] = []
        added = removed = 0
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for off in range(i2 - i1):
                    s = a[i1 + off]
                    hunk_rows.append(
                        {
                            "type": "ctx",
                            "oldLine": i1 + off + 1,
                            "newLine": j1 + off + 1,
                            "text": s.rstrip("\r\n"),
                            "ending": ending(s),
                        }
                    )
            else:
                for p in range(i1, i2):
                    s = a[p]
                    removed += 1
                    hunk_rows.append(
                        {
                            "type": "del",
                            "oldLine": p + 1,
                            "newLine": None,
                            "text": s.rstrip("\r\n"),
                            "ending": ending(s),
                        }
                    )
                for q in range(j1, j2):
                    s = b[q]
                    added += 1
                    hunk_rows.append(
                        {
                            "type": "add",
                            "oldLine": None,
                            "newLine": q + 1,
                            "text": s.rstrip("\r\n"),
                            "ending": ending(s),
                        }
                    )
        out.append(
            {
                "id": hid,
                "index": idx,
                "old_start": old_start,
                "old_count": old_count,
                "new_start": new_start,
                "new_count": new_count,
                "added": added,
                "removed": removed,
                "header": f"@@ -{old_start},{old_count} +{new_start},{new_count} @@",
                "lines": hunk_rows,
                "splitRows": _build_split_rows_from_lines(hunk_rows),
            }
        )
    return out


def split_hunks(before: bytes, after: bytes, *, context_lines: int = 3) -> list[dict]:
    """Return deterministic hunks enriched with side-by-side aligned `splitRows` and intraline word tokens."""
    return hunks(before, after, context_lines=context_lines)


def apply_hunks(
    before: bytes,
    after: bytes,
    accepted_hunk_ids: list[str] | set[str] | tuple[str, ...],
    *,
    context_lines: int = 3,
) -> bytes:
    """Apply only accepted hunk IDs onto `before`, preserving BOM and exact line endings."""
    accepted = set(accepted_hunk_ids or ())
    bom_a, text_a = _strip_bom(before)
    bom_b, text_b = _strip_bom(after)
    a, b = lines(text_a), lines(text_b)
    if a == b or not accepted:
        return before
    matcher = SequenceMatcher(None, a, b, autojunk=max(len(a),len(b))>4096)
    groups = list(matcher.get_grouped_opcodes(max(0, int(context_lines))))
    all_ids = {_hunk_identity(idx, grp, a, b) for idx, grp in enumerate(groups) if grp}
    if accepted-all_ids:
        raise ValueError("未知或过期的差异块标识")
    if all_ids and all_ids.issubset(accepted):
        return (bom_b or bom_a) + text_b.encode("utf-8") if (bom_a and not bom_b) else after

    merged: list[str] = []
    cursor = 0
    any_accepted = False
    for idx, group in enumerate(groups):
        if not group:
            continue
        hid = _hunk_identity(idx, group, a, b)
        g_i1, g_i2 = group[0][1], group[-1][2]
        g_j1, g_j2 = group[0][3], group[-1][4]
        if g_i1 > cursor:
            merged.extend(a[cursor:g_i1])
        if hid in accepted:
            any_accepted = True
            for tag, i1, i2, j1, j2 in group:
                if tag == "equal":
                    merged.extend(a[i1:i2])
                else:
                    merged.extend(b[j1:j2])
        else:
            merged.extend(a[g_i1:g_i2])
        cursor = g_i2
    if cursor < len(a):
        merged.extend(a[cursor:])
    out_bom = bom_b if (any_accepted and bom_b) else bom_a
    return out_bom + "".join(merged).encode("utf-8")


def _parse_svg_summary(raw: bytes) -> dict:
    txt = raw.decode("utf-8-sig", errors="replace")
    if "<!ENTITY" in txt.upper():
        raise ValueError("Unsafe XML entity declaration rejected")
    cleaned = re.sub(r"<!DOCTYPE[^>]*>", "", txt, flags=re.IGNORECASE)
    root = ET.fromstring(cleaned)
    view_box = root.attrib.get("viewBox") or ""
    counts: Counter[str] = Counter()
    labels: list[str] = []
    geometry = []
    for elem in root.iter():
        local_tag = elem.tag.split("}", 1)[-1]
        counts[local_tag] += 1
        geometry.append((elem.tag, len(elem), sorted(elem.attrib.items()), (elem.text or "").strip(), (elem.tail or "").strip()))
        if local_tag in ("text", "tspan"):
            content = "".join(elem.itertext()).strip()
            if content and (not labels or labels[-1] != content):
                labels.append(content)
    return {"viewBox": view_box, "counts": dict(counts), "labels": labels, "geometry": geometry}


def _parse_tabular_summary(raw: bytes, delimiter: str) -> dict:
    if b"\x00" in raw:
        raise csv.Error("CSV/TSV 含有 NUL 空字节（可能为 UTF-16 或二进制编码）")
    txt = raw.decode("utf-8-sig", errors="replace")
    reader = list(csv.reader(io.StringIO(txt), delimiter=delimiter))
    if not reader:
        return {"columns": [], "rows": 0, "numeric": {}}
    cols = [c.strip() for c in reader[0]]
    data_rows = reader[1:]
    numeric: dict[str, dict] = {}
    for col_idx, col_name in enumerate(cols):
        if not col_name:
            continue
        vals: list[Decimal] = []
        non_numeric = False
        for r in data_rows:
            if col_idx < len(r):
                cell = r[col_idx].strip()
                if cell:
                    try:
                        fv = Decimal(cell)
                    except InvalidOperation:
                        non_numeric = True
                        break
                    if fv.is_finite():
                        vals.append(fv)
        if not non_numeric and vals:
            # Bound unreasonable exponent expansion; decline the summary explicitly.
            if any(abs(v.as_tuple().exponent) + len(v.as_tuple().digits) > 16000 for v in vals):
                raise ValueError("数值指数或有效位超出可精确统计的范围")
            from fractions import Fraction
            mean = sum(map(Fraction, vals)) / len(vals)
            numeric[col_name] = {"count":len(vals), "mean":mean, "min":min(vals), "max":max(vals)}
    return {"columns": cols, "rows": len(data_rows), "numeric": numeric}


def semantic_diff(path: str, before: bytes, after: bytes) -> dict:
    """Compute domain-aware semantic diff for `.svg`/`.figure` and `.csv`/`.tsv` artifacts."""
    low = str(path or "").strip().lower()
    if low.endswith((".svg", ".figure")):
        try:
            s_before = _parse_svg_summary(before) if before.strip() else {"viewBox": "", "counts": {}, "labels": []}
            s_after = _parse_svg_summary(after) if after.strip() else {"viewBox": "", "counts": {}, "labels": []}
            set_b = set(s_before["labels"])
            set_a = set(s_after["labels"])
            added_labels = [x for x in s_after["labels"] if x not in set_b]
            removed_labels = [x for x in s_before["labels"] if x not in set_a]
            return {
                "kind": "svg",
                "viewBoxBefore": s_before["viewBox"],
                "viewBoxAfter": s_after["viewBox"],
                "elementCountsBefore": s_before["counts"],
                "elementCountsAfter": s_after["counts"],
                "addedLabels": added_labels,
                "removedLabels": removed_labels,
                "geometryChanged": s_before.get("geometry",[]) != s_after.get("geometry",[]),
                "changedTextCount": len(added_labels) + len(removed_labels),
            }
        except Exception as exc:
            return {"kind": "svg", "parseError": str(exc), "bytesBefore": len(before), "bytesAfter": len(after)}

    if low.endswith((".csv", ".tsv")):
        try:
            delim = "\t" if low.endswith(".tsv") else ","
            t_before = _parse_tabular_summary(before, delim) if before.strip() else {"columns": [], "rows": 0, "numeric": {}}
            t_after = _parse_tabular_summary(after, delim) if after.strip() else {"columns": [], "rows": 0, "numeric": {}}
            cols_b = t_before["columns"]
            cols_a = t_after["columns"]
            added_cols = [c for c in cols_a if c not in cols_b]
            removed_cols = [c for c in cols_b if c not in cols_a]
            deltas: dict[str, dict] = {}
            for col in cols_a:
                if col in t_before["numeric"] and col in t_after["numeric"]:
                    nb = t_before["numeric"][col]
                    na = t_after["numeric"][col]
                    diff_m = na["mean"] - nb["mean"]
                    def decimal_text(value):
                        with localcontext() as ctx:
                            ctx.prec = 64
                            return str(Decimal(value.numerator) / Decimal(value.denominator))
                    deltas[col] = {
                        "meanBefore": decimal_text(nb["mean"]), "meanAfter": decimal_text(na["mean"]),
                        "deltaMean": decimal_text(diff_m), "minAfter": str(na["min"]), "maxAfter": str(na["max"]),
                        "exactDelta": [str(diff_m.numerator),str(diff_m.denominator)]
                        if max(diff_m.numerator.bit_length(),diff_m.denominator.bit_length()) < 13000 else None,
                    }
            return {
                "kind": "tabular",
                "rowsBefore": t_before["rows"],
                "rowsAfter": t_after["rows"],
                "columnsBefore": cols_b,
                "columnsAfter": cols_a,
                "addedColumns": added_cols,
                "removedColumns": removed_cols,
                "numericDeltas": deltas,
            }
        except Exception as exc:
            return {"kind": "tabular", "parseError": str(exc), "bytesBefore": len(before), "bytesAfter": len(after)}

    return {
        "kind": "text",
        "bytesBefore": len(before),
        "bytesAfter": len(after),
    }

def review_page(before,after,page=0,row=0,column=0):
    """One version-bound hunk, one bounded run of lines or continuation of a long line."""
    from itertools import islice
    a,b = lines(_strip_bom(before)[1]),lines(_strip_bom(after)[1])
    matcher = SequenceMatcher(None,a,b,autojunk=max(len(a),len(b))>4096)
    groups = list(matcher.get_grouped_opcodes(3))
    if min(page,row,column)<0 or page>=max(1,len(groups)):
        raise ValueError("差异分页已过期")
    result = {"baseSha":digest(before),"proposedSha":digest(after),"page":page,"count":len(groups),
              "row":row,"column":column,"next":None,"hunks":[]}
    if not groups:
        return result
    group=groups[page]
    def entries():
        for tag,i,j,k,l in group:
            if tag=="equal":
                for p in range(j-i):yield "ctx",i+p+1,k+p+1,a[i+p]
            else:
                for p in range(i,j):yield "del",p+1,None,a[p]
                for p in range(k,l):yield "add",None,p+1,b[p]
    rows=[]
    for index,(kind,old,new,text) in enumerate(islice(entries(),row,None),row):
        if len(rows)>=32:
            result["next"]=[page,index,0]
            break
        offset=column if index==row else 0
        body=text.rstrip("\r\n")
        if offset>len(body):
            raise ValueError("无效行内偏移")
        rows.append(dict(type=kind,oldLine=old,newLine=new,text=body[offset:offset+1000],ending=ending(text),offset=offset))
        if len(body)>offset+1000:
            result["next"]=[page,index,offset+1000]
            break
    if not rows:
        raise ValueError("差异行号已改变")
    removed=sum(j-i for tag,i,j,k,l in group if tag!="equal")
    added=sum(l-k for tag,i,j,k,l in group if tag!="equal")
    start,begin=group[0][1]+1,group[0][3]+1
    if result["next"] is None and page+1<len(groups):
        result["next"]=[page+1,0,0]
    result.update(added=added,removed=removed,hunks=[dict(id=_hunk_identity(page,group,a,b),index=page,lines=rows,
        splitRows=_build_split_rows_from_lines(rows),
        old_start=start,new_start=begin,added=added,removed=removed,header=f"@@ -{start} +{begin} @@")])
    return result


def apply_review_ranges(before,after,excluded):
    if not isinstance(excluded, list):
        raise ValueError("差异块排除范围必须是列表")
    a,b = lines(_strip_bom(before)[1]),lines(_strip_bom(after)[1])
    groups=list(SequenceMatcher(None,a,b,autojunk=max(len(a),len(b))>4096).get_grouped_opcodes(3))
    omit=set()
    for pair in excluded:
        if not isinstance(pair,list) or len(pair)!=2 or any(type(i) is not int for i in pair) or not 0<=pair[0]<=pair[1]<len(groups):
            raise ValueError("无效的差异块选择")
        omit.update(range(pair[0],pair[1]+1))
    return [_hunk_identity(i,g,a,b) for i,g in enumerate(groups) if i not in omit]
