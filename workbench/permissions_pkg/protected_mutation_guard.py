"""Collect subprocess file references, then check read and write policy in order."""
from __future__ import annotations

import os
from pathlib import Path
import re


_GUARD_COMMANDS = ("command", "cmd", "argv")
_GUARD_NULL = ("/dev/null", "nul")
_GUARD_MAX_BYTES = 1024 * 1024
_GUARD_WRAPPERS = frozenset({"env", "nice", "nohup", "time", "timeout", "stdbuf", "command"})
_GUARD_ENV = frozenset({
    "PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "LD_PRELOAD", "LD_LIBRARY_PATH",
    "DYLD_INSERT_LIBRARIES", "BASH_ENV", "ENV", "CDPATH", "R_PROFILE", "R_PROFILE_USER",
    "R_ENVIRON", "R_ENVIRON_USER",
})
_GUARD_FLAGS = {
    "env": ("-i", "-0", "--ignore-environment", "--null"),
    "time": ("-p", "-v", "--portability", "--verbose"),
    "timeout": ("--preserve-status", "--foreground", "-v"),
    "command": ("-p",),
}
_GUARD_PAIRED = {"env": ("-u",), "nice": ("-n",), "stdbuf": ("-i", "-o", "-e"), "timeout": ("-k", "-s")}
_GUARD_R_FLAGS = ("--vanilla", "--no-save", "--no-restore", "--slave", "--no-echo", "-q", "--quiet", "--silent")


class _GuardScan:
    """A single request owns the growing script queue and ordered candidates."""

    def __init__(self):
        self.root: Path | None = None
        self.reads: list[str] = []
        self.writes: list[str] = []
        self.references: list[str] = []
        self.blocks: list[tuple[str, str, str]] = []
        self.inspected: set[tuple[Path, str]] = set()
        self.drained: set[str] = set()


def _guard_unknown(scan):
    scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
    scan.reads.append(_UNRESOLVED_MUT_SENTINEL)


def _guard_raw(scan, raw):
    if not (_FALLBACK_MUTATION_RE.search(raw) or re.search(r"(?:>>?|--inplace|-i\b)", raw)):
        return
    scan.writes.extend(re.findall(r"""['"]([^'"\r\n]{1,4096})['"]""", raw))
    for token in raw.split():
        target = _REDIR_PREFIX_RE.sub("", token.strip("'\"`")).strip("'\"`;,")
        if target:
            scan.writes.append(target)


def _guard_redirects(scan, redirects):
    for op, path, raw in redirects:
        scan.reads.extend((path, raw))
        if op in (">", ">>", ">|", "&>", "&>>", "<>", ">&") and path.lower() not in _GUARD_NULL:
            scan.writes.extend((path, raw))


def _guard_clauses(scan, raw):
    segments = []
    for clause in re.split(r"(?:\|\||&&|[;\r\n|])", raw):
        clause = clause.strip()
        if not clause:
            continue
        cleaned, redirects = _extract_redirs_and_clean_cmd(clause)
        if cleaned is not None:
            _guard_redirects(scan, redirects)
            clause = cleaned
        try:
            tokens = _shell_split_preserve_win_backslash(clause)
        except ValueError:
            scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
            continue
        if tokens:
            segments.append(_posix_unescape_non_win_toks(clause, tokens))
    return segments


def _guard_raw_reads(scan, paths):
    scan.reads.extend(r for r in paths if r and str(r).lower() not in _GUARD_NULL)


def _guard_shell_input(scan, value, decoded, reads, writes):
    if isinstance(value, (list, tuple)) and value:
        tokens = [str(x) for x in value if str(x).strip()]
        if not tokens:
            return []
        raw = " ".join(tokens)
        expanded = _unwrap_tok_segment(tokens, 0, decoded, reads, write_redir_acc=writes, _from_argv=True)
    elif _guard_text(value):
        tokens = None
        raw = value
        expanded = _expand_shell_segments(raw, 0, decoded, reads, write_redir_acc=writes)
    else:
        return []
    if expanded is None:
        scan.reads.append(_UNRESOLVED_MUT_SENTINEL)
        expanded = [tokens] if tokens else _guard_clauses(scan, raw)
    _guard_raw(scan, raw)
    return expanded


def _guard_commands(scan, tool, args):
    reads, writes, decoded, segments = [], [], [], []
    if tool in ("sciauto_run_command", "terminal", "bash", "shell"):
        for key in _GUARD_COMMANDS:
            segments.extend(_guard_shell_input(scan, args.get(key), decoded, reads, writes))
        for raw in decoded:
            _guard_raw(scan, raw)
        scan.writes.extend(writes)
        _guard_raw_reads(scan, reads)
    elif tool == "sciauto_slurm_job":
        raw = args.get("command")
        if _guard_text(raw):
            scan.references.extend(raw.split())
            expanded = _expand_shell_segments(raw, 0, redir_acc=reads, write_redir_acc=writes)
            if expanded is None:
                scan.reads.append(_UNRESOLVED_MUT_SENTINEL)
                return _guard_clauses(scan, raw)
            segments.extend(expanded)
            scan.writes.extend(writes)
            scan.reads.extend(reads)
    return segments


def _guard_text(value):
    return isinstance(value, str) and value.strip()


def _guard_cells(scan, cells):
    if not isinstance(cells, (list, tuple)):
        return
    for cell in cells:
        if _guard_text(cell):
            scan.blocks.append(("py", cell, ""))
        elif isinstance(cell, dict):
            for key in ("code", "source"):
                text = cell.get(key)
                if _guard_text(text):
                    scan.blocks.append(("py", text, ""))
                elif isinstance(text, (list, tuple)):
                    scan.blocks.append(("py", "".join(map(str, text)), ""))


def _guard_sources(scan, tool, args):
    for key in _GUARD_COMMANDS:
        value = args.get(key)
        if isinstance(value, str):
            scan.references.extend(value.split())
        elif isinstance(value, (list, tuple)):
            scan.references.extend(str(x) for x in value if x)
    kind = "r" if tool == "sciauto_run_r" else "py"
    keys = ("code", "script") if tool == "sciauto_compile_manuscript" else ("code", "script", "source")
    for key in keys:
        value = args.get(key)
        if _guard_text(value):
            scan.blocks.append((kind, value, ""))
    _guard_cells(scan, args.get("cells"))


def _guard_resolve(path):
    from workbench import hooks

    return Path(hooks._strip_win32_extended_prefix(str(path.resolve())))


def _guard_script_path(root, ref, base):
    from workbench import hooks
    from workbench.event_log import is_reparse_or_link

    if root is None:
        return None
    name = str(ref).strip("'\"`()[]{};,")
    if not name or any(c in name for c in '<>"|?*\n\r\x00'):
        return None
    path = root / name
    if not os.path.lexists(path) and base:
        path = root / base / name
    if not os.path.lexists(path) or is_reparse_or_link(path):
        return None
    path = _guard_resolve(path)
    relative = hooks._rel_under_root_ci_safe(path, root)
    return (path, relative) if relative else None


def _guard_script_kind(path):
    suffix = path.suffix.lower()
    if suffix in (".py", ".pyw", ".pyx"):
        return "py", None
    if suffix in (".r", ".rmd"):
        return "r", None
    if suffix in _SHELL_SCRIPT_SUFFIXES:
        return "sh", None
    if path.stat().st_size > _GUARD_MAX_BYTES:
        return "", None
    text = path.read_text(encoding="utf-8", errors="replace")
    header = text.splitlines()[0].lower() if text else ""
    if not header.startswith("#!"):
        return "", None
    return ("py" if "python" in header else "r" if "rscript" in header else "sh"), text


def _guard_archive(path):
    if path.stat().st_size < 4:
        return False
    with path.open("rb") as source:
        return source.read(4) == b"PK\x03\x04"


def _guard_load(scan, path, relative, kind):
    if kind == "py" and _guard_archive(path):
        return _guard_unknown(scan)
    kind, text = (kind, None) if kind else _guard_script_kind(path)
    if not kind or (path, kind) in scan.inspected:
        return
    scan.inspected.add((path, kind))
    if len(scan.inspected) > _MAX_INSPECTED_SCRIPTS or path.stat().st_size > _GUARD_MAX_BYTES:
        scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
        return
    if text is None:
        text = path.read_text(encoding="utf-8", errors="replace")
    scan.reads.append("/".join(relative))
    scan.blocks.append((kind, text, "/".join(relative[:-1])))


def _guard_enqueue(scan, ref, kind="", base="", *, required=False):
    try:
        match = _guard_script_path(scan.root, ref, base)
        if match:
            path, relative = match
            if path.is_dir() and kind == "py":
                return _guard_enqueue(scan, "/".join((*relative, "__main__.py")), "py", required=True)
            if path.is_file():
                return _guard_load(scan, path, relative, kind)
    except OSError:
        pass
    if required:
        scan.writes.append(_UNRESOLVED_MUT_SENTINEL)


def _guard_module(scan, module, base):
    parts = [seg for seg in str(module).strip(".").split(".") if seg]
    if not parts:
        scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
    for i in range(1, len(parts) + 1):
        prefix = "/".join(parts[:i])
        for suffix in (".py", "/__init__.py", "/__main__.py"):
            _guard_enqueue(scan, prefix + suffix, "py", base)


def _guard_drain(scan):
    for ref in scan.references:
        name = str(ref)
        if not name or name in scan.drained or (name.startswith("-") and "/" not in name and "\\" not in name):
            continue
        scan.drained.add(name)
        if len(scan.drained) > 64:
            scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
            return
        _guard_enqueue(scan, name)


def _guard_flag_size(stem, arg):
    if arg in _GUARD_FLAGS.get(stem, ()):
        return 1
    if arg in _GUARD_PAIRED.get(stem, ()):
        return 2
    if stem == "env" and arg.startswith("--unset="):
        return 1
    if stem == "nice" and re.fullmatch(r"-(?:n)?-?\d+", arg):
        return 1
    if stem == "stdbuf" and arg.startswith(("-i", "-o", "-e", "--input=", "--output=", "--error=")):
        return 1
    return 0


def _guard_wrapper(stem, args):
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            i += 1
            break
        if arg.startswith("-"):
            width = _guard_flag_size(stem, arg)
            if not width or i + width > len(args):
                return None
            i += width
        elif stem == "env" and "=" in arg:
            if arg.split("=", 1)[0].upper() in _GUARD_ENV:
                return None
            i += 1
        else:
            break
    return _guard_wrapper_tail(stem, args[i:])


def _guard_wrapper_tail(stem, args):
    if stem != "timeout":
        return args
    if not args or args[0].startswith("-"):
        return None
    return args[1:]


def _guard_args(scan, args, mutating):
    after_dash = False
    for arg in args:
        if any(c in arg for c in "*?["):
            scan.reads.append(_UNRESOLVED_MUT_SENTINEL)
            if mutating:
                scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
            continue
        if not arg.startswith("-"):
            scan.reads.append(arg)
        if not mutating:
            continue
        if arg == "--":
            after_dash = True
        elif _guard_target(arg, after_dash):
            scan.writes.append(arg)


def _guard_target(arg, after_dash):
    return after_dash or not arg.startswith("-") or any(c in arg for c in ":=\\/")


def _guard_python_target(scan, args, base):
    arg = args[0]
    option = re.match(r"^-[iIbBdEsvVquxO]*([cm])(.*)$", arg, re.S)
    if option:
        value = option[2] or (args[1] if len(args) > 1 else "")
        if not value:
            _guard_unknown(scan)
        elif option[1] == "c":
            scan.blocks.append(("py", value, base))
        else:
            _guard_module(scan, value, base)
    elif arg == "--":
        if len(args) > 1:
            _guard_enqueue(scan, args[1], "py", base, required=True)
        else:
            scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
    elif arg.startswith("-"):
        _guard_unknown(scan)
    else:
        _guard_enqueue(scan, arg, "py", base)


def _guard_python_args(scan, args, base):
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2
            if i > len(args):
                _guard_unknown(scan)
        elif arg.startswith(("-W", "-X", "--check-hash-based-pycs=")):
            i += 1
        elif arg in ("-V", "--version", "-h", "--help"):
            return
        elif re.fullmatch(r"-[iIbBdEsvVquxO]+", arg):
            i += 1
        else:
            return _guard_python_target(scan, args[i:], base)


def _guard_r_arg(scan, arg, base):
    if arg.startswith("-e") and len(arg) > 2:
        scan.blocks.append(("r", arg[2:], base))
    elif arg.startswith("--file="):
        _guard_enqueue(scan, arg.split("=", 1)[1], "r", base)
    elif arg in _GUARD_R_FLAGS:
        pass
    elif arg.startswith("-"):
        _guard_unknown(scan)
        return False
    else:
        _guard_enqueue(scan, arg, "r", base)
    return True


def _guard_r_args(scan, args, base):
    it = iter(args)
    for arg in it:
        if arg == "--args":
            break
        if arg in ("-e", "--expr"):
            value = next(it, None)
            if value is None:
                _guard_unknown(scan)
                break
            scan.blocks.append(("r", value, base))
        elif not _guard_r_arg(scan, arg, base):
            break


def _guard_command_flag(arg):
    return arg in ("-c", "/c", "-Command") or (arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:])


def _guard_shell_args(scan, args, base):
    it = iter(args)
    for arg in it:
        if arg in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file"):
            next(it, None)
            continue
        # The first command flag separates the option prefix from the entire body.
        inline = re.match(r"^-[a-zA-Z]*?c(.+)$", arg, re.S) if arg.lower() != "-command" else None
        if inline:
            scan.blocks.append(("sh", inline[1], base))
            break
        if _guard_command_flag(arg):
            value = next(it, None)
            if value is not None:
                scan.blocks.append(("sh", value, base))
                break
        if not arg.startswith("-"):
            _guard_enqueue(scan, arg, "sh", base)
            break


def _guard_segment(scan, segment, base="", depth=0):
    if not segment or depth > 6:
        return
    args = [str(x) for x in segment[1:]]
    scan.references.extend(args)
    stem = _cmd_stem(segment[0])
    if stem in ("xargs", "find", "parallel", "eval", "exec"):
        return _guard_unknown(scan)
    if stem in _GUARD_WRAPPERS:
        nested = _guard_wrapper(stem, args)
        if nested is None:
            return _guard_unknown(scan)
        return _guard_segment(scan, nested, base, depth + 1)
    _guard_args(scan, args, stem in _SHELL_MUTATOR_STEMS)
    if stem in _PYTHON_STEMS:
        _guard_python_args(scan, args, base)
    elif stem in ("r", "rscript"):
        _guard_r_args(scan, args, base)
    elif stem in _SHELL_OR_INTERP_STEMS:
        _guard_shell_args(scan, args, base)


def _guard_shell_block(scan, text, base, *, magic=False):
    writes, reads, decoded = [], [], []
    if magic:
        segments = _expand_shell_segments(text, 0, redir_acc=reads, write_redir_acc=writes) if text else []
    else:
        segments = _expand_shell_segments(text, 0, decoded, reads, write_redir_acc=writes)
    if segments is None:
        _guard_unknown(scan)
        segments = _guard_clauses(scan, text)
    else:
        scan.writes.extend(writes)
        _guard_raw_reads(scan, reads)
    for segment in segments:
        _guard_segment(scan, segment, base)
    _guard_raw(scan, text)
    for raw in decoded:
        _guard_raw(scan, raw)


def _guard_file_magic(scan, args):
    targets = [a for a in args if a not in ("-a", "--append")]
    if len(targets) == 1 and not targets[0].startswith("-"):
        scan.writes.append(targets[0])
    else:
        _guard_unknown(scan)


def _guard_cell_magic(scan, header, lines, base):
    if any(c in header for c in "${}`*?["):
        return _guard_unknown(scan)
    try:
        parts = _posix_unescape_non_win_toks(header, _shell_split_preserve_win_backslash(header))
    except ValueError:
        return _guard_unknown(scan)
    kind = parts[0].lower() if parts else ""
    if kind in ("writefile", "file"):
        _guard_file_magic(scan, parts[1:])
    elif len(parts) != 1:
        _guard_unknown(scan)
    elif kind in ("bash", "sh", "r"):
        scan.blocks.append(("r" if kind == "r" else "sh", "\n".join(lines), base))
    elif kind in ("python", "python3", "time", "timeit", "capture"):
        return lines
    else:
        _guard_unknown(scan)


def _guard_python_source(scan, text, base):
    cleaned = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("%%"):
            cleaned.extend(_guard_cell_magic(scan, stripped[2:].strip(), lines[i + 1:], base) or ())
            break
        if stripped.startswith("!"):
            _guard_shell_block(scan, stripped.lstrip("!").strip(), base, magic=True)
        elif stripped.startswith("%"):
            if not re.fullmatch(r"%(?:pwd|who|whos|lsmagic|matplotlib(?:\s+inline)?)\s*", stripped):
                _guard_unknown(scan)
        else:
            cleaned.append(line)
    return "\n".join(cleaned)


def _guard_script_block(scan, kind, text, base, tool):
    if kind == "sh":
        return _guard_shell_block(scan, text, base)
    if kind == "r":
        writes, required, reads = _extract_r_mutated_paths(text)
        imports = ()
    else:
        parsed = _extract_python_mutated_paths(
            _guard_python_source(scan, text, base), cur_rel_dir=base, ws_root=scan.root,
            allow_vault_placeholder_glob=(tool != "sciauto_slurm_job"),
        )
        if parsed is None:
            return _guard_unknown(scan)
        writes, imports, required, reads = parsed
    scan.writes.extend(writes)
    scan.reads.extend(reads)
    for path in imports:
        _guard_enqueue(scan, path, kind, base)
    for path in required:
        _guard_enqueue(scan, path, kind, base, required=True)


def _guard_collect(tool, args, workspace_path):
    scan = _GuardScan()
    segments = _guard_commands(scan, tool, args)
    _guard_sources(scan, tool, args)
    if workspace_path is not None:
        try:
            scan.root = _guard_resolve(Path(workspace_path))
        except OSError:
            scan.writes.append(_UNRESOLVED_MUT_SENTINEL)
    for segment in segments:
        _guard_segment(scan, segment)
    _guard_drain(scan)
    # New script references append to this list and are visited in discovery order.
    for kind, text, base in scan.blocks:
        _guard_script_block(scan, kind, text, base, tool)
        _guard_drain(scan)
    return scan


def _guard_read_matches(path, root, locks):
    from workbench import hooks, agent_tools

    relative, _ = _canonicalize_workspace_rel_target(path, root)
    candidate = Path(path) if Path(path).is_absolute() else root / str(path).replace("\\", "/").lstrip("/")
    return (
        (relative and agent_tools._is_blind_locked_nfc_nfd(relative, locks))
        or agent_tools._is_blind_locked_nfc_nfd(path, locks)
        or (os.path.lexists(candidate) and hooks._aliases_protected_inode(str(candidate), root, only_blind=True) == "blind_data_locked")
    )


def _guard_read_reason(raw, root, locks):
    from workbench import hooks

    value = str(raw).strip()
    if raw == _UNRESOLVED_MUT_SENTINEL or any(w in value for w in "*?["):
        return "盲法保护锁拦截：盲法锁定期间禁止子进程或脚本执行未决动态读取或通配符扫描。"
    if "=" not in value and hooks._has_win32_device_or_ads_syntax(value):
        return f"盲法保护锁拦截：子进程或脚本读取路径 `{value[:120]}` 含受限设备或数据流语法。"
    variants = [os.path.expanduser(value) if value.startswith(("~/", "~\\")) else value]
    normalized = re.sub(r"^/+", "/", value.replace("\\", "/"))
    if normalized.lower() == "/workspace":
        return "盲法保护锁拦截：盲法锁定期间禁止直接扫描容器根挂载点 `/workspace`。"
    if normalized.lower().startswith("/workspace/"):
        variants.append(normalized[11:])
    if any(_guard_read_matches(path, root, locks) for path in variants):
        return f"盲法保护锁拦截：子进程或脚本读取路径 `{value[:120]}` 指向未揭盲盲法文件。"


def _guard_reads(scan):
    if scan.root is None or not scan.reads:
        return
    from workbench import provenance

    try:
        locks = provenance.ProvenanceLedger(scan.root).list_blind_locks()
    except Exception:
        locks = ["__err__"]
    if locks:
        for path in dict.fromkeys(scan.reads):
            if path == _VAULT_SAFE_GLOB_SENTINEL:
                continue
            reason = _guard_read_reason(path, scan.root, locks)
            if reason:
                return "blind_data_locked", reason


_GUARD_MESSAGES = {
    "control_plane_immutable": "确定性科研钩子拦截（PermissionError / control_plane_immutable）：禁止子进程或脚本改写控制面路径或执行未决动态操作 `{}`。",
    "host_exec_persistence_immutable": "确定性科研钩子拦截（host_exec_persistence_immutable）：禁止子进程或脚本写入宿主持久化自动执行目标 `{}`。",
    "raw_data_immutable": "确定性科研钩子拦截（raw_data_immutable）：禁止子进程、脚本或 Notebook 修改原始数据保护区 `{}`。",
    "blind_data_locked": "盲法保护锁拦截：子进程写目标 `{}` 指向未揭盲盲法 inode。",
}


def _guard_writes(scan, tool, args, workspace_path):
    staged = args.get("use_docker") is True and tool in ("sciauto_run_python", "sciauto_run_r")
    seen = set()
    for mc in scan.writes:
        if not mc or mc in seen:
            continue
        seen.add(mc)
        if staged and mc == _UNRESOLVED_MUT_SENTINEL:
            continue
        hit = _classify_subproc_protected_path(mc, workspace_path)
        if hit in _GUARD_MESSAGES:
            return hit, _GUARD_MESSAGES[hit].format(mc[:120])
    return None, ""


def _check_subprocess_protected_mutation(
    tool_name: str, norm_args: dict, workspace_path
) -> tuple[str | None, str]:
    from workbench import hooks

    if tool_name not in hooks.SUBPROCESS_TOOL_NAMES and tool_name != "sciauto_slurm_job":
        return None, ""
    scan = _guard_collect(tool_name, norm_args, workspace_path)
    return _guard_reads(scan) or _guard_writes(scan, tool_name, norm_args, workspace_path)


