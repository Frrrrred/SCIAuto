"""Source text collector, workspace target canonicalizer, and `evaluate_permission_cascade`."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re


def _extract_code_ref_tokens(src: str, *, cur_rel_dir: str = "") -> list[str]:
    import ast

    toks = list(re.findall(r"""['"]([^'"\r\n]{1,4096})['"]""", src))
    toks.extend(t for t in re.split(r"[\s'\"`()\[\]{};,=!]+", src) if t)
    py_only = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith(("!", "%")))
    try:
        imp_rels, bad_rel = _extract_py_import_cands(ast.parse(py_only), cur_rel_dir)
        toks.extend(imp_rels)
        if bad_rel:
            toks.append(_FAIL_CLOSED_SENTINEL)
    except SyntaxError:
        cur_parts = [p for p in str(cur_rel_dir or "").replace("\\", "/").strip("/").split("/") if p and p != "."]
        for m_imp in re.finditer(
            r"(?:^|;)\s*(?:from\s+(\.*[A-Za-z0-9_.]*)\s+import\s+(?:\(([^)]*)\)|([^\n;#]+))|import\s+([^\n;#]+))",
            py_only,
            re.M,
        ):
            frm_mod = m_imp.group(1)
            frm_body = m_imp.group(2) if m_imp.group(2) is not None else m_imp.group(3)
            imp_body = m_imp.group(4)
            if frm_mod is not None and frm_body is not None:
                lvl = len(frm_mod) - len(frm_mod.lstrip("."))
                rem = frm_mod.lstrip(".").replace(".", "/")
                base_d = "/".join(cur_parts[: max(0, len(cur_parts) - max(0, lvl - 1))]) if lvl > 0 else ("/".join(cur_parts) if cur_parts else "")
                for b_root in ([base_d] if lvl > 0 else ["", base_d]):
                    pref = "/".join(x for x in (b_root, rem) if x)
                    if pref:
                        toks.extend((f"{pref}.py", f"{pref}/__init__.py", f"{pref}/__main__.py"))
                    for item in frm_body.split(","):
                        nm = item.strip().split()[0] if item.strip() else ""
                        if nm and nm != "*":
                            sub_p = f"{pref}/{nm}" if pref else nm
                            toks.extend((f"{sub_p}.py", f"{sub_p}/__init__.py", f"{sub_p}/__main__.py"))
            elif imp_body is not None:
                for item in imp_body.split(","):
                    nm = item.strip().split()[0].strip(".") if item.strip() else ""
                    if nm:
                        parts_i = [seg for seg in nm.split(".") if seg]
                        for idx_p in range(1, len(parts_i) + 1):
                            p_m = "/".join(parts_i[:idx_p])
                            toks.extend((f"{p_m}.py", f"{p_m}/__init__.py", f"{p_m}/__main__.py"))
                            if cur_parts:
                                cp = "/".join(cur_parts)
                                toks.extend((f"{cp}/{p_m}.py", f"{cp}/{p_m}/__init__.py", f"{cp}/{p_m}/__main__.py"))
    return toks


_NUMBER_FIELD = r"[+-]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"
# Only the fields after a numeric stem can be simple group/visit codes.
# Preserve every decoded word and check comma-delimited names against the
# directory index. Standalone tab-delimited labels still use normal resolution.
_RECORD_FIELD = rf"(?:{_NUMBER_FIELD}|[A-Za-z][A-Za-z0-9_]*)"
_NUMERIC_RECORD = re.compile(rf"{_NUMBER_FIELD}(?:[,\t]{_RECORD_FIELD})+")
_NUMERIC_REF = re.compile(rf"{_NUMBER_FIELD}(?:,{_RECORD_FIELD})*")


def _windows_entry_names(root):
    # Include 8.3 aliases as well as long names. A normal listdir misses the former.
    import ctypes
    from ctypes import wintypes as win

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    data = win.WIN32_FIND_DATAW()
    api.FindFirstFileW.argtypes = [win.LPCWSTR, ctypes.POINTER(type(data))]
    api.FindFirstFileW.restype = win.HANDLE
    api.FindNextFileW.argtypes = [win.HANDLE, ctypes.POINTER(type(data))]
    api.FindClose.argtypes = [win.HANDLE]
    handle = api.FindFirstFileW(str(root / "*"), ctypes.byref(data))
    if handle == win.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        while True:
            yield data.cFileName
            if data.cAlternateFileName:
                yield data.cAlternateFileName
            if not api.FindNextFileW(handle, ctypes.byref(data)):
                error = ctypes.get_last_error()
                if error != 18:  # ERROR_NO_MORE_FILES
                    raise ctypes.WinError(error)
                break
    finally:
        api.FindClose(handle)


def _numeric_ref_names(root):
    names = _windows_entry_names(root) if os.name == "nt" else os.listdir(root)
    return {name.casefold() for name in names if name.startswith(tuple("0123456789+-"))}


def _decoded_refs(root, decoded):
    """Elide only absent, simple numeric leaves. Keep possible dotted module roots."""
    from workbench.rule_files import signature

    names = None
    try:
        for item in decoded:
            for token in item.split():
                if len(decoded) >= 32 and len(token) <= 255 and _NUMERIC_REF.fullmatch(token):
                    if names is None:
                        stamp = signature(root.stat())
                        names = _numeric_ref_names(root)
                    key = token.casefold()
                    if key not in names and key.partition(".")[0] not in names:
                        continue
                yield token
        if names is not None and stamp != signature(root.stat()):
            yield _FAIL_CLOSED_SENTINEL
    except OSError:
        yield _FAIL_CLOSED_SENTINEL


def _collect_subprocess_source_text(
    norm_args: dict, *, workspace_path=None, script_texts_out: list[str] | None = None, tool_name: str = "", reviewed_tables=None
) -> str:
    from pathlib import Path
    from workbench.event_log import is_reparse_or_link

    is_remote_slurm_spec = (tool_name == "sciauto_slurm_job") or (
        not tool_name
        and bool(norm_args)
        and set(norm_args.keys()) <= _SLURM_JOB_SCHEMA_KEYS
        and "remote_workdir" in norm_args
        and norm_args.get("action") in ("direct-ssh", "submit-sbatch", "status", "cancel")
    )
    chunks: list[str] = []
    tokens_for_scripts: list[str] = []
    for k in ("code", "script", "command", "cmd", "source"):
        v = norm_args.get(k)
        if isinstance(v, str) and v:
            chunks.append(v)
            tokens_for_scripts.extend(_extract_code_ref_tokens(v))
        elif isinstance(v, (list, tuple)):
            for x in v:
                if x:
                    sx = str(x)
                    chunks.append(sx)
                    tokens_for_scripts.extend(_extract_code_ref_tokens(sx))
    argv_v = norm_args.get("argv")
    if isinstance(argv_v, (list, tuple)):
        for x in argv_v:
            if x:
                sx = str(x)
                chunks.append(sx)
                tokens_for_scripts.append(sx)
    cells_v = norm_args.get("cells")
    if isinstance(cells_v, (list, tuple)):
        chunks.append(json.dumps(cells_v, ensure_ascii=False))
        for cell in cells_v:
            if isinstance(cell, dict):
                for ck in ("code", "source"):
                    cv = cell.get(ck)
                    if isinstance(cv, str) and cv:
                        tokens_for_scripts.extend(_extract_code_ref_tokens(cv))
                    elif isinstance(cv, (list, tuple)):
                        tokens_for_scripts.extend(_extract_code_ref_tokens("".join(str(x) for x in cv)))
            elif isinstance(cell, str) and cell:
                tokens_for_scripts.extend(_extract_code_ref_tokens(cell))

    dec_chunks: list[str] = []
    redir_targets: list[str] = []
    for k in ("command", "cmd", "argv"):
        v_ps = norm_args.get(k)
        if is_remote_slurm_spec:
            if v_ps is not None and (not isinstance(v_ps, str) or (v_ps.strip() and not _is_safe_remote_slurm_command(v_ps))):
                chunks.append(_FAIL_CLOSED_SENTINEL)
            continue
        if isinstance(v_ps, (list, tuple)) and v_ps:
            t_in = [str(x) for x in v_ps if str(x).strip()]
            unwrapped_segs = _unwrap_tok_segment(t_in, 0, dec_chunks, redir_targets, _from_argv=True) if t_in else []
            if unwrapped_segs is None:
                chunks.append(_FAIL_CLOSED_SENTINEL)
            else:
                for seg_u in unwrapped_segs:
                    tokens_for_scripts.extend(seg_u)
        elif isinstance(v_ps, str) and v_ps.strip():
            expanded_segs = _expand_shell_segments(v_ps, 0, dec_chunks, redir_targets)
            if expanded_segs is None:
                chunks.append(_FAIL_CLOSED_SENTINEL)
            else:
                for seg_e in expanded_segs:
                    tokens_for_scripts.extend(seg_e)
    for dc in dec_chunks:
        chunks.append(dc)
        tokens_for_scripts.extend(dc.split())
    tokens_for_scripts.extend(redir_targets)

    if workspace_path is not None:
        from workbench import hooks, provenance

        try:
            root = Path(hooks._strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
        except (OSError, ValueError):
            chunks.append(_FAIL_CLOSED_SENTINEL)
            return "\n".join(chunks)
        for rt in redir_targets:
            rt_s = str(rt or "").strip()
            if not rt_s or rt_s.lower() in ("/dev/null", "nul"):
                continue
            _, rt_out = _canonicalize_workspace_rel_target(rt_s, root)
            if rt_out:
                chunks.append(_FAIL_CLOSED_SENTINEL)
                break
        try:
            has_active_blind = bool(provenance.ProvenanceLedger(root).list_blind_locks())
        except Exception:
            has_active_blind = True
        seen_scripts: set[Path] = set()
        seen_toks: set[str] = set()
        t_idx = 0
        while t_idx < len(tokens_for_scripts):
            tok = tokens_for_scripts[t_idx]
            t_idx += 1
            if tok == _FAIL_CLOSED_SENTINEL:
                chunks.append(_FAIL_CLOSED_SENTINEL)
                continue
            try:
                clean_tok = _REDIR_PREFIX_RE.sub("", tok.strip("'\"`()[]{}")).strip("'\"`()[]{}")
                for sep_c in ("=", ":"):
                    if sep_c in clean_tok and not (sep_c == ":" and len(clean_tok) >= 2 and clean_tok[1] == ":" and clean_tok[0].isalpha()):
                        rhs_tok = clean_tok.split(sep_c, 1)[-1].strip("'\"`()[]{}")
                        if rhs_tok and rhs_tok != clean_tok:
                            tokens_for_scripts.append(rhs_tok)
                if not clean_tok or any(c in clean_tok for c in '<>"|?*;\n\r\x00'):
                    continue
                is_multi_seg = "/" in clean_tok or "\\" in clean_tok
                if not is_multi_seg and len(clean_tok) > 255:
                    continue
                if is_multi_seg and len(clean_tok) > 65536:
                    chunks.append(_FAIL_CLOSED_SENTINEL)
                    break
                norm_tok = os.path.normpath(clean_tok.replace("\\", "/"))
                if os.name != "nt":
                    norm_tok = norm_tok.replace("\\", "/")
                if not norm_tok or norm_tok == "." or norm_tok in seen_toks:
                    continue
                seen_toks.add(norm_tok)
                if len(norm_tok) > 4096:
                    if is_multi_seg:
                        chunks.append(_FAIL_CLOSED_SENTINEL)
                    continue
                m_att_m = re.match(r"^-[iIbBdEsvVquxO]*m([A-Za-z_][A-Za-z0-9_.]*)$", clean_tok)
                if m_att_m:
                    p_dm = m_att_m.group(1).strip(".").replace(".", "/")
                    if p_dm:
                        tokens_for_scripts.extend((f"{p_dm}.py", f"{p_dm}/__init__.py", f"{p_dm}/__main__.py"))
                    continue
                m_att_c = re.match(r"^-[iIbBdEsvVquxO]*c(.+)$", clean_tok, re.S)
                if m_att_c:
                    chunks.append(m_att_c.group(1))
                    tokens_for_scripts.extend(_extract_code_ref_tokens(m_att_c.group(1)))
                    continue
                if norm_tok.startswith("-") and (
                    Path(norm_tok).is_absolute() or not os.path.lexists(root / norm_tok)
                ):
                    continue
                if "." in norm_tok and "/" not in norm_tok and "\\" not in norm_tok and not os.path.lexists(root / norm_tok):
                    p_dot = norm_tok.strip(".").replace(".", "/")
                    if p_dot:
                        tokens_for_scripts.extend((f"{p_dot}.py", f"{p_dot}/__init__.py", f"{p_dot}/__main__.py"))
                cand_raw = Path(norm_tok) if Path(norm_tok).is_absolute() else (root / norm_tok)
                if not os.path.lexists(cand_raw) and not (
                    os.name == "nt" and os.path.lexists(hooks._nt_win32_equiv_path(cand_raw))
                ):
                    continue
                if has_active_blind and hooks._aliases_protected_inode(str(cand_raw), root, only_blind=True) == "blind_data_locked":
                    chunks.append(_FAIL_CLOSED_SENTINEL)
                    continue
                cand = Path(hooks._strip_win32_extended_prefix(str(cand_raw.resolve())))
                rel_u = hooks._rel_under_root_ci_safe(cand, root)
                if not rel_u or cand in seen_scripts or is_reparse_or_link(cand):
                    continue
                if cand.is_dir():
                    rel_d_s = "/".join(rel_u)
                    tokens_for_scripts.extend((f"{rel_d_s}/__init__.py", f"{rel_d_s}/__main__.py"))
                    continue
                if not cand.is_file():
                    continue
                seen_scripts.add(cand)
                if len(seen_scripts) > _MAX_INSPECTED_SCRIPTS:
                    chunks.append(_FAIL_CLOSED_SENTINEL)
                    if script_texts_out is not None:
                        script_texts_out.append("scancel -u __overflow__")
                    break
                sz = cand.stat().st_size
                if sz <= MAX_INSPECTED_SCRIPT_BYTES:
                    s_txt = cand.read_text(encoding="utf-8", errors="replace")
                    chunks.append(s_txt)
                    if script_texts_out is not None:
                        script_texts_out.append(s_txt)
                    cur_script_dir = "/".join(rel_u[:-1])
                    s_dec: list[str] = []
                    s_redirs: list[str] = []
                    exp_full = _expand_shell_segments(s_txt, 0, s_dec, s_redirs)
                    if exp_full is not None:
                        for seg_f in exp_full:
                            tokens_for_scripts.extend(seg_f)
                            if cur_script_dir:
                                tokens_for_scripts.extend(f"{cur_script_dir}/{x}" for x in seg_f[1:] if str(x) and not str(x).startswith("-"))
                    else:
                        s_folded = _fold_line_continuations(s_txt)
                        if s_folded != s_txt:
                            chunks.append(s_folded)
                        is_shell_file = cand.suffix.lower() in _SHELL_SCRIPT_SUFFIXES or s_txt.lstrip().startswith("#!")
                        if is_shell_file or re.search(r"\b(?:powershell|pwsh|scancel)(?:\.exe)?\b", s_folded, re.I):
                            chunks.append(_FAIL_CLOSED_SENTINEL)
                        for ln in s_folded.splitlines():
                            # A numerical command stem cannot dispatch or redirect. The lexer
                            # still emits its decoded text, including every candidate filename.
                            if len(ln) <= 4096 and _NUMERIC_RECORD.fullmatch(ln):
                                s_dec.append(ln.replace("\t", " "))
                                continue
                            exp_ln = _expand_shell_segments(ln, 0, s_dec, s_redirs)
                            if exp_ln is not None:
                                for seg_ln in exp_ln:
                                    tokens_for_scripts.extend(seg_ln)
                    if cand.suffix.lower() in (".py", ".pyw", ".pyx", ".r", ".rmd"):
                        ref_sub = _extract_code_ref_tokens(s_txt, cur_rel_dir=cur_script_dir)
                        tokens_for_scripts.extend(ref_sub)
                        if cur_script_dir:
                            tokens_for_scripts.extend(
                                f"{cur_script_dir}/{rt_sub}"
                                for rt_sub in ref_sub
                                if rt_sub and rt_sub != _FAIL_CLOSED_SENTINEL and not rt_sub.startswith("-")
                            )
                    chunks.extend(s_dec)
                    if script_texts_out is not None:
                        script_texts_out.extend(s_dec)
                    tokens_for_scripts.extend(_decoded_refs(root, s_dec))
                    tokens_for_scripts.extend(s_redirs)
                elif reviewed_tables is not None and tool_name=="sciauto_run_python" and not has_active_blind:
                    try:
                        names = _windows_entry_names if os.name=="nt" else os.listdir
                        table = reviewed_tables.inspect(root,cand,names,_NUMERIC_RECORD)
                    except (OSError,ValueError):
                        chunks.append(_FAIL_CLOSED_SENTINEL)
                        continue
                    chunks.append(table)
                    if "\t" in table:
                        chunks.append(table.replace("\t"," "))
                    if script_texts_out is not None:
                        script_texts_out.append(table)
                else:
                    chunks.append(_FAIL_CLOSED_SENTINEL)
            except (OSError, ValueError):
                continue
    return "\n".join(chunks)


def _canonicalize_workspace_rel_target(raw_cand: str, workspace_path) -> tuple[str, bool]:
    from pathlib import Path
    from workbench import hooks

    raw_s = str(raw_cand or "").strip()
    if "__SCIAUTO_SUB__" in raw_s:
        return "", True
    if not raw_s or raw_s == ".":
        return "", False
    if workspace_path is None:
        norm_p = os.path.normpath(raw_s.replace("\\", "/")).replace("\\", "/").lstrip("/")
        return ("" if norm_p == "." else norm_p), False
    try:
        root = Path(hooks._strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
    except (OSError, ValueError):
        return "", True

    clean_s = hooks._strip_win32_extended_prefix(raw_s)
    p0 = Path(clean_s)
    if p0.is_absolute():
        cp = p0
    elif os.name == "nt" and clean_s[:1] in ("/", "\\") and not clean_s.startswith(("\\\\", "//")):
        if not root.drive:
            return "", True
        cp = Path(root.drive + "\\" + clean_s.lstrip("/\\").replace("/", "\\"))
    else:
        cp = root / clean_s

    try:
        lex_abs = Path(os.path.abspath(str(cp)))
        if hooks._first_reparse_between(root, lex_abs) is not None:
            return "", True
        res_p = Path(hooks._strip_win32_extended_prefix(str(cp.resolve())))
        if os.name == "nt":
            res_p = Path(hooks._strip_win32_extended_prefix(str(hooks._nt_win32_equiv_path(cp).resolve())))
        rel_u = hooks._rel_under_root_ci_safe(res_p, root)
        if rel_u is not None and len(rel_u) > 0:
            return "/".join(rel_u), False
    except (OSError, ValueError):
        return "", True
    return "", True


def evaluate_permission_cascade(
    *,
    workspace_path,
    tool_name: str,
    args: dict | None = None,
    active_run_ids: set[str] | tuple[str, ...] = (),
    static_mode: str = "project",
    consent_source: str = "none",
    named_targets: set[str] | tuple[str, ...] = (),
    allowed_slurm_job_ids: set[str] | tuple[str, ...] = (),
    reconsideration_note: str = "",
    reviewed_digests=None,
) -> dict:
    """C5 4-Tier Scientific Risk & Session-Created Ownership Permission Cascade:
    1) HARD_DENY (deterministic hooks, protected_raw/.sciauto write, blinded_holdout read/exec, wildcard scancel — NEVER overridable)
    2) OWNERSHIP_ALLOW (transcript-proven session_created workspace files or safe non-blinded reads)
    3) STATIC_POLICY (explicit 'deny' or 'allow' when no hard/named boundary is crossed)
    4) NAMED_CONSENT_ASK (modifying pre-existing manuscript/assets, env install, remote GPU submit;
       peer/teammate messages NEVER satisfy human consent!)
    """
    from workbench import agent_tools as _at, hooks, provenance

    norm_args = dict(args) if isinstance(args, dict) else {}
    if tool_name == "sciauto_notebook_cell":
        raw_nb = norm_args.get("notebook_path")
        eff_nb = raw_nb.strip() if isinstance(raw_nb, str) and raw_nb.strip() else ""
        if eff_nb and not eff_nb.lower().endswith(".ipynb"):
            eff_nb += ".ipynb"
        norm_args = {
            "notebook_path": eff_nb,
            **({"code": norm_args["code"]} if "code" in norm_args else {}),
            **({"markdown": norm_args["markdown"]} if "markdown" in norm_args else {}),
        }
    if tool_name == "sciauto_compile_manuscript":
        c_kind = str(norm_args.get("kind") or "").strip().lower()
        raw_p = norm_args.get("path")
        eff_p = raw_p.strip() if isinstance(raw_p, str) and raw_p.strip() else (f"main.{c_kind}" if c_kind in ("tex", "typ") else "")
        norm_args = {
            "kind": norm_args.get("kind"),
            "path": eff_p,
            **({"source": norm_args["source"]} if "source" in norm_args else {}),
        }
    path_candidates = hooks._extract_path_candidates(norm_args, tool_name=tool_name)
    rel_target, target_out_of_ws = _canonicalize_workspace_rel_target(
        str(path_candidates[0] if path_candidates else ""), workspace_path
    )
    peer_rejected = str(consent_source or "").casefold() in UNTRUSTED_CONSENT_SOURCES

    def _res(tier: str, decision: str, rule_path: list[str], reason: str, *, rev: bool = True, peer: bool = peer_rejected, **extra) -> dict:
        return {"tier": tier, "decision": decision, "rulePath": rule_path, "reason": reason, "reversible": rev, "peerConsentRejected": peer, **extra}

    # Tier 1: HARD_DENY (Hooks + Manuscript suffix guard + Blinded Holdout + Cross-session batch kill)
    if tool_name == "sciauto_compile_manuscript":
        comp_kind = str(norm_args.get("kind") or "").strip().lower()
        comp_rel_chk = rel_target or (f"main.{comp_kind}" if comp_kind in ("tex", "typ") else "")
        if target_out_of_ws or comp_kind not in ("tex", "typ") or not comp_rel_chk.lower().endswith(f".{comp_kind}"):
            return _res("HARD_DENY", "deny", ["hard_rule", "manuscript_extension_mismatch"],
                        f"文稿编译路径 `{comp_rel_chk}` 必须位于工程内且后缀与类型 `.{comp_kind}` 一致，严禁越界或覆写任意文件。")
        pdf_rel_chk = Path(comp_rel_chk).with_suffix(".pdf").as_posix()
        if pdf_rel_chk not in path_candidates:
            path_candidates = [*path_candidates, pdf_rel_chk]
        for ms_cand in (comp_rel_chk, pdf_rel_chk):
            alias_hit = hooks._aliases_protected_inode(ms_cand, workspace_path)
            if (alias_hit or hooks._is_raw_protected_rel(ms_cand, workspace_path)
                    or hooks._is_control_plane_protected_rel(ms_cand, workspace_path)
                    or hooks._is_host_exec_persistence_rel(ms_cand, workspace_path)
                    or _at._is_in_workspace_git_persistence_target(workspace_path, ms_cand)):
                return _res("HARD_DENY", "deny", ["hook", alias_hit or "raw_data_immutable"],
                            f"文稿源文件或输出 PDF `{ms_cand}` 落在受保护目录或关联受保护 inode，禁止覆写。")

    if target_out_of_ws and tool_name in ("sciauto_write_file", "sciauto_edit_file", "sciauto_read_file", "sciauto_list_files", "sciauto_notebook_cell"):
        return _res("HARD_DENY", "deny", ["hard_rule", "workspace_escape_or_reparse"],
                    "路径越出当前授信工程根目录或命中符号链接/目录重解析点，禁止访问或写入。")

    if workspace_path is not None and tool_name in hooks.WRITE_TOOL_NAMES:
        for w_cand in path_candidates:
            if _at._is_in_workspace_git_persistence_target(workspace_path, str(w_cand)):
                return _res("HARD_DENY", "deny", ["hook", "host_exec_persistence_immutable"],
                            f"确定性科研钩子拦截（host_exec_persistence_immutable）：禁止写入工程内 Git/commondir 仓库目录 `{w_cand}`。")

    # The context supplies approved hashes separately. Never read them from model/tool arguments.
    review = {}
    if (reviewed_digests and tool_name=="sciauto_run_python" and consent_source=="human_named"
            and tool_name in named_targets and norm_args.get("checkpoint_id")):
        from workbench.reviewed_tables import ReviewedTables
        review["reviewed_tables"] = ReviewedTables(reviewed_digests)
    pre_hook = hooks.run_pre_tool_hooks(workspace_path, tool_name, norm_args, **review)
    if not pre_hook["allowed"]:
        return _res("HARD_DENY", "deny", ["hook", pre_hook.get("guard") or "pre_hook"], pre_hook["reason"])

    sub_mut_guard, sub_mut_reason = _check_subprocess_protected_mutation(tool_name, norm_args, workspace_path)
    if sub_mut_guard is not None:
        return _res("HARD_DENY", "deny", ["hook", sub_mut_guard], sub_mut_reason)

    if _is_forbidden_batch_scancel(tool_name, norm_args, allowed_job_ids=allowed_slurm_job_ids, workspace_path=workspace_path, **review):
        return _res("HARD_DENY", "deny", ["hard_rule", "wildcard_job_kill"],
                    "绝对安全底线拦截：禁止跨会话批量或越权取消集群作业（仅允许取消本会话已登记归属的单个数字 Job ID）。", rev=False)

    if tool_name in hooks.SUBPROCESS_TOOL_NAMES or tool_name == "sciauto_slurm_job":
        pre_src_low = _collect_subprocess_source_text(norm_args, workspace_path=workspace_path, tool_name=tool_name, **review).casefold()
        if hooks._mentions_host_vault(pre_src_low):
            return _res("HARD_DENY", "deny", ["host_vault_immutable"],
                        "绝对安全底线拦截：严禁任何子进程或脚本访问或修改宿主安全保险库（`.sciauto_blind_vault`）。", rev=False)
    else:
        pre_src_low = ""

    ledger = provenance.ProvenanceLedger(workspace_path) if workspace_path is not None else None
    active_blind_locks = ledger.list_blind_locks() if ledger is not None else []
    norm_blind_locks = [_at._d145_fold(r) for r in active_blind_locks]
    if ledger is not None:
        ws_root_res = Path(hooks._strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
        for cand in path_candidates:
            raw_c = str(cand or "")
            posix_norm = os.path.normpath(raw_c.replace("\\", "/")).replace("\\", "/").lstrip("/")
            cand_nfc = _at._d145_fold(posix_norm) if posix_norm not in ("", ".") else ""
            res_blind_hit = False
            if norm_blind_locks:
                try:
                    p_c = Path(hooks._strip_win32_extended_prefix(raw_c))
                    res_c = Path(hooks._strip_win32_extended_prefix(str((p_c if p_c.is_absolute() else (ws_root_res / p_c)).resolve())))
                    rel_u = hooks._rel_under_root_ci_safe(res_c, ws_root_res)
                    if rel_u:
                        res_blind_hit = _at._is_blind_locked_nfc_nfd("/".join(rel_u), active_blind_locks)
                except (OSError, ValueError):
                    res_blind_hit = True
            if (ledger.is_blind_locked(cand) or _at._is_blind_locked_nfc_nfd(raw_c, active_blind_locks)
                    or (bool(cand_nfc) and provenance._is_rel_covered_by_rules(cand_nfc, norm_blind_locks))
                    or res_blind_hit or hooks._aliases_protected_inode(cand, workspace_path, only_blind=True) == "blind_data_locked"):
                return _res("HARD_DENY", "deny", ["blind_lock", cand],
                            f"盲法保护锁拦截：路径 `{cand}` 在统计分析方案冻结揭盲前禁止智能体读取或访问。")
        if active_blind_locks and (tool_name in hooks.SUBPROCESS_TOOL_NAMES or tool_name == "sciauto_slurm_job"):
            src_low = _at._d145_fold(pre_src_low)
            if _invokes_git_or_blind_store(tool_name, norm_args, src_low):
                return _res("HARD_DENY", "deny", ["blind_lock_git_or_vault"],
                            "盲法保护锁拦截：存在未揭盲保留集期间禁止运行 git 或访问历史对象库/宿主保管库，防止通过 git log/show/checkout 泄露或回写盲法数据。")
            for locked_rel in active_blind_locks:
                l_pos = _at._d145_fold(locked_rel).rstrip("/")
                l_win = l_pos.replace("/", "\\")
                if (l_pos and l_pos in src_low) or (l_win and l_win in src_low):
                    return _res("HARD_DENY", "deny", ["blind_lock_subprocess", locked_rel],
                                f"盲法保护锁拦截：子进程或脚本代码引用了未揭盲锁定路径 `{locked_rel}`，禁止执行。")

    if static_mode == "deny":
        return _res("STATIC_DENY", "deny", ["static_policy"], f"会话静态策略已禁用工具 `{tool_name}`。")

    if tool_name in READ_ONLY_SAFE_TOOLS and static_mode in ("project", "allow"):
        return _res("OWNERSHIP_ALLOW", "allow", ["readonly_safe"], "受控只读操作（未触及盲法锁）自动放行。")

    if not target_out_of_ws and ledger is not None and rel_target and tool_name in ("sciauto_write_file", "sciauto_edit_file"):
        if ledger.is_session_owned(rel_target, set(active_run_ids or ())):
            return _res("OWNERSHIP_ALLOW", "allow", ["ownership", "session_created"],
                        f"路径 `{rel_target}` 经转录实证为当前会话新建文件，免打扰自动放行。")

    if tool_name == "sciauto_slurm_job" and norm_args.get("action") == "cancel":
        return _res("NAMED_CONSENT_ASK", "ask", ["session_job_cancel"],
                    "取消本会话登记的 Slurm 作业需要针对本次作业号的单次审批", rev=False)

    reversible = tool_name not in ("sciauto_slurm_job", "report")
    qualified_target = f"{tool_name}:{rel_target}" if rel_target else tool_name
    target_key = rel_target if (tool_name in FILE_SCOPED_CONSENT_TOOLS and rel_target) else tool_name
    subprocess_blind_gate = bool(active_blind_locks and (tool_name in hooks.SUBPROCESS_TOOL_NAMES or tool_name == "sciauto_slurm_job"))
    named_set = set(named_targets or ())
    matched_named_consent = (
        qualified_target in named_set
        or (tool_name in FILE_SCOPED_CONSENT_TOOLS and bool(rel_target) and rel_target in named_set)
        or (not rel_target and tool_name in named_set)
    )
    if consent_source == "human_named" and not peer_rejected and matched_named_consent:
        return _res("NAMED_CONSENT_ALLOW", "allow", ["human_named_consent"],
                    f"已获用户点名授权操作 `{qualified_target}`。", rev=reversible, peer=False)

    if static_mode == "allow" and not subprocess_blind_gate:
        return _res("STATIC_ALLOW", "allow", ["static_policy"], "会话静态允许策略放行。", rev=reversible)

    is_container_sciauto_csv = (
        tool_name == "terminal" and isinstance(norm_args.get("argv"), (list, tuple)) and len(norm_args["argv"]) >= 1
        and str(norm_args["argv"][0]).strip() == "sciauto-csv" and not norm_args.get("command") and not norm_args.get("cmd")
    )
    host_or_external_requires_consent = (not is_container_sciauto_csv) and (
        (tool_name in hooks.SUBPROCESS_TOOL_NAMES and tool_name not in CONTAINER_ONLY_SUBPROCESS_TOOLS)
        or (tool_name not in SAFE_PROJECT_DEFAULT_TOOLS)
    )
    preexisting_unowned_write = bool(target_out_of_ws and tool_name in ("sciauto_write_file", "sciauto_edit_file", "sciauto_compile_manuscript"))
    if workspace_path is not None and not preexisting_unowned_write:
        active_set = set(active_run_ids or ())
        if rel_target and tool_name in ("sciauto_write_file", "sciauto_edit_file"):
            try:
                root_p = Path(hooks._strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
                cand_disk = root_p / rel_target
                if os.path.lexists(cand_disk) or (os.name == "nt" and os.path.lexists(hooks._nt_win32_equiv_path(cand_disk))):
                    preexisting_unowned_write = True
            except OSError:
                preexisting_unowned_write = True
        elif tool_name == "sciauto_compile_manuscript":
            try:
                root_p = Path(hooks._strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
                c_kind = str(norm_args.get("kind") or "tex").strip().lower()
                c_rel = rel_target or f"main.{c_kind}"
                p_rel = Path(c_rel).with_suffix(".pdf").as_posix()
                has_src = isinstance(norm_args.get("source"), str) and bool(norm_args["source"].strip())
                c_disk, p_disk = root_p / c_rel, root_p / p_rel
                c_exists = os.path.lexists(c_disk) or (os.name == "nt" and os.path.lexists(hooks._nt_win32_equiv_path(c_disk)))
                p_exists = os.path.lexists(p_disk) or (os.name == "nt" and os.path.lexists(hooks._nt_win32_equiv_path(p_disk)))
                if has_src and c_exists and not (ledger is not None and ledger.is_session_owned(c_rel, active_set)):
                    preexisting_unowned_write = True
                if p_exists and not (ledger is not None and ledger.is_session_owned(p_rel, active_set)):
                    preexisting_unowned_write = True
            except OSError:
                preexisting_unowned_write = True

    if static_mode == "project" and not host_or_external_requires_consent and not preexisting_unowned_write and not subprocess_blind_gate:
        return _res("PROJECT_DEFAULT_ALLOW", "allow", ["project_default"],
                    "工程默认沙箱策略放行（具备检查点可逆保障）。", rev=reversible)

    return _res(
        "NAMED_CONSENT_ASK", "ask", ["named_consent_required"],
        "子智能体或外部消息不具备授权效力，仍需人工点名确认。" if peer_rejected else f"即将修改既有工程资产或执行受控动作 `{target_key}`，请人工核对确认。",
        rev=reversible, reconsiderationNote=str(reconsideration_note or "").strip()[:400],
    )
