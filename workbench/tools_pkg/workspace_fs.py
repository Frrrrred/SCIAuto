"""Workspace path confinement, blind-lock checks, and file/SVG operations."""
from __future__ import annotations

import base64
import hashlib
import io
import os
from pathlib import Path
import re
import unicodedata
from uuid import NAMESPACE_URL, uuid4, uuid5
import xml.etree.ElementTree as ET

from workbench import docx_preview, member_io, research_engine
from workbench.identity import is_reparse_or_link


def _check_not_reparse(path_obj):
    if is_reparse_or_link(path_obj):
        raise PermissionError("禁止访问符号链接或受保护的重解析点")


def _d145_fold(text: str) -> str:
    """Unicode Standard §3.13 D145 Canonical Caseless Fold (`NFC(casefold(NFD(s)))`) for APFS/NTFS parity (`A5b P1`)."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFD", str(text or "")).casefold())


def _is_blind_locked_nfc_nfd(rel_posix: str, active_locks) -> bool:
    """D145 canonical-caseless (`NFC(casefold(NFD(x)))`) blind-lock matcher blocking APFS `\u017f\u030c`/`š` & `\u03aa\u0301`/`ΐ` bypass (`A5b P1`)!"""
    from workbench import provenance

    d145_rel = "/".join(
        _d145_fold(seg.rstrip(". "))
        for seg in str(rel_posix or "").replace("\\", "/").split("/")
        if seg and seg != "."
    )
    if not d145_rel:
        return False
    d145_locks = [
        r_norm
        for r in (active_locks or ())
        if (
            r_norm := "/".join(
                _d145_fold(seg.rstrip(". "))
                for seg in str(r or "").replace("\\", "/").split("/")
                if seg and seg != "."
            )
        )
    ]
    return bool(d145_locks) and provenance._is_rel_covered_by_rules(d145_rel, d145_locks)


def resolve_workspace_path(project_root, rel_path, *, allow_root=False):
    from workbench import hooks

    if project_root is None:
        raise ValueError("当前会话未关联本地工程工作目录")
    root = Path(hooks._strip_win32_extended_prefix(str(Path(project_root).resolve())))
    if not root.is_dir():
        raise ValueError("工程目录不可访问")
    _check_not_reparse(root)
    if not isinstance(rel_path, str) or "\x00" in rel_path or len(rel_path) > 800:
        raise ValueError("工程相对路径无效")
    cleaned = rel_path.replace("\\", "/").strip()
    if cleaned == "" or cleaned == ".":
        if allow_root:
            return root, ""
        raise ValueError("请指定具体的工程内文件相对路径")
    if cleaned.startswith("/") or ":" in cleaned:
        raise PermissionError("禁止访问工程目录外的绝对路径或驱动器")
    segments = [seg for seg in cleaned.split("/") if seg != ""]
    if not segments or len(segments) > 32:
        raise ValueError("工程路径层级无效")
    current = root
    canon_segs: list[str] = []
    for seg in segments:
        seg_d145 = _d145_fold(seg)
        if (
            seg in (".", "..")
            or seg_d145 == ".sciauto"
            or seg_d145 in (".git", ".hg", ".sl", ".svn", ".bzr", ".jj", "_darcs", "cvs", ".fslckout", "_fossil_")
            or seg != seg.rstrip(". ")
            or (os.name == "nt" and hooks._has_nt_verbatim_hazard_seg(seg))
            or bool(re.search(r"~[0-9]+(?:\.|$)", seg))
            or any(ord(c) < 32 for c in seg)
        ):
            raise PermissionError("禁止越界访问、Win32 段尾点/空格/保留设备名/8.3 短名变形或读写工程控制与 VCS 元数据目录")
        cand_next = current / seg
        actual_seg = seg
        if os.path.lexists(cand_next):
            _check_not_reparse(cand_next)
            if os.path.isdir(current):
                try:
                    with os.scandir(current) as it_d:
                        for dent in it_d:
                            if dent.name == seg:
                                actual_seg = dent.name
                                break
                            try:
                                if os.path.samefile(dent.path, cand_next):
                                    actual_seg = dent.name
                                    break
                            except OSError:
                                continue
                except OSError:
                    pass
        current = current / actual_seg
        if os.path.lexists(current):
            _check_not_reparse(current)
        canon_segs.append(actual_seg)
    resolved = Path(hooks._strip_win32_extended_prefix(str(current.resolve())))
    rel_parts = hooks._rel_under_root_ci_safe(resolved, root)
    if rel_parts is None:
        raise PermissionError("目标路径越出当前授信工程根目录")
    final_rel = "/".join(canon_segs) if len(canon_segs) == len(rel_parts) else "/".join(rel_parts)
    return resolved, final_rel


def _record_file_change(ctx, rel_posix, target_path, before_bytes, after_bytes, *, existed_before: bool | None = None):
    if before_bytes == after_bytes and existed_before is not False:
        return None
    st = os.stat(target_path, follow_symlinks=False)
    filekey = f"{st.st_dev:x}-{st.st_ino:x}"
    oldsha = hashlib.sha256(before_bytes).hexdigest()
    newsha = hashlib.sha256(after_bytes).hexdigest()
    change_id = uuid5(NAMESPACE_URL, f"{ctx.job_id}/{rel_posix}/{len(ctx.file_changes)}/{newsha}").hex
    entry = {
        "id": change_id,
        "path": rel_posix,
        "filekey": filekey,
        "existed_before": (len(before_bytes) > 0) if existed_before is None else bool(existed_before),
        "before_b64": base64.b64encode(before_bytes).decode("ascii"),
        "after_b64": base64.b64encode(after_bytes).decode("ascii"),
        "oldsha": oldsha,
        "newsha": newsha,
    }
    ctx.file_changes.append(entry)
    from workbench import builtin_harness
    builtin_harness.notify_workspace_mutation(ctx.project_path, rel_posix, newsha)
    return {"id": change_id, "path": rel_posix, "oldsha": oldsha, "newsha": newsha}


def _tool_list_files(ctx, args):
    rel = args.get("path", "")
    recursive = bool(args.get("recursive", False))
    max_items = max(1, min(int(args.get("limit") or 1000), 10000))
    folder, rel_posix = resolve_workspace_path(ctx.project_path, rel, allow_root=True)
    if not folder.exists() or not folder.is_dir():
        raise ValueError(f"目录不存在: {rel_posix or '.'}")
    from workbench import hooks
    items = []
    truncated = False
    excluded = frozenset({".sciauto", *hooks.VCS_METADATA_DIRS})
    for path, is_dir, size in member_io.walk(ctx.project_path, rel_posix, root_key=getattr(ctx, "root_key", None),
                                             recursive=recursive, excluded=excluded):
        ctx.guard()
        if len(items) >= max_items:
            truncated = True
            break
        items.append({"path": path, "directory": is_dir, "size": size})
    items.sort(key=lambda row: (not row["directory"], row["path"].casefold()))
    return {"ok": True, "directory": rel_posix or ".", "count": len(items), "truncated": truncated, "items": items}


class _PdfPageError(ValueError):
    """A bad citation must not be retried as a parser failure."""


def _pdf_excerpts(total, page, extract):
    if not total:
        raise ValueError("PDF 无可用页面")
    if page is not None and page > total:
        raise _PdfPageError(f"PDF 页码超出范围，文档共 {total} 页")
    first, last = (1, min(total, 6)) if page is None else (page, page)
    excerpts = []
    for number in range(first, last + 1):
        text = extract(number - 1) or ""
        shown = text[:2500]
        excerpts.append({"page": number, "text": shown, "totalChars": len(text),
                         "truncated": len(shown) < len(text), "textAvailable": bool(shown.strip())})
    clipped = any(item["truncated"] for item in excerpts)
    return {"kind": "pdf", "pages": total, "excerpts": excerpts,
            "startPage": first, "endPage": last, "contentTruncated": clipped,
            "truncated": clipped or len(excerpts) < total}


def _read_pdf_file(raw, page=None):
    if page is not None and (type(page) is not int or page < 1):
        raise _PdfPageError("PDF 页码必须是从 1 开始的整数")
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(io.BytesIO(raw))
            return _pdf_excerpts(len(reader.pages), page, lambda i: reader.pages[i].extract_text())
        except _PdfPageError:
            raise
        except Exception:
            continue
    return _pdf_engine_preview(raw, page)


def _pdf_engine_preview(raw, page):
    try:
        res = research_engine.run("pages", {"data": base64.b64encode(raw).decode("ascii")})
        pages = res.get("pages")
        if not isinstance(pages, list):
            raise ValueError("PDF 页面无效")
        return {"title": res.get("title", ""), **_pdf_excerpts(len(pages), page, pages.__getitem__)}
    except _PdfPageError:
        raise
    except Exception:
        return {"ok": False, "dataUsable": False, "kind": "pdf", "bytes": len(raw),
                "note": "未能解析 PDF 正文，请检查文档或提供可检索的文本。"}


def _tool_read_file(ctx, args):
    raw_p = str(args.get("path") or "")
    if ctx.project_path is not None:
        from workbench.services import spill_store

        norm_sp = raw_p.replace("\\", "/").lstrip("/")
        if spill_store.is_spill_rel_path(norm_sp):
            raw_sp = spill_store.read_spill_bytes(ctx.project_path, norm_sp)
            return _read_member(io.BytesIO(raw_sp), len(raw_sp), Path(norm_sp), norm_sp, args)
    target, rel_posix = resolve_workspace_path(ctx.project_path, raw_p)
    if ctx.project_path is not None:
        locks = getattr(ctx, "_dag_read_locks", None)
        if locks is None:
            from workbench import hooks
            locks = hooks._list_blind_locks_readonly(ctx.project_path,strict=True)
        if _is_blind_locked_nfc_nfd(rel_posix, locks):
            raise PermissionError(f"盲法保护锁拦截：文件 `{rel_posix}` 在统计分析方案冻结揭盲前禁止读取")
    read_staged = getattr(ctx, "read_staged", None)
    staged = read_staged(rel_posix) if read_staged else None
    root_key = getattr(ctx, "root_key", None)
    if staged is not None:
        with member_io.directory(ctx.project_path, rel_posix.split("/")[:-1], root_key):
            res_s = _read_member(io.BytesIO(staged), len(staged), target, rel_posix, args)
            from workbench.hooks_pkg import guards as _guards

            _guards.record_workspace_read(ctx.project_path, getattr(ctx, "chat_id", None), rel_posix)
            return res_s
    with member_io.open_file(ctx.project_path, rel_posix, root_key) as stream:
        result = _read_member(stream, os.fstat(stream.fileno()).st_size, target, rel_posix, args)
        from workbench.hooks_pkg import guards as _guards

        _guards.record_workspace_read(ctx.project_path, getattr(ctx, "chat_id", None), rel_posix)
        guard = getattr(ctx,"guard",None)
        if guard:
            guard()
        return result


def _read_member(stream, size, target, rel_posix, args):
    ext = target.suffix.lower()
    if size > MAX_READ_BYTES:
        if ext in (".csv", ".tsv"):
            from workbench import table_precision
            table = table_precision.streamed(stream, size, ext, 250, args.get("display_decimals"))
            return dict(ok=True, path=rel_posix, dataUsable=True, **table)
        if ext not in (".pdf", ".xlsx", ".sav", ".zsav", ".docx"):
            from workbench.text_pages import page
            return page(stream,size,rel_posix,args)
        raise ValueError("单次读取文件超过 8 MiB，请使用 Python 脚本流式处理")
    raw = stream.read(MAX_READ_BYTES + 1)
    if len(raw) != size:
        raise ValueError("读取期间工程文件已更改")
    source_sha=hashlib.sha256(raw).hexdigest()
    if ext == ".pdf" or raw.startswith(b"%PDF-"):
        return {"ok": True, "path": rel_posix, "sourceSha256":source_sha, **_read_pdf_file(raw, args.get("page"))}
    if ext in (".xlsx",".csv",".tsv",".sav",".zsav"):
        from workbench import table_precision
        try:
            table=table_precision.inspect(raw,ext,250,args.get("display_decimals"))
        except table_precision.SavReadError as error:
            return {"ok":False,"path":rel_posix,"code":error.code,"error":str(error),"dataUsable":False}
        if ext==".xlsx":
            table.update(kind="xlsx",entries=[s["file"] for s in table["sheets"][:16]])
        return {"ok":True,"path":rel_posix,"sourceSha256":source_sha,"dataUsable":True,**table}
    if ext==".docx":
        result = docx_preview.preview(raw, 6000)
        return {"ok": result["previewStatus"] != "refused", "kind": "docx",
                "path": rel_posix, "sourceSha256": source_sha, **result}
    lines = raw.decode("utf-8-sig", errors="replace").splitlines()
    return {"ok": True, "path": rel_posix, "sourceSha256": source_sha, **_text_excerpt(lines, args)}


def _line_range(total, args):
    start = args.get("start_line", 1)
    if type(start) is not int or start < 1 or (start > total and "start_line" in args):
        raise ValueError(f"起始行无效，文件共 {total} 行")
    end = args.get("end_line", start + 199)
    if type(end) is not int or end < start:
        raise ValueError("结束行必须是大于或等于起始行的整数")
    return start, min(end, total)


def _text_excerpt(lines, args):
    start, end = _line_range(len(lines), args)
    remaining = 16000
    shown = []
    clipped = False
    for number in range(start, end + 1):
        prefix = ("\n" if shown else "") + f"{number}: "
        line = lines[number - 1]
        # A partial line number cannot serve as a citation.
        remaining -= len(prefix)
        if remaining < min(1, len(line)):
            clipped = True
            break
        shown.append(prefix + line[:remaining])
        remaining -= len(line)
        if remaining < 0:
            clipped = True
            break
    return {"totalLines": len(lines), "startLine": start, "endLine": start + len(shown) - 1,
            "content": "".join(shown), "contentTruncated": clipped,
            "truncated": clipped or len(shown) < len(lines)}


def _tool_write_file(ctx, args):
    content = args["content"]
    if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError("写入内容无效或超过 4 MiB 上限")
    target, rel_posix = resolve_workspace_path(ctx.project_path, args["path"])
    if ctx.project_path is not None:
        from workbench import hooks

        if (
            hooks._is_raw_protected_rel(rel_posix, ctx.project_path)
            or hooks._is_control_plane_protected_rel(rel_posix, ctx.project_path)
            or hooks._is_host_exec_persistence_rel(rel_posix, ctx.project_path)
            or _is_in_workspace_git_persistence_target(ctx.project_path, rel_posix)
        ):
            raise PermissionError(f"保护区写入拦截：路径 `{rel_posix}` 属于原始数据、控制面或宿主持久化保护范围")
        led_w = ctx.provenance_ledger
        if led_w.is_blind_locked(rel_posix) or _is_blind_locked_nfc_nfd(rel_posix, led_w.list_blind_locks()):
            raise PermissionError(f"盲法保护锁拦截：文件 `{rel_posix}` 在揭盲前禁止写入")
    existed_before = target.is_file()
    root_w = Path(ctx.project_path).resolve() if ctx.project_path is not None else None
    created_dirs: list[Path] = []
    if root_w is not None:
        cur_m = target.parent
        while cur_m != root_w and root_w in cur_m.parents and not os.path.lexists(cur_m):
            created_dirs.append(cur_m)
            cur_m = cur_m.parent
    target.parent.mkdir(parents=True, exist_ok=True)
    before = target.read_bytes() if existed_before else b""
    after = content.encode("utf-8")
    tmp = target.with_name(f".sciauto-write-{uuid4().hex[:8]}.tmp")
    tmp.write_bytes(after)
    tmp.replace(target)
    if root_w is not None:
        git_activated = _is_in_workspace_git_persistence_target(root_w, rel_posix)
        if not git_activated:
            chk_anc = target.parent
            while True:
                if _is_git_object_dir(chk_anc):
                    git_activated = True
                    break
                if chk_anc == root_w or root_w not in chk_anc.parents:
                    break
                chk_anc = chk_anc.parent
        if git_activated:
            try:
                if existed_before:
                    target.write_bytes(before)
                else:
                    target.unlink(missing_ok=True)
                for cd_p in created_dirs:
                    try:
                        cd_p.rmdir()
                    except OSError:
                        pass
            finally:
                raise PermissionError(f"保护区写入拦截：禁止通过文件写入在工程内组装或激活 Git 仓库 (`{rel_posix}`)")
    diff_info = _record_file_change(ctx, rel_posix, target, before, after, existed_before=existed_before)
    if not existed_before and ctx.project_path is not None and ctx.job_id:
        try:
            ctx.provenance_ledger.record_session_creation(
                rel_posix,
                run_id=str(ctx.job_id),
                sha256=hashlib.sha256(after).hexdigest(),
            )
        except (OSError, ValueError, RuntimeError):
            pass
    return {"ok": True, "path": rel_posix, "bytes": len(after), "change": diff_info}


def _tool_edit_file(ctx, args):
    target, rel_posix = resolve_workspace_path(ctx.project_path, args["path"])
    if ctx.project_path is not None:
        from workbench import hooks

        if (
            hooks._is_raw_protected_rel(rel_posix, ctx.project_path)
            or hooks._is_control_plane_protected_rel(rel_posix, ctx.project_path)
            or hooks._is_host_exec_persistence_rel(rel_posix, ctx.project_path)
            or _is_in_workspace_git_persistence_target(ctx.project_path, rel_posix)
        ):
            raise PermissionError(f"保护区写入拦截：路径 `{rel_posix}` 属于原始数据、控制面或宿主持久化保护范围")
        led_e = ctx.provenance_ledger
        if led_e.is_blind_locked(rel_posix) or _is_blind_locked_nfc_nfd(rel_posix, led_e.list_blind_locks()):
            raise PermissionError(f"盲法保护锁拦截：文件 `{rel_posix}` 在揭盲前禁止读取或编辑")
    if not target.is_file():
        raise ValueError(f"待编辑文件不存在: {rel_posix}")
    before = target.read_bytes()
    text = before.decode("utf-8-sig")
    needle = args["target"]
    replacement = args["replacement"]
    from workbench import edit_decisions
    if not needle or needle not in text:
        edit_decisions.edit_outcome(ctx,"failed",before)
        if getattr(ctx,"from_model_turn",False):
            return {"ok":False,"code":"edit_target_mismatch","path":rel_posix,"error":"未在目标文件中找到精确匹配的片段"}
        raise ValueError("未在目标文件中找到精确匹配的片段")
    updated = text.replace(needle, replacement)
    after = updated.encode("utf-8")
    if len(after) > MAX_WRITE_BYTES:
        raise ValueError("编辑后文件内容超过 4 MiB 上限")
    tmp = target.with_name(f".sciauto-edit-{uuid4().hex[:8]}.tmp")
    tmp.write_bytes(after)
    tmp.replace(target)
    diff_info = _record_file_change(ctx, rel_posix, target, before, after, existed_before=True)
    edit_decisions.edit_outcome(ctx,"fixed",before,after)
    return {"ok": True, "path": rel_posix, "bytes": len(after), "change": diff_info}


def _snapshot_svgs(root):
    found = {}
    for svg_file in root.rglob("*.svg"):
        if ".sciauto" in svg_file.parts:
            continue
        try:
            st = svg_file.stat()
            found[svg_file.resolve()] = (st.st_mtime_ns, st.st_size)
        except OSError:
            continue
    return found


def _collect_new_svgs(ctx, root, before_map):
    registered = []
    for svg_file in sorted(root.rglob("*.svg")):
        if ".sciauto" in svg_file.parts:
            continue
        resolved = svg_file.resolve()
        try:
            st = resolved.stat()
            if before_map.get(resolved) == (st.st_mtime_ns, st.st_size) or st.st_size > 2 * 1024 * 1024:
                continue
            svg_text = resolved.read_text("utf-8")
            if "<!ENTITY" in svg_text.upper():
                continue
            parsed = ET.fromstring(svg_text)
            if not parsed.tag.endswith("svg"):
                continue
            rel = resolved.relative_to(root).as_posix()
            fig_id = uuid5(NAMESPACE_URL, f"{ctx.job_id}/svg/{rel}/{len(ctx.figures)}").hex
            ctx.figures.append((fig_id, rel, svg_text))
            registered.append({"id": fig_id, "path": rel})
        except Exception:
            continue
    return registered

