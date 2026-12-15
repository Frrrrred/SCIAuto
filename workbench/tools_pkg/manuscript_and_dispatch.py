"""Manuscript compilation, subagent/DAG/harness bridges, authority gate, and execute_tool."""
from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
import json
import os
from pathlib import Path
from threading import Lock
import unicodedata
from uuid import NAMESPACE_URL, uuid4, uuid5

from workbench import member_io, research_engine

from .workspace_fs import _tool_edit_file, _tool_list_files, _tool_read_file, _tool_write_file
from .compute_and_http import _tool_literature_read, _tool_literature_search, _tool_notebook_cell, _tool_run_command, _tool_run_python, _tool_run_r


def _manuscript_members(root, main_rel):
    from workbench import hooks, provenance
    from workbench.manuscript_driver import ASSET_SUFFIXES, TEXT_SUFFIXES

    excluded = {main_rel.casefold(), Path(main_rel).with_suffix(".pdf").as_posix().casefold(), "main.pdf"}

    ledger = provenance.ProvenanceLedger(root)
    active_b_locks = ledger.list_blind_locks()
    for entry in root.rglob("*"):
        suf = entry.suffix.lower()
        if ".sciauto" in entry.parts or suf not in TEXT_SUFFIXES + ASSET_SUFFIXES:
            continue
        try:
            rel_parts = entry.relative_to(root).parts
            if any(unicodedata.normalize("NFC", s).casefold().startswith(".git") for s in rel_parts):
                continue
            cur = root
            for seg in rel_parts:
                cur = cur / seg
                _check_not_reparse(cur)
            if not entry.is_file():
                continue
            rel = "/".join(rel_parts)
            if (
                rel.casefold() in excluded
                or hooks._is_raw_protected_rel(rel, root)
                or hooks._is_control_plane_protected_rel(rel, root)
                or ledger.is_blind_locked(rel)
                or _is_blind_locked_nfc_nfd(rel, active_b_locks)
                or hooks._is_host_exec_persistence_rel(rel, root)
                or _is_in_workspace_git_persistence_target(root, rel)
            ):
                continue
            lst = os.lstat(entry)
            if lst.st_nlink > 1:
                continue
        except (OSError, ValueError):
            continue
        yield entry, rel, lst.st_size, suf in TEXT_SUFFIXES


def _collect_manuscript_package(root, main_rel):
    # Leave space for the PDF, SyncTeX and scratch files on the 128 MiB tmpfs.
    max_files, max_bytes, max_text = 64, 64 << 20, 16 << 20
    used = 0
    warnings = []
    files = {}
    for entry, rel, size, is_text in _manuscript_members(root, main_rel):
        if len(files) >= max_files:
            warnings.append(f"附件已达到 {max_files} 个，后续文件未打包")
            break
        if is_text and size > max_text:
            warnings.append(f"{rel} 超过 16 MiB 文本上限，未打包")
            continue
        if used + size > max_bytes:
            warnings.append(f"{rel} 超出附件总量 64 MiB 上限，未打包")
            continue
        try:
            if is_text:
                files[rel] = entry.read_text("utf-8-sig")
            else:
                files[rel] = base64.b64encode(entry.read_bytes()).decode("ascii")
            used += size
        except UnicodeDecodeError:
            warnings.append(f"{rel} 不是有效的 UTF-8 文本，未打包")
        except OSError:
            warnings.append(f"{rel} 无法读取，未打包")
    return {"entry": main_rel, "files": files, "warnings": warnings}


def _typeset_receipt(rpc):
    if (not isinstance(rpc, dict) or type(rpc.get("ok")) is not bool
            or rpc.get("effectUnknown") or rpc.get("effectState") == "effect_unknown"):
        return {"ok": False, "effectState": "effect_unknown", "error": "未收到排版回执，请先核对工程中的 PDF。"}
    status = rpc.get("exitCode", 0)
    if not rpc["ok"] or type(status) is not int or status or rpc.get("error"):
        return {"ok":False,"error":rpc.get("error") or rpc.get("stderr") or "计算沙箱排版失败",
                "log":rpc.get("stdout","")}
    return {"ok":True, "pdf":rpc.get("pdfBase64",""), "log":rpc.get("stdout",""),
            "engine":"sciauto-typesetter-rpc","steps":rpc.get("steps",[])}


def _compile_manuscript_source(ctx, root, rel_posix, kind, source):
    from workbench import container_rpc

    ctx.guard()
    if container_rpc.can_use_project_sandbox(root, is_typeset=True):
        snaps = _guard_blind_placeholders(root)
        try:
            rpc = container_rpc.try_project_sandbox_exec(root, kind=f"typeset_{kind}", path=rel_posix, timeout_sec=90)
        finally:
            _restore_blind_placeholders(snaps)
        return _typeset_receipt(rpc)
    pkg = _collect_manuscript_package(root, rel_posix)
    warnings = pkg.pop("warnings", [])
    ctx.guard()
    result = research_engine.run("compile", {"kind": kind, "source": source, "package": pkg})
    return {**result, "packageWarnings": warnings} if warnings else result


def _compiled_pdf_bytes(result):
    try:
        pdf = base64.b64decode(result.get("pdf") or "", validate=True)
    except (TypeError, ValueError):
        return None
    return pdf if pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF") else None


def _tool_compile_manuscript(ctx, args):
    from workbench import hooks, provenance, manuscript_snapshot

    kind = args["kind"]
    if kind not in ("tex", "typ"):
        raise ValueError("文稿类型必须为 tex 或 typ")
    default_name = f"main.{kind}"
    rel = (args.get("path") or default_name).strip() or default_name
    target, rel_posix = resolve_workspace_path(ctx.project_path, rel)
    if target.suffix.lower() != f".{kind}":
        raise ValueError(f"文稿路径后缀必须与类型一致 (.{kind}): {rel_posix}")
    if (
        hooks._is_raw_protected_rel(rel_posix, ctx.project_path)
        or hooks._is_control_plane_protected_rel(rel_posix, ctx.project_path)
        or hooks._is_host_exec_persistence_rel(rel_posix, ctx.project_path)
        or _is_in_workspace_git_persistence_target(ctx.project_path, rel_posix)
    ):
        raise PermissionError(f"禁止在受保护目录内编译或写回文稿: {rel_posix}")
    root = Path(ctx.project_path).resolve()
    ledger = provenance.ProvenanceLedger(root)
    pdf_cand_rel = target.with_suffix(".pdf").relative_to(root).as_posix()
    active_ms_locks = ledger.list_blind_locks()
    pdf_target_pre = target.with_suffix(".pdf")
    if (
        hooks._is_raw_protected_rel(pdf_cand_rel, ctx.project_path)
        or hooks._is_control_plane_protected_rel(pdf_cand_rel, ctx.project_path)
        or hooks._is_host_exec_persistence_rel(pdf_cand_rel, ctx.project_path)
        or _is_in_workspace_git_persistence_target(ctx.project_path, pdf_cand_rel)
        or (os.path.lexists(target) and os.lstat(target).st_nlink > 1)
        or (os.path.lexists(pdf_target_pre) and os.lstat(pdf_target_pre).st_nlink > 1)
        or hooks._aliases_protected_inode(rel_posix, root) is not None
        or hooks._aliases_protected_inode(pdf_cand_rel, root) is not None
        or ledger.is_blind_locked(rel_posix)
        or _is_blind_locked_nfc_nfd(rel_posix, active_ms_locks)
        or ledger.is_blind_locked(pdf_cand_rel)
        or _is_blind_locked_nfc_nfd(pdf_cand_rel, active_ms_locks)
    ):
        raise PermissionError(f"盲法或保护区拦截：文稿源文件或输出 PDF `{rel_posix}` 处于受保护/锁定或硬链接别名状态")
    raw_source = args.get("source")
    if isinstance(raw_source, str) and raw_source.strip():
        source = raw_source
        should_write_src = True
    elif target.is_file():
        raw_input = target.read_bytes()
        source = raw_input.decode("utf-8-sig")
        should_write_src = False
    else:
        raise ValueError(f"未找到文稿源文件: {rel_posix}")
    # Check blind-lock references (including D145 canonical caseless equivalents `A5b P1`) BEFORE writing `source` to disk!
    src_low_nfc = _d145_fold(source)
    for locked_rel in active_ms_locks:
        l_pos = _d145_fold(locked_rel).rstrip("/")
        if l_pos and (l_pos in src_low_nfc or l_pos.replace("/", "\\") in src_low_nfc):
            raise PermissionError(f"盲法保护锁拦截：文稿内容引用了未揭盲路径 `{locked_rel}`")
    if should_write_src:
        src_existed = target.is_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        _check_not_reparse(target.parent)
        if os.path.lexists(target):
            _check_not_reparse(target)
        before = target.read_bytes() if src_existed else b""
        after = source.encode("utf-8")
        tmp_src = target.with_name(f".sciauto-ms-{uuid4().hex[:8]}.tmp")
        try:
            tmp_src.write_bytes(after)
            tmp_src.replace(target)
        except BaseException:
            tmp_src.unlink(missing_ok=True)
            raise
        _record_file_change(ctx, rel_posix, target, before, after, existed_before=src_existed)
        if not src_existed and ctx.job_id:
            try:
                ledger.record_session_creation(rel_posix, run_id=str(ctx.job_id), sha256=hashlib.sha256(after).hexdigest())
            except (OSError, ValueError, RuntimeError):
                pass
    source_sha = hashlib.sha256(after if should_write_src else raw_input).hexdigest()
    package, bib_sha = manuscript_snapshot.bibliography(root, rel_posix, source)
    output_stamp = manuscript_snapshot.file_stamp(pdf_target_pre)
    result = _compile_manuscript_source(ctx, root, rel_posix, kind, source)
    ctx.guard()
    pdf_bytes = _compiled_pdf_bytes(result) if result.get("ok") else None
    legacy = result.get("engine") == "sciauto-typesetter-rpc" and not result.get("steps")
    status = manuscript_snapshot.publication_status(
        root, rel_posix, source_sha, bib_sha, output_stamp, pdf_bytes if legacy else None)
    if status in {"changed", "stale"}:
        return dict(ok=False, kind=kind, path=rel_posix, pdfPath=None,
                    error="旧版排版容器返回了原有 PDF，无法确认本次输出。" if status=="stale" else
                    "排版期间文稿、参考库或 PDF 已发生变化，请重新核对后再编译。")
    pdf_rel = pdf_cand_rel if status == "published" else None
    if result.get("ok") and not pdf_bytes:
        result = {**result, "ok": False, "pdf": "", "error": "编译器未返回完整的 PDF，请检查排版日志。"}
    if pdf_bytes and pdf_rel is None:
        pdf_target = target.with_suffix(".pdf")
        if pdf_target.exists() or pdf_target.is_symlink():
            _check_not_reparse(pdf_target)
        pdf_existed = pdf_target.is_file()
        before_pdf = pdf_target.read_bytes() if pdf_existed else b""
        tmp_pdf = pdf_target.with_name(f".sciauto-pdf-{uuid4().hex[:8]}.tmp")
        try:
            tmp_pdf.write_bytes(pdf_bytes)
            tmp_pdf.replace(pdf_target)
        except BaseException:
            tmp_pdf.unlink(missing_ok=True)
            raise
        pdf_rel = pdf_target.relative_to(root).as_posix()
        _record_file_change(ctx, pdf_rel, pdf_target, before_pdf, pdf_bytes, existed_before=pdf_existed)
        if not pdf_existed and ctx.job_id:
            try:
                ledger.record_session_creation(pdf_rel, run_id=str(ctx.job_id), sha256=hashlib.sha256(pdf_bytes).hexdigest())
            except (OSError, ValueError, RuntimeError):
                pass
    evidence = dict(sourceSha256=source_sha,bibliographySha256=bib_sha)
    if pdf_bytes:
        evidence["pdfSha256"] = hashlib.sha256(pdf_bytes).hexdigest()
    ctx.manuscripts.append({"kind": kind, "source": source, "package":package, "result": {**result,**evidence}})
    return {
        "ok": bool(result.get("ok")),
        "kind": kind,
        "path": rel_posix,
        "pdfPath": pdf_rel,
        **evidence,
        **{key: result[key] for key in ("packageWarnings", "effectState") if key in result},
        "error": result.get("error"),
    }


def _tool_delegate_subagent(ctx, args):
    from workbench import parallel_subagents
    folded = parallel_subagents.evaluate_host_multiagent_gate(ctx, [args], is_parallel_call=False)
    if folded is not None:
        return folded
    del_rec, payload = parallel_subagents.run_single_subagent(ctx, args, index_hint=len(ctx.delegations))
    if del_rec is not None: ctx.delegations.append(del_rec)
    return payload


def _tool_delegate_parallel(ctx, args):
    from workbench import parallel_subagents
    tasks = args.get("tasks")
    folded = parallel_subagents.evaluate_host_multiagent_gate(ctx, tasks if isinstance(tasks, list) else [], is_parallel_call=True)
    if folded is not None:
        return folded
    return parallel_subagents.run_parallel_subagents(ctx, tasks)


def _tool_dag_workflow(ctx, args):
    from workbench import dag_executor
    return dag_executor.execute_dag_workflow(ctx, args)


def _tool_harness_manage(ctx, args):
    from workbench import builtin_harness
    return builtin_harness.handle_harness_tool(ctx, args)


def _tool_plan_update(ctx, args):
    from workbench import session_plan
    return session_plan.tool_plan_update(ctx, args)


def _tool_ask_question(ctx, args):
    from workbench import interactive_controls
    normalized = interactive_controls.normalize_ask_question_payload(args)
    return {"ok": True, "status": "question_rendered", **normalized}


def _tool_search_attachment_chunks(ctx, args):
    from workbench import provenance
    target, rel_posix = resolve_workspace_path(ctx.project_path, args.get("path") or "")
    if not target.is_file():
        raise FileNotFoundError(f"未找到待检索文件: {rel_posix}")
    ledger = provenance.ProvenanceLedger(Path(ctx.project_path).resolve())
    if ledger.is_blind_locked(rel_posix):
        raise PermissionError(f"盲法保护锁拦截：禁止检索未揭盲文件 `{rel_posix}`")
    q = str(args.get("query") or "").strip()
    if not q:
        raise ValueError("请输入非空检索词")
    max_hits = max(1, min(int(args.get("max_hits") or 6), 20))
    from workbench.text_pages import search
    with member_io.open_file(ctx.project_path,rel_posix,getattr(ctx,"root_key",None)) as stream:
        return search(stream,os.fstat(stream.fileno()).st_size,rel_posix,q,max_hits)


_HANDLERS = {
    "sciauto_list_files": _tool_list_files,
    "sciauto_read_file": _tool_read_file,
    "sciauto_write_file": _tool_write_file,
    "sciauto_edit_file": _tool_edit_file,
    "sciauto_run_python": _tool_run_python,
    "sciauto_run_r": _tool_run_r,
    "sciauto_run_command": _tool_run_command,
    "sciauto_notebook_cell": _tool_notebook_cell,
    "sciauto_literature_search": _tool_literature_search,
    "sciauto_literature_read": _tool_literature_read,
    "sciauto_compile_manuscript": _tool_compile_manuscript,
    "sciauto_delegate_subagent": _tool_delegate_subagent,
    "sciauto_delegate_parallel": _tool_delegate_parallel,
    "sciauto_harness_manage": _tool_harness_manage,
    "sciauto_plan_update": _tool_plan_update,
    "sciauto_ask_question": _tool_ask_question,
    "sciauto_search_attachment_chunks": _tool_search_attachment_chunks,
    "sciauto_dag_workflow": _tool_dag_workflow,
}


_CONSUMED_TICKETS_LOCK = Lock()
_CONSUMED_CALL_TICKETS: OrderedDict[tuple[str, str, str, str], bool] = OrderedDict()


def _ticket_scope_tuple(ctx) -> tuple[str, str, str, str] | None:
    proj_p = getattr(ctx, "project_path", None)
    job_id = str(getattr(ctx, "job_id", "") or "")
    call_id = str(getattr(ctx, "call_id", "") or "")
    if proj_p is None or not job_id or not call_id:
        return None
    chat_id = str(getattr(ctx, "chat_id", "") or "")
    return (str(Path(proj_p).resolve()).lower(), chat_id, job_id, call_id)


def _model_turn_authority(ctx, tool_name: str, raw_args: dict) -> tuple[str, bool, set[str]]:
    """Always read conversation `tool_policies` (`A2 N2`) AND verify single-use `(job, call_id)` `tool_requests` ticket (`A2 P1-C`)."""
    from contextlib import closing
    import sqlite3
    from time import time as _now_ts
    from workbench import tool_permissions as permits

    ctx.sandbox_only = False
    fallback_mode = str(getattr(ctx, "static_mode", "project") or "project")
    current={str(ctx.job_id)} if getattr(ctx,"job_id",None) else set()
    if ctx.project_path is None:
        return fallback_mode, False, current
    lease = getattr(ctx, "lease", None)
    chat_id = str(getattr(ctx, "chat_id", "") or "")
    if not chat_id:
        return fallback_mode, False, current
    proj_db = Path(ctx.project_path).resolve() / ".sciauto" / "project.sqlite3"
    bound_db = getattr(ctx, "bound_db", None) or getattr(ctx, "readonly_db", None)
    if bound_db is None and not proj_db.is_file():
        return fallback_mode, False, current

    t_scope = _ticket_scope_tuple(ctx)
    if t_scope is not None:
        with _CONSUMED_TICKETS_LOCK:
            if t_scope in _CONSUMED_CALL_TICKETS:
                already_consumed = True
            else:
                already_consumed = False
    else:
        already_consumed = False

    def _inspect(db_conn):
        db_conn.execute("PRAGMA trusted_schema=OFF")
        trig = db_conn.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger', 'view') LIMIT 1").fetchone()
        if trig is not None:
            return "deny", False, current
        runs=current
        eff_mode = fallback_mode
        if lease is not None:
            who = permits.scope(chat_id, lease)
            if permits.exists(db_conn, "grants"):
                grant = db_conn.execute("SELECT generation,role FROM grants WHERE sid=?", (lease.sid,)).fetchone()
                if grant is None or grant[0] != lease.generation or grant[1] != lease.role:
                    return "deny", False, current
            ctx.sandbox_only = permits.sandbox_required(db_conn, who)
            if current and type(ctx).__name__ != "ReadOnlySubagentContext":
                runs=permits.session_run_ids(db_conn,chat_id,lease,ctx.job_id)
            try:
                pref = permits.policy(db_conn, who, tool_name)
                eff_mode = str(pref.get("mode") or fallback_mode)
            except Exception:
                eff_mode = "deny" if ctx.sandbox_only else fallback_mode
        else:
            who = None
            try:
                if permits.exists(db_conn, permits.POLICY):
                    scopes = db_conn.execute("SELECT DISTINCT chat,actor,generation FROM tool_policies WHERE chat=?", (chat_id,))
                    if any(permits.sandbox_required(db_conn, tuple(scope)) for scope in scopes):
                        return "deny", False, current
                    pr = db_conn.execute(
                        "SELECT mode FROM tool_policies WHERE chat=? AND tool=? ORDER BY generation DESC, revision DESC LIMIT 1",
                        (chat_id, tool_name),
                    ).fetchone()
                    if pr and pr[0]:
                        eff_mode = str(pr[0])
            except Exception:
                eff_mode = fallback_mode
        if who is None or already_consumed or not permits.exists(db_conn, permits.REQUEST):
            return eff_mode, False, runs
        call_id = str(getattr(ctx, "call_id", "") or "")
        job_id = str(getattr(ctx, "job_id", "") or "")
        if not call_id or not job_id:
            return eff_mode, False, runs
        raw_json = json.dumps(raw_args, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        req_key = uuid5(NAMESPACE_URL, json.dumps([*who, job_id, call_id], ensure_ascii=False)).hex
        row = db_conn.execute(
            "SELECT tool, input, status, revision, expires FROM tool_requests WHERE " + permits.SCOPE + " AND id=?",
            (*who, req_key),
        ).fetchone()
        if row is None:
            return eff_mode, False, runs
        t_name, t_in, t_status, t_rev, t_exp = row[0], row[1], row[2], int(row[3] or 0), float(row[4] or 0.0)
        if t_status == "pending" and t_exp <= _now_ts():
            return eff_mode, False, runs
        ticket_ok = (
            t_name == tool_name
            and t_in == raw_json
            and t_status in ("allowed", "running")
            and t_rev >= 1
        )
        return eff_mode, ticket_ok, runs

    if bound_db is not None:
        return _inspect(bound_db)
    with closing(sqlite3.connect(proj_db, timeout=5.0)) as rdb:
        rdb.row_factory = sqlite3.Row
        return _inspect(rdb)


def _read_model_turn_policy_and_ticket(ctx, tool_name: str, raw_args: dict) -> tuple[str, bool]:
    mode,ticket,_ = _model_turn_authority(ctx,tool_name,raw_args)
    return mode,ticket


DAG_READ_TOOLS = frozenset({"sciauto_list_files", "sciauto_read_file"})


def execute_tool(ctx, name, args):
    from workbench import builtin_harness, hooks, toolpack_router, slurm_observations
    from workbench.event_log import get_workspace_guard_lock
    from workbench.tool_permissions import READ_ONLY_SAFE_TOOLS, ToolDenied, evaluate_permission_cascade

    if type(ctx).__name__ == "ReadOnlySubagentContext" and name not in READ_ONLY_SAFE_TOOLS:
        raise PermissionError(f"只读子智能体被机械禁止调用非只读工具: {name}")
    if getattr(ctx, "plan_mode", False):
        from workbench import models as _models_mod
        if not _models_mod.is_plan_mode_safe_tool(name):
            return json.dumps(
                {
                    "ok": False,
                    "code": "PLAN_MODE_READONLY",
                    "error": f"当前处于只读规划模式 (Plan Mode)，禁止调用修改或执行类工具: {name}",
                },
                ensure_ascii=False,
            )
    from workbench import process_monitor
    if process_monitor.project_safe_mode(ctx.project_path) and (name not in READ_ONLY_SAFE_TOOLS or name not in _HANDLERS):
        raise ToolDenied("安全模式已暂停可选工具与写操作")
    handler = _HANDLERS.get(name) or toolpack_router.find_optional_handler(name)
    if handler is None:
        from workbench.tools_pkg import registry as _tool_reg

        ensure_registered()
        handler = _tool_reg.GLOBAL_TOOL_REGISTRY.handler_for(name)
    if handler is None:
        raise ValueError(f"未知的科研工具: {name}")
    if not isinstance(args, dict):
        raise ValueError("工具调用参数必须为 JSON 对象")
    raw_args = args
    if name in ("sciauto_notebook_cell","sciauto_persistent_notebook_cell"):
        raw_nb = args.get("notebook_path")
        eff_nb = raw_nb.strip() if isinstance(raw_nb, str) and raw_nb.strip() else ""
        if not eff_nb or Path(eff_nb).name.casefold() == ".ipynb" or Path(eff_nb).stem in ("", "."):
            raise ValueError("请提供非空的合法 Notebook 文件路径")
        if not eff_nb.casefold().endswith(".ipynb"):
            eff_nb += ".ipynb"
        options = {k: args[k] for k in ("widgets","reset_kernel","timeout_sec")
                   if name == "sciauto_persistent_notebook_cell" and k in args}
        args = {
            **options,
            "notebook_path": eff_nb,
            **({"code": args["code"]} if "code" in args else {}),
            **({"markdown": args["markdown"]} if "markdown" in args else {}),
        }
    elif name == "sciauto_compile_manuscript":
        c_kind = str(args.get("kind") or "").strip().lower()
        raw_p = args.get("path")
        eff_p = raw_p.strip() if isinstance(raw_p, str) and raw_p.strip() else (f"main.{c_kind}" if c_kind in ("tex", "typ") else "")
        args = {
            "kind": args.get("kind"),
            "path": eff_p,
            **({"source": args["source"]} if "source" in args else {}),
        }
    ctx.guard()
    # Hold `ws_lock` across the ENTIRE `[cascade -> write_gate -> snapshot -> handler -> post_check -> post_hooks]` span!
    ws_lock = get_workspace_guard_lock(ctx.project_path) if ctx.project_path is not None else None
    # A goal/DAG wave holds the workspace mutex on its coordinator thread and proves disjoint writeScope.
    if (name in DAG_READ_TOOLS and getattr(ctx, "_dag_read_locks", None) is not None) or getattr(ctx, "_dag_disjoint_wave", False):
        ws_lock = None
    if ws_lock is not None:
        ws_lock.acquire()
    try:
        try:
            from workbench.tool_capabilities import check as check_capability
            check_capability(name, ctx.project_path)
            is_ro_sub = type(ctx).__name__ == "ReadOnlySubagentContext"
            must_require_ticket = bool(
                is_ro_sub
                or getattr(ctx, "from_model_turn", False)
                or getattr(ctx, "lease", None) is not None
            )
            eff_static_mode, has_approved_ticket, run_ids = _model_turn_authority(ctx, name, raw_args)
            ctx._last_eff_static_mode = eff_static_mode
            ctx._last_has_approved_ticket = has_approved_ticket
            route=slurm_observations.cancel_route(ctx.project_path,ctx.chat_id,ctx.lease,name,args)
            hard_check = evaluate_permission_cascade(
                workspace_path=ctx.project_path,
                tool_name=name,
                args=args,
                active_run_ids=run_ids,
                reviewed_digests=getattr(ctx,"program_input_hashes",None),
                static_mode=eff_static_mode,
                consent_source=str(getattr(ctx, "consent_source", "none") or "none"),
                named_targets=tuple(getattr(ctx, "named_targets", ()) or ()),
                allowed_slurm_job_ids=(route["job"],) if route else tuple(getattr(ctx,"allowed_slurm_job_ids",()) or ()),
            )
            if hard_check["decision"] == "deny":
                rule_first = (hard_check.get("rulePath") or [""])[0]
                hook_tag = hard_check["rulePath"][1] if rule_first == "hook" and len(hard_check["rulePath"]) > 1 else rule_first
                return json.dumps(
                    {
                        "ok": False,
                        "blockedByHook": hook_tag,
                        "error": hard_check["reason"],
                    },
                    ensure_ascii=False,
                )
            external_import = name == "sciauto_zotero_sync" and args.get("action") == "import-bibtex"
            if name in ("sciauto_notebook_cell", "sciauto_persistent_notebook_cell"):
                gate_rel = args.get("notebook_path") or ""
            elif name == "sciauto_compile_manuscript":
                gate_rel = args.get("path") or f"main.{args.get('kind') or 'tex'}"
            else:
                gate_rel = args.get("path") or ""
            if name in ("sciauto_write_file", "sciauto_edit_file") and gate_rel:
                from workbench.hooks_pkg import guards as _guards

                tamper_block = _guards.check_quality_config_tamper(
                    ctx.project_path,
                    gate_rel,
                    from_model_turn=bool(getattr(ctx, "from_model_turn", False)),
                    has_approved_ticket=has_approved_ticket,
                    named_targets=tuple(getattr(ctx, "named_targets", ()) or ()),
                )
                if tamper_block is not None:
                    return json.dumps(tamper_block, ensure_ascii=False)
                if name == "sciauto_write_file":
                    rbw_block = _guards.check_read_before_write(
                        ctx.project_path,
                        ctx.chat_id,
                        gate_rel,
                        enforce=bool(getattr(ctx, "enforce_read_before_write", False)),
                        has_approved_ticket=has_approved_ticket,
                        overwrite_unread=bool(args.get("overwrite_unread", False)),
                    )
                    if rbw_block is not None:
                        return json.dumps(rbw_block, ensure_ascii=False)
            if external_import or (hard_check["decision"] == "ask" and must_require_ticket):
                if not has_approved_ticket:
                    return json.dumps(
                        {
                            "ok": False,
                            "blockedByHook": "named_consent_required",
                            "error": hard_check["reason"],
                        },
                        ensure_ascii=False,
                    )
                t_scope = _ticket_scope_tuple(ctx)
                if t_scope is not None:
                    with _CONSUMED_TICKETS_LOCK:
                        if t_scope in _CONSUMED_CALL_TICKETS:
                            return json.dumps(
                                {
                                    "ok": False,
                                    "blockedByHook": "named_consent_required",
                                    "error": "单次审批票据已被消费，拒绝重复执行。",
                                },
                                ensure_ascii=False,
                            )
                        _CONSUMED_CALL_TICKETS[t_scope] = True
                        while len(_CONSUMED_CALL_TICKETS) > 4096:
                            _CONSUMED_CALL_TICKETS.popitem(last=False)
            builtin_harness.check_write_gate(ctx.project_path, name, gate_rel,chat=ctx.chat_id)

            def _rollback_recorded_changes_from(start_idx: int) -> None:
                if ctx.project_path is None:
                    return
                r_root = Path(ctx.project_path).resolve()
                empty_sha = hashlib.sha256(b"").hexdigest()
                rb_errs: list[str] = []
                while len(ctx.file_changes) > start_idx:
                    fc = ctx.file_changes[-1]
                    try:
                        fc_p, _ = resolve_workspace_path(r_root, fc["path"])
                        existed_prev = fc.get("existed_before")
                        if existed_prev is None:
                            existed_prev = not (fc.get("oldsha") == empty_sha and not fc.get("before_b64"))
                        if not existed_prev:
                            fc_p.unlink(missing_ok=True)
                        else:
                            raw_prev = base64.b64decode(fc.get("before_b64") or "")
                            tmp_rb = fc_p.with_name(f".sciauto-fcrb-{uuid4().hex[:8]}.tmp")
                            tmp_rb.write_bytes(raw_prev)
                            tmp_rb.replace(fc_p)
                        ctx.file_changes.pop()
                    except Exception as rb_exc:
                        rb_errs.append(f"{fc.get('path')}: {rb_exc}")
                        break
                if rb_errs:
                    raise PermissionError(f"工具违规回滚文件失败: {'; '.join(rb_errs)}")

            needs_guard_snap = name in hooks.SUBPROCESS_TOOL_NAMES or (name == "sciauto_quality_gate" and bool(args.get("run_tests")))
            is_orchestrator_or_delegation = name in ("sciauto_delegate_subagent", "sciauto_delegate_parallel", "sciauto_specialist_review", "sciauto_dag_workflow")
            raw_snap = hooks.capture_raw_guard_snapshot(ctx.project_path) if (needs_guard_snap and not is_orchestrator_or_delegation) else None
            prev_fc_len = len(ctx.file_changes)
            handler_exc = None
            payload = None
            if is_orchestrator_or_delegation and ws_lock is not None:
                ws_lock.release()
                ws_lock = None
            try:
                payload = handler(ctx, args)
            except BaseException as exc:
                handler_exc = exc
            finally:
                violation = hooks.enforce_raw_guard_post_check(ctx.project_path, raw_snap)
            stage_hook_err = (
                str(handler_exc)
                if isinstance(handler_exc, PermissionError) and "确定性科研钩子回滚拦截（" in str(handler_exc)
                else None
            )
            eff_violation = violation or stage_hook_err
            if eff_violation:
                _rollback_recorded_changes_from(prev_fc_len)
                if "host_exec_persistence_immutable" in eff_violation:
                    hook_tag = "host_exec_persistence_immutable"
                elif "control_plane_immutable" in eff_violation:
                    hook_tag = "control_plane_immutable"
                else:
                    hook_tag = "raw_data_immutable"
                return json.dumps(
                    {
                        "ok": False,
                        "blockedByHook": hook_tag,
                        "error": eff_violation,
                    },
                    ensure_ascii=False,
                )
            if handler_exc is not None:
                _rollback_recorded_changes_from(prev_fc_len)
                raise handler_exc
            if isinstance(payload, dict) and payload.get("ok", True):
                advisories = list(hooks.run_post_tool_hooks(ctx.project_path, name, args))
                if name in ("sciauto_write_file", "sciauto_edit_file") and len(ctx.file_changes) > prev_fc_len:
                    from workbench.hooks_pkg import guards as _guards

                    for fc_new in ctx.file_changes[prev_fc_len:]:
                        _guards.record_workspace_read(ctx.project_path, ctx.chat_id, fc_new["path"])
                        try:
                            b_txt = base64.b64decode(fc_new.get("before_b64") or "").decode("utf-8", errors="ignore")
                            a_txt = base64.b64decode(fc_new.get("after_b64") or "").decode("utf-8", errors="ignore")
                            advisories.extend(_guards.analyze_python_surgical_diff(fc_new["path"], b_txt, a_txt))
                        except (ValueError, TypeError, KeyError, SyntaxError):
                            pass
                if advisories:
                    payload = {**payload, "hookAdvisories": advisories}
        except ToolDenied:
            raise
        except Exception as exc:
            payload = {"ok": False, "error": str(exc)[:600]}
        return json.dumps(payload, ensure_ascii=False)
    finally:
        if ws_lock is not None:
            ws_lock.release()


def apply_artifacts(db, chat_id, job_id, lease, *, figures=(), notebooks=None, file_changes=(), manuscripts=(), delegations=()):
    from workbench.tools_pkg import artifact_repo

    artifact_repo.save_turn_artifacts(
        db,
        chat_id,
        job_id,
        lease,
        figures=figures,
        notebooks=notebooks,
        file_changes=file_changes,
        manuscripts=manuscripts,
        delegations=delegations,
    )

