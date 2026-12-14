"""Heredoc folding, shell metaprogramming guards, clause splitting, and redirection extraction."""
from __future__ import annotations

import re
import shlex


def _fold_line_continuations(raw_cmd: str) -> str:
    """Fold unquoted/double-quoted `\\\r?\n` line continuations for fallback script keyword scanning."""
    if "\\" not in raw_cmd:
        return raw_cmd
    out: list[str] = []
    i = 0
    n = len(raw_cmd)
    in_sq = False
    in_dq = False
    while i < n:
        ch = raw_cmd[i]
        if in_sq:
            out.append(ch)
            if ch == "'":
                in_sq = False
            i += 1
            continue
        if not in_dq and ch == "#" and (i == 0 or raw_cmd[i - 1] in " \t\r\n;|()&"):
            while i < n and raw_cmd[i] != "\n":
                out.append(raw_cmd[i])
                i += 1
            continue
        if ch == "\\":
            if i + 1 < n and raw_cmd[i + 1] == "\n":
                i += 2
                continue
            if i + 2 < n and raw_cmd[i + 1 : i + 3] == "\r\n":
                i += 3
                continue
            if i + 1 < n:
                out.append(ch)
                out.append(raw_cmd[i + 1])
                i += 2
                continue
        if ch == "'" and not in_dq:
            in_sq = True
        elif ch == '"':
            in_dq = not in_dq
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_heredoc_bodies(raw_cmd: str) -> tuple[str, list[str]] | None:
    """Strict literal-only Here-Doc extractor:
    - Rejects `<<<` here-strings, unquoted `<< EOF` delimiters, `$'EOF'` delimiters, header line continuations,
      and any Here-Doc fed into a shell or script interpreter (`sh`, `bash`, `pwsh`, `python`, etc.).
    - Allows ONLY explicitly quoted literal delimiters (`<<'EOF'` or `<<"EOF"`) on non-interpreter commands (e.g. `cat <<'EOF' > draft.txt`).
    """
    if "<" not in raw_cmd:
        return raw_cmd, []
    if _has_forbidden_control_char(raw_cmd) or "<<<" in raw_cmd:
        return None
    if "<<" not in raw_cmd:
        return raw_cmd, []
    lines = raw_cmd.replace("\r\n", "\n").split("\n")
    out_lines: list[str] = []
    bodies: list[str] = []
    in_sq = False
    in_dq = False
    idx = 0
    total = len(lines)
    while idx < total:
        ln = lines[idx]
        idx += 1
        if ln.endswith("\\") and not in_sq:
            return None
        c_i = 0
        ln_n = len(ln)
        rebuilt: list[str] = []
        pending_hds: list[tuple[str, bool]] = []
        while c_i < ln_n:
            ch = ln[c_i]
            if in_sq:
                rebuilt.append(ch)
                if ch == "'":
                    in_sq = False
                c_i += 1
                continue
            if in_dq:
                rebuilt.append(ch)
                if ch == "\\" and c_i + 1 < ln_n:
                    rebuilt.append(ln[c_i + 1])
                    c_i += 2
                    continue
                if ch == '"':
                    in_dq = False
                c_i += 1
                continue
            if ch == "#" and (c_i == 0 or ln[c_i - 1] in " \t;|"):
                rebuilt.append(ln[c_i:])
                break
            if ch == "$":
                return None
            if ch == "\\" and c_i + 1 < ln_n:
                rebuilt.append(ch)
                rebuilt.append(ln[c_i + 1])
                c_i += 2
                continue
            if ch == "'":
                in_sq = True
                rebuilt.append(ch)
                c_i += 1
                continue
            if ch == '"':
                in_dq = True
                rebuilt.append(ch)
                c_i += 1
                continue
            if ln[c_i : c_i + 2] == "<<":
                if c_i + 2 < ln_n and ln[c_i + 2] == "<":
                    return None
                strip_tabs = c_i + 2 < ln_n and ln[c_i + 2] == "-"
                k = c_i + (3 if strip_tabs else 2)
                while k < ln_n and ln[k] in " \t":
                    k += 1
                if k >= ln_n or ln[k] not in ("'", '"'):
                    return None
                q_ch = ln[k]
                k += 1
                d_chars: list[str] = []
                closed_q = False
                while k < ln_n:
                    dc = ln[k]
                    if dc == "\\" and q_ch == '"':
                        return None
                    if dc == q_ch:
                        closed_q = True
                        k += 1
                        break
                    d_chars.append(dc)
                    k += 1
                if not closed_q or (k < ln_n and ln[k] not in " \t;|>&<"):
                    return None
                delim = "".join(d_chars)
                if not delim:
                    return None
                pending_hds.append((delim, strip_tabs))
                rebuilt.append("<< __SCIAUTO_HD__ ")
                c_i = k
                continue
            rebuilt.append(ch)
            c_i += 1
        hdr_rebuilt = "".join(rebuilt)
        out_lines.append(hdr_rebuilt)
        if pending_hds:
            if re.search(
                r"\b(?:sh|bash|zsh|dash|ksh|ash|csh|tcsh|fish|pwsh|powershell|cmd|eval|exec|source|iex|python3?|py|perl|ruby|node|nodejs|rscript|awk|sed)(?:\.exe)?\b",
                hdr_rebuilt,
                re.I,
            ):
                return None
        for delim, strip_tabs in pending_hds:
            b_lines: list[str] = []
            closed_hd = False
            while idx < total:
                cand_ln = lines[idx]
                idx += 1
                cmp_ln = cand_ln.lstrip("\t") if strip_tabs else cand_ln
                if cmp_ln == delim:
                    closed_hd = True
                    break
                b_lines.append(cand_ln)
            if not closed_hd:
                return None
            bodies.append("\n".join(b_lines))
    if in_sq or in_dq:
        return None
    return "\n".join(out_lines), bodies


def _is_unescaped_at(s: str, idx: int) -> bool:
    if idx < 0 or idx >= len(s):
        return False
    bs = 0
    k = idx - 1
    while k >= 0 and s[k] == "\\":
        bs += 1
        k -= 1
    return (bs % 2) == 0


def _has_unquoted_shell_op(s: str) -> bool:
    n = len(s)
    i = 0
    in_sq = False
    in_dq = False
    while i < n:
        ch = s[i]
        if in_sq:
            if ch == "'":
                in_sq = False
            i += 1
            continue
        if in_dq:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_dq = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "'":
            in_sq = True
            i += 1
            continue
        if ch == '"':
            in_dq = True
            i += 1
            continue
        if ch in "<>|&;":
            return True
        i += 1
    return in_sq or in_dq


def _reject_shell_metaprogramming(raw_cmd: str) -> bool:
    """Fail-Closed lexical verifier: rejects ANY dynamic expansion, C0/DEL/C1/Unicode control chars,
    subshells, backticks, globs, braces, carets, `%` env syntax, line continuations, or comment metacharacters.
    """
    if "`" in raw_cmd or _has_forbidden_control_char(raw_cmd):
        return True
    if re.search(r"""['"]\s*[+,]\s*['"]""", raw_cmd):
        return True
    n = len(raw_cmd)
    i = 0
    in_sq = False
    in_dq = False
    while i < n:
        ch = raw_cmd[i]
        if in_sq:
            if ch == "'":
                in_sq = False
            i += 1
            continue
        if in_dq:
            if ch == "$":
                return True
            if ch == "\\":
                if i + 1 >= n or raw_cmd[i + 1] in "\r\n":
                    return True
                i += 2
                continue
            if ch == '"':
                in_dq = False
            i += 1
            continue
        if ch == "#" and (i == 0 or (raw_cmd[i - 1] in " \t\r\n;|" and _is_unescaped_at(raw_cmd, i - 1))):
            j = i + 1
            while j < n and raw_cmd[j] != "\n":
                if raw_cmd[j] in "&|;$^%<>\\":
                    return True
                j += 1
            i = j
            continue
        if ch in ("$", "^", "%", "*", "?", "[", "]", "{", "}", "(", ")", "~"):
            return True
        if ch == "\\":
            if i + 1 >= n or raw_cmd[i + 1] in "\r\n":
                return True
            i += 2
            continue
        if ch == "'":
            in_sq = True
            i += 1
            continue
        if ch == '"':
            in_dq = True
            i += 1
            continue
        i += 1
    return in_sq or in_dq


def _split_shell_clauses_with_pipe_meta(raw_cmd: str) -> list[tuple[str, bool]] | None:
    """Split a verified literal-only command into `(clause, is_piped_stdin)` pairs, stripping safe `#` comments."""
    clauses: list[tuple[str, bool]] = []
    cur: list[str] = []
    next_piped = False
    n = len(raw_cmd)
    i = 0
    in_sq = False
    in_dq = False
    while i < n:
        ch = raw_cmd[i]
        if in_sq:
            cur.append(ch)
            if ch == "'":
                in_sq = False
            i += 1
            continue
        if in_dq:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                cur.append(raw_cmd[i + 1])
                i += 2
                continue
            if ch == '"':
                in_dq = False
            i += 1
            continue
        if ch == "#" and (i == 0 or (raw_cmd[i - 1] in " \t\r\n;|" and _is_unescaped_at(raw_cmd, i - 1))):
            while i < n and raw_cmd[i] != "\n":
                i += 1
            continue
        if ch == "\\" and i + 1 < n:
            cur.append(ch)
            cur.append(raw_cmd[i + 1])
            i += 2
            continue
        if ch == "'":
            in_sq = True
            cur.append(ch)
            i += 1
            continue
        if ch == '"':
            in_dq = True
            cur.append(ch)
            i += 1
            continue
        if ch in ";\n\r":
            clauses.append(("".join(cur), next_piped))
            cur = []
            next_piped = False
            i += 1
            continue
        if ch == "|" and i + 1 < n and raw_cmd[i + 1] == "|":
            clauses.append(("".join(cur), next_piped))
            cur = []
            next_piped = False
            i += 2
            continue
        if ch == "|":
            if i > 0 and raw_cmd[i - 1] == ">" and _is_unescaped_at(raw_cmd, i - 1):
                cur.append(ch)
                i += 1
                continue
            left_s = "".join(cur).strip()
            if not left_s:
                return None
            clauses.append((left_s, next_piped))
            cur = []
            next_piped = True
            i += 1
            continue
        if ch == "&" and i + 1 < n and raw_cmd[i + 1] == "&":
            clauses.append(("".join(cur), next_piped))
            cur = []
            next_piped = False
            i += 2
            continue
        if ch == "&":
            if i > 0 and raw_cmd[i - 1] in "<>" and _is_unescaped_at(raw_cmd, i - 1):
                cur.append(ch)
                i += 1
                continue
            return None
        cur.append(ch)
        i += 1
    if in_sq or in_dq:
        return None
    tail_s = "".join(cur)
    if next_piped and not tail_s.strip():
        return None
    clauses.append((tail_s, next_piped))
    return clauses


def _extract_redirs_and_clean_cmd(sub: str) -> tuple[str | None, list[tuple[str, str, str]]]:
    """Strip unquoted literal shell redirections and return `(cleaned_cmd, [(op_core, target_posix, target_win), ...])`."""
    out_chars: list[str] = []
    targets: list[tuple[str, str, str]] = []
    n = len(sub)
    i = 0
    in_sq = False
    in_dq = False
    while i < n:
        ch = sub[i]
        if in_sq:
            out_chars.append(ch)
            if ch == "'":
                in_sq = False
            i += 1
            continue
        if in_dq:
            out_chars.append(ch)
            if ch == "\\" and i + 1 < n:
                out_chars.append(sub[i + 1])
                i += 2
                continue
            if ch == '"':
                in_dq = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            out_chars.append(ch)
            out_chars.append(sub[i + 1])
            i += 2
            continue
        if ch == "'":
            in_sq = True
            out_chars.append(ch)
            i += 1
            continue
        if ch == '"':
            in_dq = True
            out_chars.append(ch)
            i += 1
            continue

        op_match = None
        if ch.isdigit() and (i == 0 or (sub[i - 1] in " \t\r\n;|<>" and _is_unescaped_at(sub, i - 1))):
            j_dig = i
            while j_dig < n and sub[j_dig].isdigit():
                j_dig += 1
            op_match = _REDIR_OP_RE.match(sub, j_dig)
        elif ch in "<>&":
            op_match = _REDIR_OP_RE.match(sub, i)

        if op_match is not None:
            op_core = op_match.group(0)
            if op_core == "<<<":
                return None, targets
            k = op_match.end()
            while k < n and sub[k] in " \t":
                k += 1
            if k >= n or sub[k] in ";|&()\n\r<>":
                return None, targets
            w_posix: list[str] = []
            w_win: list[str] = []
            w_sq = False
            w_dq = False
            saw_quote = False
            while k < n:
                wc = sub[k]
                if w_sq:
                    if wc == "'":
                        w_sq = False
                    else:
                        w_posix.append(wc)
                        w_win.append(wc)
                    k += 1
                    continue
                if w_dq:
                    if wc == "\\" and k + 1 < n and sub[k + 1] in ('"', "\\", "$", "`"):
                        w_posix.append(sub[k + 1])
                        w_win.append(sub[k + 1])
                        k += 2
                        continue
                    if wc == '"':
                        w_dq = False
                    else:
                        w_posix.append(wc)
                        w_win.append(wc)
                    k += 1
                    continue
                if wc in " \t\r\n;|&()<>":
                    break
                if wc == "'":
                    w_sq = True
                    saw_quote = True
                    k += 1
                    continue
                if wc == '"':
                    w_dq = True
                    saw_quote = True
                    k += 1
                    continue
                if wc == "\\" and k + 1 < n:
                    saw_quote = True
                    w_posix.append(sub[k + 1])
                    w_win.append("\\")
                    w_win.append(sub[k + 1])
                    k += 2
                    continue
                w_posix.append(wc)
                w_win.append(wc)
                k += 1
            if w_sq or w_dq:
                return None, targets
            tp_str = "".join(w_posix).strip()
            tw_str = "".join(w_win).strip()
            if op_core in ("<<", "<<-") and tp_str != "__SCIAUTO_HD__":
                return None, targets
            if op_core in ("<&", ">&"):
                if saw_quote or not (tp_str == "-" or tp_str.isdigit()):
                    return None, targets
                is_fd_dup = True
            else:
                is_fd_dup = False
            if tp_str and tp_str != "__SCIAUTO_HD__" and not is_fd_dup:
                targets.append((op_core, tp_str, tw_str))
            out_chars.append(" ")
            i = k
            continue

        out_chars.append(ch)
        i += 1
    cleaned_res = "".join(out_chars)
    if _has_unquoted_shell_op(cleaned_res):
        return None, targets
    return cleaned_res, targets


def _split_ps_enc_switch(tok: str) -> tuple[bool, str | None]:
    t = str(tok or "").strip()
    if len(t) < 2 or t[0] not in ("-", "/"):
        return False, None
    sw, has_colon, inline_val = t[1:].partition(":")
    sw_low = sw.lower()
    is_enc = sw_low in ("e", "ec") or (bool(sw_low) and "encodedcommand".startswith(sw_low))
    if not is_enc:
        return False, None
    return True, (inline_val if has_colon else None)


def _split_ps_cmd_switch(tok: str) -> tuple[bool, str | None]:
    t = str(tok or "").strip()
    if len(t) < 2 or t[0] not in ("-", "/"):
        return False, None
    sw, has_colon, _ = t[1:].partition(":")
    if has_colon:
        return False, None
    if sw.lower() not in ("c", "command"):
        return False, None
    return True, None


def _shell_split_preserve_win_backslash(sub: str) -> list[str]:
    return shlex.split(re.sub(r'\\(?![\\"\'])', r"\\\\", sub), posix=True)


def _posix_unescape_non_win_toks(sub: str, toks_win: list[str]) -> list[str]:
    try:
        toks_posix = shlex.split(sub, posix=True)
    except ValueError:
        return toks_win
    if len(toks_posix) != len(toks_win):
        return toks_posix
    merged: list[str] = []
    for tw, tp in zip(toks_win, toks_posix):
        if re.match(r"^[A-Za-z]:\\", tw) or tw.startswith("\\\\"):
            merged.append(tw)
        else:
            merged.append(tp)
    return merged


def _cmd_stem(raw_tok: str) -> str:
    head = str(raw_tok or "").strip("'\"` ()[]{}").lower().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    return head[:-4] if head.endswith(".exe") else head


def _expand_shell_segments(
    raw_cmd: str,
    depth: int = 0,
    decoded_acc: list[str] | None = None,
    redir_acc: list[str] | None = None,
    *,
    _in_ps_ctx: bool = False,
    write_redir_acc: list[str] | None = None,
) -> list[list[str]] | None:
    """Strict Positive-Allowlist Literal Shell AST Verifier (`Round 41`):
    - Rejects all C0/DEL/C1/Unicode control chars, dynamic `$`/`` ` ``/`^`/`%`/globs/braces/subshells/continuations, and `&>`/`&>>`;
    - Allows `<<'EOF'` ONLY on standalone unquoted `cat`;
    - Restricts executable stems to `_BENIGN_LITERAL_STEMS` plus strictly validated read-only `git`, `python -V`,
      `sh`/`bash -c`, and `powershell`/`pwsh -c` (single standalone clause, zero chaining or write-then-execute).
    """
    if depth > 6:
        return None
    if "`" in raw_cmd or _has_forbidden_control_char(raw_cmd):
        return None
    hd_res = _extract_heredoc_bodies(raw_cmd)
    if hd_res is None:
        return None
    hd_cleaned, heredoc_bodies = hd_res
    if _reject_shell_metaprogramming(hd_cleaned):
        return None

    for hb in heredoc_bodies:
        if _has_forbidden_control_char(hb):
            return None
        if decoded_acc is not None:
            decoded_acc.append(hb)
            hb_unfolded = re.sub(r"\\\r?\n", "", hb)
            if hb_unfolded != hb:
                decoded_acc.append(hb_unfolded)

    clauses = _split_shell_clauses_with_pipe_meta(hd_cleaned)
    if clauses is None:
        return None
    if heredoc_bodies and (len(clauses) != 1 or clauses[0][1]):
        return None

    out: list[list[str]] = []
    saw_file_write_redir = False
    saw_shell_or_interp = False

    for part, is_piped_stdin in clauses:
        sub = part.strip()
        if not sub:
            if is_piped_stdin:
                return None
            continue
        clean_sub, r_triples = _extract_redirs_and_clean_cmd(sub)
        if clean_sub is None:
            return None
        has_input_redir = bool(heredoc_bodies)
        for op_core, t_posix, t_win in r_triples:
            if any(ch in t_posix or ch in t_win for ch in ("$", "`", "\x00", "*", "?", "[", "{", "}")):
                return None
            if op_core in ("<", "<>", "<&"):
                has_input_redir = True
            if op_core in (">", ">>", ">|", "&>", "&>>", "<>", ">&") and t_posix.lower() not in ("/dev/null", "nul"):
                saw_file_write_redir = True
                if write_redir_acc is not None:
                    write_redir_acc.append(t_posix)
                    if t_win != t_posix:
                        write_redir_acc.append(t_win)
            if decoded_acc is not None:
                decoded_acc.append(f"{op_core} {t_posix}")
                if t_win != t_posix:
                    decoded_acc.append(f"{op_core} {t_win}")
            if redir_acc is not None:
                redir_acc.append(t_posix)
                if t_win != t_posix:
                    redir_acc.append(t_win)
        if not clean_sub.strip():
            if is_piped_stdin or heredoc_bodies:
                return None
            continue
        try:
            toks_win = _shell_split_preserve_win_backslash(clean_sub)
        except ValueError:
            return None
        if not toks_win:
            if heredoc_bodies:
                return None
            continue
        toks_posix = _posix_unescape_non_win_toks(clean_sub, toks_win)
        if heredoc_bodies and (toks_win != ["cat"] or toks_posix != ["cat"]):
            return None

        for cand_seg in (toks_win, toks_posix):
            if is_piped_stdin or has_input_redir:
                if any(_cmd_stem(ct) in _SHELL_OR_INTERP_STEMS for ct in cand_seg):
                    return None
            if _cmd_stem(cand_seg[0]) in _SHELL_OR_INTERP_STEMS:
                saw_shell_or_interp = True

        if decoded_acc is not None:
            decoded_acc.append(" ".join(toks_win))
            if toks_posix != toks_win:
                decoded_acc.append(" ".join(toks_posix))

        nested = _unwrap_tok_segment(
            toks_win, depth, decoded_acc, redir_acc, _in_ps_ctx=_in_ps_ctx, write_redir_acc=write_redir_acc
        )
        if nested is None:
            return None
        out.extend(nested)
        if toks_posix != toks_win:
            nested_p = _unwrap_tok_segment(
                toks_posix, depth, decoded_acc, redir_acc, _in_ps_ctx=_in_ps_ctx, write_redir_acc=write_redir_acc
            )
            if nested_p is None:
                return None
            for sp in nested_p:
                if sp not in out:
                    out.append(sp)

    if not out:
        return None
    if saw_shell_or_interp and (len(clauses) != 1 or len(out) != 1 or saw_file_write_redir):
        return None
    if _in_ps_ctx:
        if heredoc_bodies or len(clauses) != 1 or saw_file_write_redir:
            return None
        for seg in out:
            if (
                not seg
                or _cmd_stem(seg[0]) not in _BENIGN_LITERAL_STEMS
                or _cmd_stem(seg[0]) in ("rm", "mkdir", "touch")
                or "/" in seg[0]
                or "\\" in seg[0]
            ):
                return None
            if not all(re.fullmatch(r"[A-Za-z0-9_./\\]+", tok) for tok in seg):
                return None
    return out


