"""Command wrapper unwrapping (`env`, `sudo`, `bash -c`) and Slurm/git classification."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import shlex
import unicodedata


def _unwrap_tok_segment(
    toks: list[str],
    depth: int = 0,
    decoded_acc: list[str] | None = None,
    redir_acc: list[str] | None = None,
    *,
    _in_ps_ctx: bool = False,
    write_redir_acc: list[str] | None = None,
    _from_argv: bool = False,
) -> list[list[str]] | None:
    if depth > 6 or not toks:
        return None
    if any(_has_forbidden_control_char(str(t)) for t in toks):
        return None
    cmd0 = str(toks[0])
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", cmd0):
        return None
    if any(t.lower() in ("-join", "-split", "-replace", "-bor", "-band", "-bxor") for t in toks):
        return None
    if any(re.search(r"\{\d", t) for t in toks) and any(t.lower() == "-f" for t in toks):
        return None

    first_stem = _cmd_stem(cmd0)
    if first_stem == "nvidia-smi":
        if any(
            str(a).lower() in ("-f", "--filename")
            or str(a).lower().startswith(("-f=", "--filename="))
            or (str(a).startswith("-") and (":" in str(a) or "=" in str(a)))
            for a in toks[1:]
        ):
            return None
        return [toks]
    if first_stem in _BENIGN_LITERAL_STEMS:
        if any(str(a) == "--" or (str(a).startswith("-") and any(c in str(a) for c in ":=\\/")) for a in toks[1:]):
            return None
        return [toks]

    if first_stem == "git":
        j = 1
        while j < len(toks) and str(toks[j]).startswith("-"):
            if str(toks[j]) not in _ALLOWED_GIT_GLOBAL_FLAGS:
                return None
            j += 1
        if j >= len(toks):
            return None
        subcmd = str(toks[j]).lower()
        if subcmd not in _ALLOWED_GIT_READONLY_SUBCMDS:
            return None
        if subcmd == "branch" and not all(str(x) in ("--show-current", "-a", "-r", "-v", "--list") for x in toks[j + 1 :]):
            return None
        for arg in toks[j + 1 :]:
            a_low = str(arg).lower()
            if a_low in ("-o", "--output", "--ext-diff", "--textconv") or a_low.startswith(("--output=", "-o")):
                return None
        return [toks]

    if first_stem in _PYTHON_STEMS:
        if len(toks) == 2 and toks[1] in ("-V", "--version"):
            return [toks]
        if _from_argv and len(toks) >= 2:
            script_arg = str(toks[1])
            if (
                not script_arg.startswith(("-", "/", "\\"))
                and ":" not in script_arg
                and ".." not in script_arg.replace("\\", "/").split("/")
                and script_arg.lower().endswith(".py")
                and all(
                    ".." not in str(a).replace("\\", "/").split("/")
                    and not any(w in str(a) for w in "*?[\x00")
                    and _classify_subproc_protected_path(str(a), None)
                    not in ("control_plane_immutable", "host_exec_persistence_immutable")
                    for a in toks[1:]
                    if not str(a).startswith("-") or any(c in str(a) for c in "=:/\\")
                )
            ):
                return [toks]
        return None

    if first_stem in (
        "pytest",
        "typst",
        "tectonic",
        "rscript",
        "xelatex",
        "pdflatex",
        "lualatex",
        "latexmk",
        "bibtex",
        "biber",
        "sciauto-csv",
    ):
        for raw_a in toks[1:]:
            sa = str(raw_a)
            sa_low = sa.lower()
            if (
                "\x00" in sa
                or any(w in sa for w in "*?[")
                or sa_low in ("-e", "--expr", "--shell-escape", "-shell-escape", "--enable-write18", "-enable-write18")
                or sa_low.startswith(("-e=", "--expr=", "--import-mode"))
                or ".." in sa.replace("\\", "/").split("/")
            ):
                return None
            check_vals = [sa] if not sa.startswith("-") else ([sa.split("=", 1)[1]] if "=" in sa else [])
            for cv in check_vals:
                if cv and (
                    cv.startswith(("/", "\\"))
                    or (len(cv) >= 2 and cv[1] == ":" and cv[0].isalpha())
                    or _classify_subproc_protected_path(cv, None) is not None
                ):
                    return None
        return [toks]

    if first_stem in _PS_STEMS:
        j = 1
        while j < len(toks):
            tok = str(toks[j])
            if _split_ps_enc_switch(tok)[0]:
                return None
            is_cmd, _ = _split_ps_cmd_switch(tok)
            if is_cmd:
                tail_toks = [str(x) for x in toks[j + 1 :]]
                if not tail_toks or any("#" in x for x in tail_toks):
                    return None
                rest = " ".join(tail_toks).strip()
                if not rest:
                    return None
                if decoded_acc is not None:
                    decoded_acc.append(rest)
                return _expand_shell_segments(
                    rest, depth + 1, decoded_acc, redir_acc, _in_ps_ctx=True, write_redir_acc=write_redir_acc
                )
            if tok.lower() in _ALLOWED_PS_ZERO_ARG_SWITCHES:
                j += 1
                continue
            return None
        return None

    if first_stem in _POSIX_SHELL_STEMS:
        saw_c = False
        j = 1
        cmd_idx = -1
        while j < len(toks):
            tok = str(toks[j])
            if tok == "--":
                return None
            if tok in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file", "-s", "-i"):
                return None
            if tok[:2] in ("-o", "+o", "-O", "+O") or tok.startswith("--"):
                return None
            if len(tok) >= 2 and tok[0] in ("-", "+") and tok[1:].isalnum():
                if "s" in tok[1:] or "i" in tok[1:]:
                    return None
                if tok[0] == "-" and "c" in tok[1:]:
                    saw_c = True
                j += 1
                continue
            if saw_c:
                cmd_idx = j
            break
        if saw_c and 0 <= cmd_idx == len(toks) - 1:
            rest = str(toks[cmd_idx]).strip()
            if not rest:
                return None
            if decoded_acc is not None:
                decoded_acc.append(rest)
            return _expand_shell_segments(rest, depth + 1, decoded_acc, redir_acc, write_redir_acc=write_redir_acc)
        return None

    return None

_OBFUSCATED_SCANCEL_RE = re.compile(
    r"(?:scan[?*\[].*cel"
    r"|s\s*['\"]\s*\+\s*['\"]?cancel"
    r"|sc\s*['\"]\s*\+\s*['\"]?ancel"
    r"|sca\s*['\"]\s*\+\s*['\"]?ncel"
    r"|scan\s*['\"]\s*\+\s*['\"]?cel"
    r"|scanc\s*['\"]\s*\+\s*['\"]?el"
    r"|scance\s*['\"]\s*\+\s*['\"]?l"
    r"|\$\{?\w+\}?\s*(?:ancel|ncel|cel)\b"
    r"|\b(?:s|sc|sca|scan|scanc|scance)\$\{?\w+\}?"
    r"|\\x73\\x63\\x61\\x6e\\x63\\x65\\x6c"
    r"|\b\w+\s*=\s*['\"]?scan(?:['\"\s;|&]|$))",
    re.I,
)


def _is_forbidden_batch_scancel(
    tool_name: str,
    norm_args: dict,
    allowed_job_ids: set[str] | tuple[str, ...] = (),
    workspace_path=None,
    reviewed_tables=None,
) -> bool:
    """Policy-layer scancel verifier (paired with CPython sys.addaudithook + Slurm-host Docker isolation in `agent_tools`)."""
    from workbench import hooks

    allowed_set = {str(j).strip() for j in (allowed_job_ids or ()) if str(j).strip()}
    script_blobs: list[str] = []
    src_blob = _collect_subprocess_source_text(
        norm_args, workspace_path=workspace_path, script_texts_out=script_blobs, tool_name=tool_name, reviewed_tables=reviewed_tables
    )
    if "__SCIAUTO_INVALID_PS_ENC__" in src_blob:
        return True
    has_obfuscated = bool(_OBFUSCATED_SCANCEL_RE.search(src_blob))
    has_scancel_word = "scancel" in src_blob.lower() or has_obfuscated
    if tool_name == "sciauto_slurm_job":
        if str(norm_args.get("action") or "").strip().lower() == "cancel":
            jid = str(norm_args.get("job_id") or "").strip()
            if not jid or not _SCANCEL_JOBID_RE.match(jid) or jid not in allowed_set:
                return True
        return has_scancel_word
    if tool_name in hooks.SUBPROCESS_TOOL_NAMES and tool_name not in ("sciauto_run_command", "terminal", "bash", "shell"):
        return has_scancel_word

    if tool_name not in ("sciauto_run_command", "terminal", "bash", "shell"):
        return False

    if has_obfuscated:
        return True
    if has_scancel_word and any(sym in src_blob for sym in ("$", "`", "%", "?", "*", "[", "eval ", "python", "perl", "ruby", "node")):
        return True

    segments: list[list[str]] = []
    inline_has_scancel = False
    argv_val = norm_args.get("argv")
    if isinstance(argv_val, (list, tuple)) and argv_val:
        if any("scancel" in str(x).lower() for x in argv_val if x):
            inline_has_scancel = True
        unwrapped = _unwrap_tok_segment([str(x) for x in argv_val if str(x).strip()], 0, _from_argv=True)
        if unwrapped is None:
            return True
        segments.extend(unwrapped)
    for key in ("command", "cmd"):
        raw_cmd = norm_args.get(key)
        if isinstance(raw_cmd, (list, tuple)) and raw_cmd:
            if any("scancel" in str(x).lower() for x in raw_cmd if x):
                inline_has_scancel = True
            unwrapped = _unwrap_tok_segment([str(x) for x in raw_cmd if str(x).strip()], 0, _from_argv=True)
            if unwrapped is None:
                return True
            segments.extend(unwrapped)
        elif isinstance(raw_cmd, str) and raw_cmd.strip():
            dec_inline: list[str] = []
            expanded = _expand_shell_segments(raw_cmd, 0, dec_inline)
            if expanded is None:
                return True
            if "scancel" in raw_cmd.lower() or any("scancel" in d.lower() for d in dec_inline):
                inline_has_scancel = True
            segments.extend(expanded)

    if inline_has_scancel and not any("scancel" in t.lower() for seg in segments for t in seg):
        return True

    for sb in script_blobs:
        if "scancel" in sb.lower() or _OBFUSCATED_SCANCEL_RE.search(sb):
            exp_sb = _expand_shell_segments(sb, 0)
            if exp_sb is None or not any("scancel" in t.lower() for seg in exp_sb for t in seg):
                return True
            segments.extend(exp_sb)

    saw_scancel_seg = False
    for toks in segments:
        if not any("scancel" in tok.lower() for tok in toks):
            continue
        first_base = toks[0].lower().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
        if first_base not in ("scancel", "scancel.exe"):
            return True
        saw_scancel_seg = True
        tail = toks[1:]
        if not tail:
            return True
        for arg in tail:
            if not _SCANCEL_JOBID_RE.match(arg) or arg not in allowed_set:
                return True
    if has_scancel_word and not saw_scancel_seg:
        return True
    return False


_SCRIPT_EXTS = (".py", ".r", ".sh", ".bash", ".ps1", ".cmd", ".bat")


def _invokes_git_or_blind_store(tool_name: str, norm_args: dict, src_low: str) -> bool:
    if any(tok in src_low for tok in (".sciauto_blind_vault", "sciauto_blind_vault_dir", "/.git/", "\\.git\\")):
        return True
    if re.search(r"(?:^|[\s\"'`/\\;|&()])\.git(?:$|[/\\\"\'\`\s;|&()])", src_low):
        return True
    if re.search(r"(?:^|[\s\"'`/\\;|&()])git(?:\.exe)?(?:$|[\s\"'` ;|&()])", src_low):
        return True
    if tool_name in ("sciauto_run_command", "terminal", "bash", "shell"):
        argv_val = norm_args.get("argv")
        if isinstance(argv_val, (list, tuple)) and argv_val:
            for tok in argv_val:
                base = str(tok or "").strip("'\"` ").lower().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
                if base in ("git", "git.exe", ".git"):
                    return True
        for key in ("command", "cmd"):
            raw_cmd = norm_args.get(key)
            if isinstance(raw_cmd, str) and raw_cmd.strip():
                expanded = _expand_shell_segments(raw_cmd, 0) or []
                for seg in expanded:
                    for tok in seg:
                        base = tok.strip("'\"` ").lower().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
                        if base in ("git", "git.exe", ".git"):
                            return True
    return False


_UNRESOLVED_MUT_SENTINEL = "__SCIAUTO_DYNAMIC_OR_OVERLONG_MUT__"
_SLURM_JOB_SCHEMA_KEYS = frozenset({"action", "remote_workdir", "target_node", "allowed_prefix", "job_name", "gpus", "checkpoint_path", "command", "job_id", "mock_sinfo", "partition", "time_limit"})
_SHELL_MUTATOR_STEMS = frozenset({"rm", "del", "mkdir", "rmdir", "touch", "mv", "move", "cp", "copy", "ln", "mklink", "tee", "dd", "uniq"})
_PY_DYN_EXEC_MODULES = frozenset({"subprocess", "ctypes", "importlib", "builtins", "pty", "_posixsubprocess", "_winapi", "runpy", "imp", "zipimport", "pkgutil", "code", "bdb", "pdb"})
_PY_DYN_EXEC_CALLS = frozenset({
    "eval", "exec", "compile", "__import__", "getattr", "setattr", "delattr", "system", "popen", "run", "Popen",
    "call", "check_call", "check_output", "run_path", "run_module", "startfile", "fork", "forkpty", "posix_spawn",
    "posix_spawnp", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
    "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe",
})
_PY_SELF_MUTATE_METHODS = frozenset({"write_text", "write_bytes", "touch", "unlink", "mkdir", "rmdir", "chmod", "lchmod", "rename", "replace", "symlink_to", "hardlink_to"})
_PY_EXPORT_ARG0_METHODS = frozenset({"to_csv", "to_parquet", "to_excel", "to_json", "to_feather", "to_hdf", "to_pickle", "to_orc", "to_stata", "savefig", "savetxt", "savez", "savez_compressed"})
_PY_SINGLE_TARGET_FUNCS = frozenset({"remove", "unlink", "rmdir", "removedirs", "mkdir", "makedirs", "chmod", "chown", "truncate", "utime", "rmtree", "connect"})
_PY_BOTH_TARGET_FUNCS = frozenset({"rename", "replace", "renames", "move", "link", "symlink"})
_PY_DEST_ARG1_FUNCS = frozenset({"copy", "copy2", "copyfile", "copytree"})
_R_MUTATE_CALL_RE = re.compile(
    r"(?:\b(?:write\.csv2?|write\.table|saveRDS|save|fwrite|writeLines|write|sink|dput|qsave"
    r"|write_(?:csv2?|tsv|delim|rds|lines|file|parquet|feather|xlsx)"
    r"|file\.(?:remove|rename|copy|create|append|symlink|link)"
    r"|file_(?:delete|move|copy|create)|dir[._](?:create|delete)|link_create|unlink|ggsave|dbConnect)\s*\()",
    re.I,
)
_FALLBACK_MUTATION_RE = re.compile(
    r"(?:\brm\b|\bdel\b|\bmv\b|\bmove\b|\bcp\b|\bcopy\b|\btee\b|\bdd\b|\bln\b|\bmklink\b|\btouch\b|\bmkdir\b|\brmdir\b"
    r"|createjunction|set-content\b|out-file\b|add-content\b|remove-item\b|copy-item\b|move-item\b|rename-item\b"
    r"|write_text\s*\(|write_bytes\s*\(|writelines\s*\(|write[._]csv2?\s*\(|write\.table\s*\(|saverds\s*\(|fwrite\s*\("
    r"|\.to_(?:csv|parquet|excel|json|feather|hdf|pickle|orc|stata)\s*\("
    r"|savetxt\s*\(|savez\s*\(|np\.save\s*\(|torch\.save\s*\(|pickle\.dump\s*\(|json\.dump\s*\("
    r"|os\.(?:replace|rename|renames|remove|unlink|rmdir|removedirs|link|symlink|chmod|truncate|open)\s*\(|shutil\."
    r"|\.(?:unlink|rename|replace|touch|mkdir|rmdir|chmod|symlink_to|hardlink_to)\s*\("
    r"|file[._](?:remove|delete|rename|move|copy|create|append|symlink|link)\s*\(|dir[._]create\s*\(|unlink\s*\("
    r"|sqlite3\b|open\s*\([^)]*(?:,\s*['\"](?:[wax+]|[rwa]b?\+)|mode\s*=\s*['\"](?:[wax+]|[rwa]b?\+)))",
    re.I,
)


def _is_safe_remote_slurm_command(v_ps) -> bool:
    if not isinstance(v_ps, str):
        return False
    raw = v_ps.strip()
    if not raw or _has_forbidden_control_char(raw) or _reject_shell_metaprogramming(raw):
        return False
    clauses = _split_shell_clauses_with_pipe_meta(raw)
    if clauses is None or len(clauses) != 1 or clauses[0][1]:
        return False
    clean_s, r_triples = _extract_redirs_and_clean_cmd(clauses[0][0])
    if clean_s is None or r_triples:
        return False
    try:
        toks = shlex.split(clean_s, posix=True)
    except ValueError:
        return False
    if not toks or not re.fullmatch(r"[A-Za-z0-9_.-]+", toks[0]):
        return False
    stem = _cmd_stem(toks[0])
    if stem in ("sinfo", "squeue", "sacct"):
        return not any(a.startswith("-") and (":" in a or "=" in a) for a in toks[1:])
    if stem in _PYTHON_STEMS:
        for arg in toks[1:]:
            if arg in ("-c", "-m", "-") or (arg.startswith("-") and not arg.startswith("--") and ("c" in arg[1:] or "m" in arg[1:])):
                return False
        return True
    return False


_VAULT_SAFE_GLOB_SENTINEL = "__SCIAUTO_VAULT_SAFE_GLOB__"


def _classify_subproc_protected_path(raw_cand: str, workspace_path, *, _depth: int = 0) -> str | None:
    """Fail-closed on `_UNRESOLVED_MUT_SENTINEL`, `_VAULT_SAFE_GLOB_SENTINEL`, globs `*?[`, Win32 device/ADS, or `> 4096` bytes; expands `~` and checks `/workspace`."""
    import posixpath
    from workbench import agent_tools as _at, hooks

    s = str(raw_cand or "").strip()
    if not s:
        return None
    if (
        s in (_UNRESOLVED_MUT_SENTINEL, _VAULT_SAFE_GLOB_SENTINEL)
        or len(s) > 4096
        or "\x00" in s
        or any(w in s for w in "*?[")
        or "__SCIAUTO_INVALID_PS_ENC__" in s
        or s.startswith(("\\\\.\\", "\\\\?\\", "//./", "//?/"))
        or ("=" not in s and hooks._has_win32_device_or_ads_syntax(s))
    ):
        return "control_plane_immutable"
    if "=" in s and hooks._has_win32_device_or_ads_syntax(s.split("=", 1)[0].strip("'\" ")):
        return "control_plane_immutable"
    if s.startswith("~"):
        if s == "~" or not s.startswith(("~/", "~\\")):
            return "host_exec_persistence_immutable"
        tilde_tail = s[2:].replace("\\", "/").strip("/")
        if not tilde_tail:
            return "host_exec_persistence_immutable"
        t_raw = [seg for seg in tilde_tail.split("/") if seg and seg != "."]
        if not t_raw or ".." in t_raw:
            return "host_exec_persistence_immutable"
        t_parts = [unicodedata.normalize("NFC", seg.split(":", 1)[0]).rstrip(". ").casefold() for seg in t_raw]
        if t_parts[0].startswith(".") or ".sciauto" in t_parts or hooks._matches_persistence_rparts(t_parts):
            return "host_exec_persistence_immutable"
        exp_h = os.path.expanduser(s)
        if exp_h.startswith("~"):
            return "host_exec_persistence_immutable"
        s = exp_h
    s_slash = s.replace("\\", "/").strip()
    drv = ""
    if len(s_slash) >= 2 and s_slash[1] == ":" and s_slash[0].isalpha():
        drv = s_slash[:2]
        s_slash = s_slash[2:]
    p_norm = re.sub(r"^/+", "/", posixpath.normpath(s_slash)) if s_slash else ""
    if not drv and p_norm.lower() == "/workspace":
        return "control_plane_immutable"
    if not drv and _depth == 0 and p_norm.lower().startswith("/workspace/"):
        c_hit = _classify_subproc_protected_path(p_norm[11:], workspace_path, _depth=1)
        if c_hit is not None:
            return c_hit
    s_pos = p_norm
    has_leading_slash = p_norm.startswith("/") and not drv
    norm_s = os.path.normpath(s_pos).replace("\\", "/").strip("/")
    if not norm_s or norm_s == "." or norm_s == ".." or norm_s.startswith("../"):
        return "control_plane_immutable"
    raw_segs = [seg for seg in norm_s.split("/") if seg and seg != "."]
    rparts = [unicodedata.normalize("NFC", seg.split(":", 1)[0]).rstrip(". ").casefold() for seg in raw_segs if seg != ".."]
    if rparts:
        if ".sciauto" in rparts:
            return "control_plane_immutable"
        if rparts == [".github"] or hooks._matches_persistence_rparts(rparts):
            return "host_exec_persistence_immutable"
        if rparts == ["data"] or rparts[0] == "raw" or (len(rparts) >= 2 and rparts[0] == "data" and rparts[1] == "raw"):
            return "raw_data_immutable"
    if workspace_path is not None:
        try:
            root = Path(hooks._strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
            base_clean = "/".join(seg.split(":", 1)[0] for seg in raw_segs)
            cand_p = Path(drv + "/" + base_clean) if drv else (Path("/" + base_clean) if has_leading_slash else (root / base_clean))
            res_p = Path(hooks._strip_win32_extended_prefix(str(cand_p.resolve())))
            rel_u = hooks._rel_under_root_ci_safe(res_p, root)
            if rel_u == [] or res_p in root.parents:
                return "control_plane_immutable"
            try:
                home_root = Path(hooks._strip_win32_extended_prefix(str(Path.home().resolve())))
                home_rel = hooks._rel_under_root_ci_safe(res_p, home_root)
                if home_rel == [] or (home_rel and home_rel[0].startswith(".") and not rel_u):
                    return "host_exec_persistence_immutable"
            except OSError:
                pass
            if rel_u:
                rp_u = [unicodedata.normalize("NFC", seg).rstrip(". ").casefold() for seg in rel_u]
                if rp_u[0] == ".sciauto":
                    return "control_plane_immutable"
                if rp_u == [".github"] or hooks._matches_persistence_rparts(rp_u) or _at._is_in_workspace_git_persistence_target(root, "/".join(rel_u)):
                    return "host_exec_persistence_immutable"
                if rp_u == ["data"] or rp_u[0] == "raw" or (len(rp_u) >= 2 and rp_u[0] == "data" and rp_u[1] == "raw"):
                    return "raw_data_immutable"
            if os.path.lexists(cand_p) or (os.name == "nt" and os.path.lexists(hooks._nt_win32_equiv_path(cand_p))):
                alias_g = hooks._aliases_protected_inode(str(cand_p), root)
                if alias_g in ("control_plane_immutable", "host_exec_persistence_immutable", "raw_data_immutable", "blind_data_locked"):
                    return alias_g
        except (OSError, ValueError):
            pass
    if _depth == 0:
        for sep_ch in ("=", ":"):
            if sep_ch in s and not (sep_ch == ":" and len(s) >= 2 and s[1] == ":" and s[0].isalpha()):
                rhs = s.split(sep_ch, 1)[1].strip("'\" ")
                if rhs and rhs != s:
                    sub_hit = _classify_subproc_protected_path(rhs, workspace_path, _depth=1)
                    if sub_hit is not None:
                        return sub_hit
    return None


def _extract_py_import_cands(tree, cur_rel_dir: str = "") -> tuple[list[str], bool]:
    import ast

    rels: list[str] = []
    bad_rel = False
    cur_parts = [p for p in str(cur_rel_dir or "").replace("\\", "/").strip("/").split("/") if p and p != "."]
    bases_abs = [""] + (["/".join(cur_parts)] if cur_parts else [])

    def _emit(base_dir: str, dotted: str) -> None:
        parts = [seg for seg in dotted.strip(".").split(".") if seg]
        if not parts:
            return
        for idx_p in range(1, len(parts) + 1):
            p_s = "/".join(parts[:idx_p])
            pref = f"{base_dir}/{p_s}" if base_dir else p_s
            rels.extend((f"{pref}.py", f"{pref}/__init__.py", f"{pref}/__main__.py"))

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for al in node.names:
                for b_dir in bases_abs:
                    _emit(b_dir, al.name)
        elif isinstance(node, ast.ImportFrom):
            lvl = int(node.level or 0)
            if lvl > 0:
                up = lvl - 1
                if up > len(cur_parts):
                    bad_rel = True
                    continue
                target_bases = ["/".join(cur_parts[: len(cur_parts) - up])]
            else:
                target_bases = bases_abs
            for b_dir in target_bases:
                if node.module:
                    _emit(b_dir, node.module)
                    mod_prefix = f"{b_dir}/{node.module.replace('.', '/')}" if b_dir else node.module.replace(".", "/")
                else:
                    mod_prefix = b_dir
                    if mod_prefix:
                        rels.append(f"{mod_prefix}/__init__.py")
                for al in node.names:
                    if al.name == "*":
                        if mod_prefix:
                            rels.append(f"{mod_prefix}/__init__.py")
                    else:
                        sub_p = f"{mod_prefix}/{al.name}" if mod_prefix else al.name
                        rels.extend((f"{sub_p}.py", f"{sub_p}/__init__.py", f"{sub_p}/__main__.py"))
    return list(dict.fromkeys(rels)), bad_rel


