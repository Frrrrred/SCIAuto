"""Static R script statement splitter & file-mutation extractor."""
from __future__ import annotations

import re

_R_PURE_SAFE_CALLS = frozenset({
    "c", "list", "data.frame", "tibble", "matrix", "array", "as.numeric", "as.integer", "as.double", "as.logical",
    "as.factor", "as.character", "nrow", "ncol", "length", "dim", "names", "colnames", "rownames", "sum", "mean",
    "sd", "var", "median", "min", "max", "abs", "sqrt", "exp", "log", "log10", "round", "seq", "rep", "head", "tail",
    "summary", "print", "message", "lm", "glm", "t.test", "wilcox.test", "cor", "cor.test", "aov", "anova",
    "set.seed", "rnorm", "runif", "rbinom", "rpois", "sample", "library", "require", "suppresswarnings",
    "suppresspackagestartupmessages", "file.path", "paste", "paste0",
})
_R_SAFE_READ_CALLS = frozenset({
    "read.csv", "read.csv2", "read.table", "read.delim", "readrds", "readlines", "load", "fread",
    "read_csv", "read_csv2", "read_tsv", "read_delim", "read_rds", "read_lines", "read_file",
    "read_parquet", "read_feather", "read_excel", "source", "sys.source",
})
_R_SECOND_ARG_FILE_MUTATORS = frozenset({
    "write.csv", "write.csv2", "write.table", "saverds", "fwrite", "writelines", "write", "dput", "qsave",
    "write_csv", "write_csv2", "write_tsv", "write_delim", "write_rds", "write_lines", "write_file",
    "write_parquet", "write_feather", "write_xlsx",
})


def _find_r_call_end(s: str, start_p: int) -> int:
    dep, q_c, idx = 0, "", start_p
    while idx < len(s):
        ch = s[idx]
        if q_c:
            if ch == "\\" and idx + 1 < len(s):
                idx += 2
                continue
            if ch == q_c:
                q_c = ""
        elif ch in ("'", '"', "`"):
            q_c = ch
        elif ch == "(":
            dep += 1
        elif ch == ")":
            dep -= 1
            if dep == 0:
                return idx
        idx += 1
    return -1


def _split_top_level_r_stmts(r_src: str) -> list[str]:
    stmts: list[str] = []
    cur: list[str] = []
    dstack: list[str] = []
    in_q = ""
    i, n = 0, len(r_src)
    while i < n:
        ch = r_src[i]
        if in_q:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                cur.append(r_src[i + 1])
                i += 2
                continue
            if ch == in_q:
                in_q = ""
            i += 1
            continue
        if ch == "#":
            while i < n and r_src[i] != "\n":
                i += 1
            continue
        if ch in ("'", '"', "`"):
            in_q = ch
            cur.append(ch)
        elif ch == "{":
            s_pre = "".join(cur).strip()
            if s_pre:
                stmts.append(s_pre)
            cur = []
            dstack.append("{")
        elif ch == "}":
            s_in = "".join(cur).strip()
            if s_in:
                stmts.append(s_in)
            cur = []
            if dstack and dstack[-1] == "{":
                dstack.pop()
        elif ch in "([":
            dstack.append(ch)
            cur.append(ch)
        elif ch in ")]":
            if dstack and dstack[-1] in "([":
                dstack.pop()
            cur.append(ch)
        elif (not dstack or dstack[-1] == "{") and ch in ";\r\n":
            s = "".join(cur).strip()
            if s:
                stmts.append(s)
            cur = []
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        stmts.append(tail)
    return stmts


def _has_nonbasic_r_string_escape(r_src: str) -> bool:
    in_q = ""
    i, n = 0, len(r_src)
    while i < n:
        ch = r_src[i]
        if in_q:
            if ch == "\\":
                if in_q == "`" or i + 1 >= n or r_src[i + 1] not in ("n", "r", "t", "\\", '"', "'", " "):
                    return True
                i += 2
                continue
            if ch == in_q:
                in_q = ""
            i += 1
            continue
        if ch == "#":
            while i < n and r_src[i] != "\n":
                i += 1
            continue
        if ch in ("r", "R") and (i == 0 or not (r_src[i - 1].isalnum() or r_src[i - 1] in "._")) and i + 1 < n and r_src[i + 1] in ("'", '"'):
            return True
        if ch in ("'", '"', "`"):
            in_q = ch
        i += 1
    return bool(in_q)


def _split_r_call_args(arg_blob: str) -> list[str]:
    parts: list[str] = []
    cur: list[str] = []
    depth = 0
    in_q = ""
    i, n = 0, len(arg_blob)
    while i < n:
        ch = arg_blob[i]
        if in_q:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                cur.append(arg_blob[i + 1])
                i += 2
                continue
            if ch == in_q:
                in_q = ""
            i += 1
            continue
        if ch in ("'", '"', "`"):
            in_q = ch
            cur.append(ch)
        elif ch in "([{":
            depth += 1
            cur.append(ch)
        elif ch in ")]}":
            depth = max(0, depth - 1)
            cur.append(ch)
        elif depth == 0 and ch == ",":
            s = "".join(cur).strip()
            if s:
                parts.append(s)
            cur = []
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_r_control_prefix(stmt: str) -> str:
    s = stmt.strip()
    while s:
        if m_kw := re.match(r"^(?:else|repeat)\b\s*|^try\s*\(\s*", s):
            s = s[m_kw.end() :].strip()
            continue
        if m_ctl := re.match(r"^(?:if|while|for)\s*\(", s):
            closed_at = _find_r_call_end(s, m_ctl.end() - 1)
            if closed_at > 0 and closed_at + 1 < len(s):
                s = s[closed_at + 1 :].strip()
                continue
        break
    return s


def _extract_r_mutated_paths(r_src: str) -> tuple[list[str], list[str], list[str]]:
    r_vars: dict[str, set[str]] = {}
    r_fn_aliases: set[str] = set()
    out: list[str] = []
    sourced: list[str] = []
    reads: list[str] = []
    if _has_nonbasic_r_string_escape(r_src):
        return [_UNRESOLVED_MUT_SENTINEL], [], [_UNRESOLVED_MUT_SENTINEL]

    norm_stmts: list[str] = []
    for raw_stmt in _split_top_level_r_stmts(r_src):
        if "`" in raw_stmt:
            cleaned_bt = re.sub(r"`([A-Za-z.][A-Za-z0-9._]*)`", r"\1", raw_stmt)
            if "`" in cleaned_bt:
                out.append(_UNRESOLVED_MUT_SENTINEL)
                reads.append(_UNRESOLVED_MUT_SENTINEL)
                continue
            raw_stmt = cleaned_bt
        raw_stmt = _strip_r_control_prefix(raw_stmt)
        while raw_stmt.endswith(")") and raw_stmt.count(")") > raw_stmt.count("("):
            raw_stmt = raw_stmt[:-1].strip()
        m_ra = re.match(r"^(.*?)\s*->>?\s*([A-Za-z.][A-Za-z0-9._]*)\s*$", raw_stmt)
        if m_ra:
            raw_stmt = f"{m_ra.group(2)} <- {m_ra.group(1).strip()}"
        norm_stmts.append(raw_stmt)

    def _eval_r_str_expr(expr: str) -> set[str]:
        e = expr.strip()
        while e.startswith("(") and e.endswith(")") and e[1:-1].count("(") == e[1:-1].count(")"):
            e = e[1:-1].strip()
        m_lit = re.match(r"^['\"]([^'\"]{0,4096})['\"]$", e)
        if m_lit:
            return {m_lit.group(1)}
        if re.fullmatch(r"[A-Za-z.][A-Za-z0-9._]*", e):
            vals_v = r_vars.get(e)
            if vals_v and _UNRESOLVED_MUT_SENTINEL not in vals_v:
                return set(vals_v)
            return {_UNRESOLVED_MUT_SENTINEL}
        m_join = re.match(r"^(file\.path|paste0|paste)\s*\((.*)\)$", e, re.S)
        if m_join:
            fn_r, body_r = m_join.group(1), m_join.group(2)
            raw_items = _split_r_call_args(body_r)
            sep_r = "/" if fn_r == "file.path" else ("" if fn_r == "paste0" else " ")
            arg_sets_r: list[set[str]] = []
            for it in raw_items:
                m_kw = re.match(r"^([A-Za-z.][A-Za-z0-9._]*)\s*=\s*(.+)$", it.strip(), re.S)
                if m_kw:
                    kw_nm, kw_rhs = m_kw.group(1), m_kw.group(2).strip()
                    if (fn_r == "paste" and kw_nm == "sep") or (fn_r == "file.path" and kw_nm == "fsep"):
                        sep_vals = _eval_r_str_expr(kw_rhs)
                        if len(sep_vals) != 1 or _UNRESOLVED_MUT_SENTINEL in sep_vals:
                            return {_UNRESOLVED_MUT_SENTINEL}
                        sep_r = next(iter(sep_vals))
                        continue
                    return {_UNRESOLVED_MUT_SENTINEL}
                sub_e = _eval_r_str_expr(it)
                if not sub_e or _UNRESOLVED_MUT_SENTINEL in sub_e:
                    return {_UNRESOLVED_MUT_SENTINEL}
                arg_sets_r.append(sub_e)
            if not arg_sets_r:
                return {_UNRESOLVED_MUT_SENTINEL}
            acc_r = {""}
            for idx_i, s_i in enumerate(arg_sets_r):
                if len(acc_r) * len(s_i) > 16:
                    return {_UNRESOLVED_MUT_SENTINEL}
                acc_r = {(a + (sep_r if idx_i > 0 else "") + b) for a in acc_r for b in s_i}
            return acc_r
        return {_UNRESOLVED_MUT_SENTINEL}

    for _ in range(3):
        for stmt in norm_stmts:
            for m_fna in re.finditer(
                r"\b([A-Za-z.][A-Za-z0-9._]*)\s*(?:<<?-|=)\s*\(*\s*(?:[A-Za-z0-9._]+:::?)?\s*([A-Za-z.][A-Za-z0-9._]*)\s*\)*",
                stmt,
            ):
                if _R_MUTATE_CALL_RE.match(m_fna.group(2) + "(") or m_fna.group(2) in r_fn_aliases:
                    r_fn_aliases.add(m_fna.group(1))
            for m_rfa in re.finditer(
                r"\(*\s*(?:[A-Za-z0-9._]+:::?)?\s*([A-Za-z.][A-Za-z0-9._]*)\s*\)*\s*->>?\s*([A-Za-z.][A-Za-z0-9._]*)",
                stmt,
            ):
                if _R_MUTATE_CALL_RE.match(m_rfa.group(1) + "(") or m_rfa.group(1) in r_fn_aliases:
                    r_fn_aliases.add(m_rfa.group(2))
            m_any_lhs = re.match(r"^([A-Za-z.][A-Za-z0-9._]*)\s*(?:<<?-|=)\s*(.+)$", stmt, re.S)
            if m_any_lhs:
                lhs_v, rhs_v = m_any_lhs.group(1), m_any_lhs.group(2).strip()
                if lhs_v not in r_fn_aliases:
                    ev_rhs = _eval_r_str_expr(rhs_v)
                    r_vars[lhs_v] = r_vars.get(lhs_v, set()) | ev_rhs

    _r_opt_kws = frozenset({
        "recursive", "force", "showwarnings", "overwrite", "copy.mode", "copy.date", "row.names", "col.names",
        "quote", "append", "sep", "dec", "qmethod", "na", "fileencoding", "compress", "ascii", "version",
        "usebytes", "width", "height", "dpi", "units", "limitsize", "ncolumns",
    })
    for stmt in norm_stmts:
        if re.search(r"\)\s*\(|\bassign\s*\(|<<-|->>", stmt):
            out.append(_UNRESOLVED_MUT_SENTINEL)
            reads.append(_UNRESOLVED_MUT_SENTINEL)
        stmt_lits = re.findall(r"""['"]([^'"]{1,4096})['"]""", stmt)
        reads.extend(stmt_lits)
        for m_call in re.finditer(r"(?:([A-Za-z0-9._]+):::?)?([A-Za-z.][A-Za-z0-9._]*)\s*\(", stmt):
            c_low = m_call.group(2).lower()
            if c_low in ("paste", "paste0", "file.path"):
                end_p = _find_r_call_end(stmt, m_call.end() - 1)
                if end_p > 0:
                    reads.extend(_eval_r_str_expr(stmt[m_call.start(2) : end_p + 1]))
            elif c_low in ("source", "sys.source"):
                if stmt_lits:
                    sourced.extend(stmt_lits)
                else:
                    out.append(_UNRESOLVED_MUT_SENTINEL)
                    reads.append(_UNRESOLVED_MUT_SENTINEL)
            elif c_low not in _R_PURE_SAFE_CALLS and c_low not in _R_SAFE_READ_CALLS and not _R_MUTATE_CALL_RE.match(m_call.group(2) + "(") and m_call.group(2) not in r_fn_aliases:
                reads.append(_UNRESOLVED_MUT_SENTINEL)
                if c_low in ("eval", "parse", "do.call", "system", "system2", "get", "match.fun"):
                    out.append(_UNRESOLVED_MUT_SENTINEL)

        for m_rd in re.finditer(r"\b(read\.csv2?|read\.table|read\.delim|readRDS|readLines|load|fread|read_(?:csv2?|tsv|delim|rds|lines|file|parquet|feather|excel))\s*\(", stmt, re.I):
            s_p = m_rd.end() - 1
            e_p = _find_r_call_end(stmt, s_p)
            if e_p > 0:
                rd_args = _split_r_call_args(stmt[s_p + 1 : e_p])
                if not rd_args:
                    reads.append(_UNRESOLVED_MUT_SENTINEL)
                else:
                    named_rd = [m_k.group(2) for ra in rd_args if (m_k := re.match(r"^([A-Za-z.][A-Za-z0-9._]*)\s*=\s*(.+)$", ra.strip(), re.S)) and m_k.group(1).lower() not in _r_opt_kws]
                    pos_rd = [ra for ra in rd_args if not re.match(r"^[A-Za-z.][A-Za-z0-9._]*\s*=", ra.strip())]
                    for rex in (named_rd if named_rd else pos_rd[:1]):
                        reads.extend(_eval_r_str_expr(rex))
                    if not named_rd and not pos_rd:
                        reads.append(_UNRESOLVED_MUT_SENTINEL)

        has_alias_call = any(re.search(rf"\b{re.escape(al)}\s*\(", stmt) for al in r_fn_aliases)
        has_cat_file = bool(re.search(r"\bcat\s*\([^)]*\bfile\s*=", stmt, re.S))
        if not (has_alias_call or bool(_R_MUTATE_CALL_RE.search(stmt)) or has_cat_file):
            continue

        matched_mut = False
        mut_pat = "|".join([
            r"(?:[A-Za-z0-9._]+:::?)?(?:write\.csv2?|write\.table|saveRDS|save|fwrite|writeLines|write|sink|dput|qsave"
            r"|write_(?:csv2?|tsv|delim|rds|lines|file|parquet|feather|xlsx)"
            r"|file\.(?:remove|rename|copy|create|append|symlink|link)"
            r"|file_(?:delete|move|copy|create)|dir[._](?:create|delete)|link_create|unlink|ggsave|dbConnect|cat)",
            *[re.escape(al) for al in sorted(r_fn_aliases)],
        ])
        for m_mc in re.finditer(rf"\b({mut_pat})\s*\(", stmt, re.I):
            fn_raw = m_mc.group(1).rsplit(":", 1)[-1]
            fn_low = fn_raw.lower()
            if fn_low == "cat" and not has_cat_file:
                continue
            s_p = m_mc.end() - 1
            e_p = _find_r_call_end(stmt, s_p)
            if e_p < 0:
                out.append(_UNRESOLVED_MUT_SENTINEL)
                matched_mut = True
                continue
            m_args = _split_r_call_args(stmt[s_p + 1 : e_p])
            if not m_args:
                out.append(_UNRESOLVED_MUT_SENTINEL)
                matched_mut = True
                continue
            matched_mut = True
            if fn_raw in r_fn_aliases:
                for ma in m_args:
                    rhs_ma = re.sub(r"^[A-Za-z.][A-Za-z0-9._]*\s*=\s*", "", ma.strip())
                    out.extend(_eval_r_str_expr(rhs_ma))
                continue
            parsed_ma: list[tuple[str, str]] = []
            for ma in m_args:
                m_ka = re.match(r"^([A-Za-z.][A-Za-z0-9._]*)\s*=\s*(.+)$", ma.strip(), re.S)
                parsed_ma.append((m_ka.group(1).lower(), m_ka.group(2).strip()) if m_ka else ("", ma.strip()))
            pos_args = [rhs_a for k_a, rhs_a in parsed_ma if not k_a]
            target_exprs: list[str] = []
            if fn_low in ("file.rename", "file_move", "file.symlink", "file.link", "link_create", "file.append"):
                target_exprs.extend(rhs_a for k_a, rhs_a in parsed_ma if k_a not in _r_opt_kws)
            elif fn_low in ("file.copy", "file_copy"):
                named_cp = [(k_a, rhs_a) for k_a, rhs_a in parsed_ma if k_a and k_a not in _r_opt_kws]
                if named_cp:
                    for k_a, rhs_a in named_cp:
                        if k_a.startswith("f"):
                            reads.extend(_eval_r_str_expr(rhs_a))
                        else:
                            target_exprs.append(rhs_a)
                    for p_cp in pos_args:
                        reads.extend(_eval_r_str_expr(p_cp))
                        target_exprs.append(p_cp)
                elif len(pos_args) >= 2:
                    reads.extend(_eval_r_str_expr(pos_args[0]))
                    target_exprs.extend(pos_args[1:])
            elif fn_low in ("cat", "save"):
                target_exprs.extend(
                    rhs_a for k_a, rhs_a in parsed_ma if k_a and k_a not in _r_opt_kws and k_a not in ("list", "envir", "precheck", "fill", "labels")
                )
            elif fn_low in _R_SECOND_ARG_FILE_MUTATORS:
                named_2 = [rhs_a for k_a, rhs_a in parsed_ma if k_a and k_a not in _r_opt_kws and k_a not in ("x", "object", "data")]
                if named_2:
                    target_exprs.extend(named_2)
                elif len(pos_args) >= 2:
                    target_exprs.append(pos_args[1])
            elif fn_low == "ggsave":
                named_gg = [rhs_a for k_a, rhs_a in parsed_ma if k_a and k_a not in _r_opt_kws and k_a not in ("plot", "device", "scale", "bg")]
                target_exprs.extend(named_gg if named_gg else pos_args[:1])
            else:
                target_exprs.extend(rhs_a for k_a, rhs_a in parsed_ma if k_a not in _r_opt_kws)
            if not target_exprs:
                out.append(_UNRESOLVED_MUT_SENTINEL)
                continue
            for te in target_exprs:
                out.extend(_eval_r_str_expr(te))
        if not matched_mut:
            out.append(_UNRESOLVED_MUT_SENTINEL)
    return out, sourced, reads


