"""Bind an explicit home submission to one project, model, chat and send intent."""
import base64
from contextlib import contextmanager
from functools import cache
import csv
import hashlib
import io
import json
from pathlib import Path
import os
import stat
import re
import secrets
import uuid
import zipfile

import local_members
import local_home_skills
import local_models
from workbench.jobs import AlreadySubmitted
from workbench import docx_preview, turns
from workbench.project import Busy, SkillUnavailable

TASK_REF = re.compile(r"@\[conversation:([0-9a-f]{32})\|[^\]\n|]+\]")
MAX_UPLOAD_BYTES = 128 * 1024 * 1024
DEFAULT_TURN_PROMPT_BYTES = 2 * 1024 * 1024
STAGE_PREVIEW_CHARS = 3200
_STAGED_REL_RE = re.compile(r"uploads/[0-9a-f]{8}-[^\\/\r\n\x00]{1,200}")


def _classify_attachment(name, raw):
    ext = Path(name).suffix.lower()
    if raw.startswith(b"%PDF-") or ext == ".pdf":
        return "pdf"
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"):
        return "image"
    if ext in (".csv", ".tsv"):
        return "csv"
    if ext in (".sav", ".zsav"):
        return "spss"
    if ext in (".xlsx", ".xls"):
        return "excel"
    if ext in (".docx", ".doc"):
        return "word"
    if ext in (".tex", ".bib", ".cls", ".sty"):
        return "latex"
    if ext == ".typ":
        return "typst"
    if ext in (".py", ".r", ".rmd", ".ipynb", ".js", ".mjs", ".ts", ".json", ".yaml", ".yml", ".toml", ".sql", ".sh", ".ps1"):
        return "code"
    if b"\x00" not in raw[:8192]:
        try:
            raw[:4096].decode("utf-8-sig")
            return "text"
        except UnicodeDecodeError:
            pass
    return "binary"


def _extract_pdf_preview(raw):
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(io.BytesIO(raw))
            pages = len(reader.pages)
            snippets = []
            for idx in range(min(pages, 3)):
                page_txt = (reader.pages[idx].extract_text() or "").strip()
                if page_txt:
                    snippets.append(f"[第 {idx + 1} 页] {page_txt[:700]}")
            joined = "\n".join(snippets)
            return f"PDF 文档（共 {pages} 页）" + (f"\n{joined}" if joined else "")
        except Exception:
            continue
    page_markers = len(re.findall(rb"/Type\s*/Page\b", raw))
    return f"PDF 文档（约 {max(page_markers, 1)} 页，已落盘至工程目录供智能体工具完整解析）"


def _extract_csv_preview(raw):
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    sample = "\n".join(lines[:10])
    try:
        reader = csv.reader(io.StringIO("\n".join(lines[:50])))
        rows = list(reader)
        headers = rows[0] if rows else []
        return f"表格数据（约 {max(len(lines) - 1, 0)} 行，列：{', '.join(headers[:20])}）\n前若干行预览：\n{sample[:1800]}"
    except Exception:
        return f"表格数据（共 {len(lines)} 行）\n{sample[:1800]}"


def _extract_docx_or_xlsx_preview(raw, kind):
    from workbench.archive_budget import ArchiveBudget
    stream = io.BytesIO(raw)
    budget = ArchiveBudget(members=4096,expanded=128<<20)
    try:
        if budget.inspect(stream):
            with zipfile.ZipFile(stream) as zf:
                budget.preflight(zf.infolist())
                sheets = sum(n.startswith("xl/worksheets/sheet") and n.endswith(".xml") for n in zf.namelist())
                return f"Excel 工作簿（含 {sheets} 个工作表，已落盘供智能体 pandas/openpyxl 分析）"
    except (ValueError,zipfile.BadZipFile):
        return "Excel 预览超限或归档无效，原件已保存"
    return f"{kind.upper()} 文档（已落盘供智能体工具读取）"


def _summarize_staged(raw,kind,word=None):
    if kind == "pdf":
        detail = _extract_pdf_preview(raw)
    elif kind == "csv":
        detail = _extract_csv_preview(raw)
    elif word is not None:
        state = word["previewStatus"]
        if state == "refused":
            detail = "Word 正文预览失败：" + word["error"]
        elif state == "empty":
            detail = "Word 正文为空"
        else:
            detail = "Word 文档正文摘要：\n" + word["text"] + ("\n（预览已截断）" if word["truncated"] else "")
    elif kind == "word":
        detail = "旧版 Word 附件已保存至工程目录"
    elif kind == "excel":
        detail = _extract_docx_or_xlsx_preview(raw, kind)
    elif kind == "spss":
        detail = "SPSS 数据集 (.sav)，已落盘至工程目录，智能体可直接通过 pyreadstat / R haven 读取变量标签与观测值。"
    elif kind == "image":
        detail = "科研图像附件，已落盘至工程目录，可用于图表检查、OCR 或视觉参考。"
    elif kind in ("latex", "typst", "code", "text"):
        decoded = raw.decode("utf-8-sig", errors="replace").replace("\x00", "")
        line_count = decoded.count("\n") + 1
        snippet = decoded[:STAGE_PREVIEW_CHARS]
        suffix = "\n…（可按上方工程路径分段读取完整内容）" if len(decoded) > STAGE_PREVIEW_CHARS else ""
        detail = f"文本/源码文件（共 {line_count} 行）：\n{snippet}{suffix}"
    else:
        detail = "二进制科研附件，已保存至工程目录供智能体脚本按路径读取。"
    return detail[:4000]


def stage_file(project, lease, name, encoded):
    if project is None or lease is None:
        raise ValueError("上传大文件或二进制附件需要有效工程")
    project.check(lease, "write")
    if not isinstance(name, str) or not re.fullmatch(r"[^\\/\r\n\x00]{1,200}", name) or name in (".", ".."):
        raise ValueError("附件名称无效")
    if local_members.invalid_name(name):
        raise ValueError("附件名称无法用于 Windows 文件")
    if not isinstance(encoded, str):
        raise ValueError("附件编码无效")
    max_b64 = 4 * ((MAX_UPLOAD_BYTES + 2) // 3) + 64
    if len(encoded) > max_b64:
        raise DraftTooLarge("单个附件超过 16 MiB 上限")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise ValueError("附件 Base64 数据无效") from exc
    if len(raw) > MAX_UPLOAD_BYTES:
        raise DraftTooLarge("单个附件超过 16 MiB 上限")
    digest = hashlib.sha256(raw).hexdigest()
    return _save_staged(project, lease, name, raw, digest)


def _save_staged(project, lease, name, raw, digest):
    import local_skill_store as store

    word = docx_preview.preview(raw, 2000) if Path(name).suffix.lower() == ".docx" else None
    kind = _classify_attachment(name,raw)
    detail = _summarize_staged(raw,kind,word)
    from workbench import exclusive_files
    from workbench.event_log import get_workspace_guard_lock
    with get_workspace_guard_lock(project.path), local_members.scoped(project, "") as (root, _, _, _):
        with store.open_at(root, "uploads", store.READ, store.OPEN_IF, store.DIRECTORY) as parent:
            parent_key, directory, _ = local_members.member_info(parent, project)
            if not directory:
                raise PermissionError("附件目录已更改")
            local_members.check_child_project(parent)
            with store.open_at(root, ".sciauto", store.READ, 1, store.DIRECTORY, share=3) as control:
                info = os.fstat(control)
                if f"{info.st_dev:x}-{info.st_ino:x}" != project.control_key:
                    raise PermissionError("工程控制目录身份已更改")
                rel, receipt = _publish_attachment(project, lease, parent, parent_key, control,
                                                   name, raw, digest, store, exclusive_files)
    return _staged_result(name,rel,raw,digest,receipt,word,prepared=(kind,detail))


def _publish_attachment(project, lease, parent, parent_key, control, name, raw, digest, store, exclusive_files):
    from workbench import manuscript_io

    prefix = digest[:8]
    for _ in range(8):
        stored = prefix + "-" + name
        rel = "uploads/" + stored
        manuscript_io.check_path(project.path, rel, write=False)
        scope = (project.id, project.key, lease.sid, lease.generation, rel, parent_key, digest)
        with project.transaction(write=True) as db:
            project.authorize(db, lease, "write")
            db.execute("""CREATE TABLE IF NOT EXISTS staged_attachment_receipts(
                id TEXT PRIMARY KEY, project TEXT NOT NULL, root TEXT NOT NULL, actor TEXT NOT NULL,
                generation INTEGER NOT NULL, path TEXT NOT NULL, parent TEXT NOT NULL, member TEXT NOT NULL,
                digest TEXT NOT NULL, size INTEGER NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS staged_attachment_pending(id TEXT PRIMARY KEY)")
            prior = db.execute("""SELECT id,member FROM staged_attachment_receipts WHERE project=? AND root=?
                AND actor=? AND generation=? AND path=? AND parent=? AND digest=? ORDER BY rowid DESC""", scope).fetchall()
            for receipt, member in prior:
                try:
                    _read_staged_member(project, parent, rel, member, len(raw), digest)
                except (OSError, ValueError):
                    # A failed reservation grants no rights over a different file at this name.
                    if db.execute("DELETE FROM staged_attachment_pending WHERE id=?", (receipt,)).rowcount:
                        db.execute("DELETE FROM staged_attachment_receipts WHERE id=?", (receipt,))
                else:
                    db.execute("DELETE FROM staged_attachment_pending WHERE id=?", (receipt,))
                    return rel, receipt
        receipt = secrets.token_hex(24)
        with exclusive_files.staging(control) as (fd, commit):
            store.write_bytes(fd, raw)
            os.fsync(fd)
            info = os.fstat(fd)
            key = f"{info.st_dev:x}-{info.st_ino:x}"
            with project.transaction(write=True) as db:
                project.authorize(db,lease,"write")
                db.execute("INSERT INTO staged_attachment_receipts VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (receipt, *scope[:6], key, digest, len(raw)))
                db.execute("INSERT INTO staged_attachment_pending VALUES(?)", (receipt,))
            with project.transaction(write=True) as db:
                project.authorize(db,lease,"write")
                try:
                    commit(stored, parent)
                except FileExistsError:
                    db.execute("DELETE FROM staged_attachment_pending WHERE id=?", (receipt,))
                    db.execute("DELETE FROM staged_attachment_receipts WHERE id=?", (receipt,))
                    prefix = secrets.token_hex(4)
                    continue
        with local_members.scoped(project, "uploads") as (current, bound, directory, _):
            if not directory or parent_key != bound:
                raise PermissionError("附件目录已更改")
            with project.transaction(write=True) as db:
                project.authorize(db, lease, "write")
                _read_staged_member(project, current, rel, key, len(raw), digest)
                db.execute("DELETE FROM staged_attachment_pending WHERE id=?", (receipt,))
        return rel, receipt
    raise FileExistsError("附件暂存名称冲突，请重试")


def _staged_result(name, rel, raw, digest, receipt, word=None, *, prepared=None):
    if word is None and Path(name).suffix.lower() == ".docx":
        word = docx_preview.preview(raw, 2000)
    if prepared is None:
        kind = _classify_attachment(name,raw)
        detail = _summarize_staged(raw,kind,word)
    else:
        kind,detail = prepared
    header = f"工程内路径: {rel} | 类型: {kind} | 大小: {len(raw)} 字节 | SHA-256: {digest[:16]}…"
    return {"name": name, "stagedPath": rel, "stagedReceipt": receipt, "size": len(raw), "sha256": digest,
            "kind": kind, "text": (header+"\n"+detail)[:4000],
            **({"previewStatus": word["previewStatus"]} if word is not None else {})}


def _read_staged_member(project, parent, rel, member, size, digest):
    with local_members.child_fd(parent, rel.split("/", 1)[1]) as fd:
        key, directory, info = local_members.member_info(fd, project)
        if (directory or not stat.S_ISREG(info.st_mode) or key != member or info.st_size != size
                or not 0 <= size <= MAX_UPLOAD_BYTES):
            raise PermissionError("附件身份或大小已改变，请重新选择")
        local_members.exact_path(fd, rel)
        with os.fdopen(fd, "rb", closefd=False) as source:
            raw = source.read(size + 1)
        _, _, end = local_members.member_info(fd, project)
        if (len(raw) != size or end.st_size != size or end.st_mtime_ns != info.st_mtime_ns
                or hashlib.sha256(raw).hexdigest() != digest):
            raise PermissionError("附件内容已改变，请重新选择")
        return raw


def staged_bytes(project, lease, value, *, chat=None, changes=()):
    from workbench import manuscript_io
    from workbench.event_log import get_workspace_guard_lock

    if project is None or lease is None:
        raise PermissionError("引用暂存附件需要关联工程")
    rel, name = value.get("stagedPath"), value.get("name")
    receipt, digest = value.get("stagedReceipt"), value.get("sha256")
    if (not isinstance(rel, str) or not _STAGED_REL_RE.fullmatch(rel)
            or name != rel.split("/", 1)[1][9:] or not isinstance(receipt, str)
            or not re.fullmatch("[0-9a-f]{48}", receipt) or not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise PermissionError("暂存附件缺少有效回执或摘要，请重新选择")
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db, lease)
        if not turns.exists(db, "staged_attachment_receipts"):
            raise PermissionError("暂存附件需要重新选择")
        row = db.execute("""SELECT parent,member,size FROM staged_attachment_receipts WHERE id=? AND project=?
            AND root=? AND actor=? AND generation=? AND path=? AND digest=?""",
            (receipt, project.id, project.key, lease.sid, lease.generation, rel, digest)).fetchone()
        if row is None:
            raise PermissionError("当前工程或授权不能使用此附件，请重新选择")
        parent_id, member, size = row
        for edge in changes:
            if edge["old"] != digest or not turns.exists(db, "session_file_changes"):
                raise PermissionError("附件变更缺少连续回执")
            version = db.execute("""SELECT filekey,length(after) FROM session_file_changes WHERE
                id=? AND chat=? AND actor=? AND generation=? AND path=? AND oldsha=? AND newsha=? AND status='done'""",
                (edge["change"], chat, lease.sid, lease.generation, rel, digest, edge["new"])).fetchone()
            if version is None:
                raise PermissionError("附件变更不属于当前授权")
            member, size = version
            digest = edge["new"]
        manuscript_io.check_path(project.path, rel, write=False)
        with local_members.scoped(project, "uploads") as (parent, parent_key, directory, _):
            if not directory or parent_key != parent_id:
                raise PermissionError("附件目录已更改，请重新选择")
            raw = _read_staged_member(project, parent, rel, member, size, digest)
    project.check(lease)
    return raw


def _consume_staged(project, lease, value):
    raw = staged_bytes(project, lease, value)
    return _staged_result(value["name"], value["stagedPath"], raw, value["sha256"], value["stagedReceipt"])


def fingerprint(model, prompt, folder, files):
    data = json.dumps([model,prompt,folder,files],ensure_ascii=False,sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def uploaded(value):
    name, body = value["name"], value["text"]
    if not isinstance(name,str) or not re.fullmatch(r"[^\\/\r\n\x00]{1,255}",name):
        raise ValueError("附件名称无效")
    if not isinstance(body,str) or "\0" in body:
        raise ValueError("附件需要 UTF-8 文本")
    if len(f"【附件 {name}】\n{body}".encode("utf-8")) > local_members.LIMIT:
        raise DraftTooLarge("内联文本附件超过 64 KiB，请通过工程附件暂存通道上传")
    return name,body


def attachment(project, lease, secret, value):
    if "stagedPath" in value or "stagedReceipt" in value:
        return _consume_staged(project, lease, value)
    if "ticket" in value:
        name = value["path"]
        body = local_members.consume(project,lease,secret,value,False)
        return {"name":name, "text":body}
    if "encoded" in value:
        return stage_file(project, lease, value.get("name", ""), value.get("encoded", ""))
    name,body = uploaded(value)
    return {"name":name, "text":body}


def selections(files):
    attachments, selected_skills = [], {}
    for item in files:
        if not isinstance(item,dict):
            raise ValueError("附件格式无效")
        if "skill" in item:
            name, stamp = item.get("skill"), item.get("stamp")
            if not isinstance(name, str) or not isinstance(stamp, str) or not name or not stamp:
                raise ValueError("技能附件格式无效")
            if name in selected_skills and selected_skills[name] != stamp:
                raise ValueError("同一技能选中了多个版本，请重新选择")
            selected_skills[name] = stamp
        else:
            attachments.append(item)
    return attachments,selected_skills


def task_reference(project, lease, chat, *, max_bytes=None, memory_sources=None):
    from workbench import memory_policy
    eff_limit = max_bytes or local_members.LIMIT
    with project.transaction() as db:
        project.authorize(db,lease)
        if not db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?",(chat,lease.sid)).fetchone():
            raise PermissionError("引用任务不属于当前用户和工程")
        source = f" FROM messages m JOIN {turns.history_jobs(db)} j ON j.id=m.job"
        value = "m.text"
        if turns.exists(db,"conversation_turns"):
            source += " LEFT JOIN conversation_turns t ON t.job=m.job"
            value += """ || CASE WHEN m.role='assistant' AND json_extract(t.result,'$.content') IS NOT NULL
                THEN char(10) || '工具 ' || (SELECT json_extract(b.value,'$.name') FROM json_each(t.blocks) b
                    WHERE json_extract(b.value,'$.type')='tool_use'
                    AND json_extract(b.value,'$.id')=json_extract(t.result,'$.tool_use_id') LIMIT 1)
                    || ' · ' || json_extract(t.result,'$.content')
                WHEN m.role='assistant' AND json_type(t.result)='array'
                THEN coalesce((SELECT group_concat(char(10) || '工具 ' || json_extract(b.value,'$.name')
                      || ' · ' || json_extract(pair.value,'$[1].content[0].content'),'')
                    FROM json_each(t.result) pair,json_each(pair.value,'$[0].content') b
                    WHERE json_extract(b.value,'$.type')='tool_use'), '') ELSE '' END"""
        rows_sql = f"SELECT m.n,m.job,m.role,{value} AS content{source} WHERE j.chat=?"
        n,size = db.execute(f"SELECT count(*), coalesce(sum(length(CAST(content AS BLOB))),0) FROM ({rows_sql})",(chat,)).fetchone()
        if size + n*10 > eff_limit:
            raise ValueError("引用任务超过本次消息的内容上限")
        rows = db.execute(rows_sql+" ORDER BY m.n",(chat,)).fetchall()
        jobs = {row["job"] for row in rows}
        if not memory_policy.collect_replay(db,lease,jobs,memory_sources):
            raise PermissionError("引用任务中包含已失效或仅限原轮次的记忆，请另选任务")
        return "【引用任务 "+chat+"】\n"+"\n".join(row["role"]+" · "+row["content"] for row in rows)


class DraftTooLarge(ValueError):
    pass


def validate_draft(text, files, *, max_draft_bytes=None, max_text_bytes=None):
    max_count = 24 if max_draft_bytes else 12
    if not isinstance(text, str) or not isinstance(files, list) or len(files) > max_count:
        raise ValueError("草稿或附件无效")
    limit = max_text_bytes or max_draft_bytes or local_members.LIMIT
    if len(text.encode()) > limit:
        raise DraftTooLarge(f"单条草稿超过 {limit // 1024} KiB（按 UTF-8 字节计），请缩短后再发送。")
    if not (text.strip() or files):
        raise ValueError("任务草稿为空")


def context_prompt(project, lease, secret, text, folder, files, *, max_prompt_bytes=None):
    return prepare_turn(project, lease, secret, text, folder, files, max_prompt_bytes=max_prompt_bytes)[1]


def _turn_attachments(project, lease, secret, items, official_inputs, pages):
    import local_official_inputs as official

    target = official.page_target(items, pages) if pages is not None else None
    selected_bytes = {}
    snapshots = []
    for item in items:
        if item is not target:
            snapshots.append(attachment(project, lease, secret, item))
            continue
        # A normal preview extracts the first three pages. Keep unselected text out of
        # both the active model context and the saved conversation attachment snapshot.
        raw = staged_bytes(project, lease, item)
        path = item["stagedPath"]
        selected_bytes[path] = raw
        detail = "仅选读 PDF 物理页 " + ",".join(map(str, pages))
        snapshots.append(_staged_result(item["name"], path, raw, item["sha256"], item["stagedReceipt"],
                                        prepared=("pdf", detail)))
    if official_inputs is None or not snapshots:
        return snapshots, {}
    if pages is not None:
        # Client file-kind labels are hints. Check again after classifying staged bytes,
        # before an unsupported extension could leave a second PDF in the plain previews.
        official.page_target(snapshots, pages)
    refs = {item["stagedPath"]: item for item in snapshots if official.supported(item)}

    def read(path):
        if path in selected_bytes:
            return selected_bytes[path]
        return staged_bytes(project, lease, refs[path])

    official_inputs.extend(official.official_blocks(refs.values(), read, root=project.path, pages=pages))
    return snapshots, refs


def prepare_turn(project, lease, secret, text, folder, files, *, library=None, sources=None,
                 max_prompt_bytes=None, chat="", memory_sources=None, official_inputs=None,
                 reuse_turn_history=False, allow_turn_refs=True, allow_page_selection=True,
                 mention_context=None):
    eff_limit = max_prompt_bytes or (DEFAULT_TURN_PROMPT_BYTES if project is not None else local_members.LIMIT)
    validate_draft(text, files, max_draft_bytes=max_prompt_bytes, max_text_bytes=eff_limit)
    from local_official_inputs import PageSelectionError, page_selection
    pages = page_selection(text) if allow_page_selection else None
    if pages is not None and official_inputs is None:
        raise PageSelectionError("@pages 目前仅支持 ChatGPT Official，请切换渠道后重新发送。")
    blocks = [text.strip()]
    if folder:
        selected = local_members.consume(project, lease, secret, folder, True)
        blocks.append("【工程目录】\n" + selected)
    items, skills = selections(files)
    snapshots, refs = _turn_attachments(project, lease, secret, items, official_inputs, pages)
    for item in snapshots:
        detail = item["text"].split("\n",1)[0] if item.get("stagedPath") in refs else item["text"]
        blocks.append(f"【附件 {item['name']}】\n{detail}")
    import local_host_skills

    @cache
    def resolve(slug):
        if library is None:
            return local_home_skills.skill(project, lease, secret, slug)
        pair = local_host_skills.resolved(library, project, lease, slug)
        if pair is None:
            raise SkillUnavailable("技能不可用，请重新选择")
        return pair

    def resolve_plain(slug):
        info, body = resolve(slug)
        for name in dict.fromkeys((slug, info["slug"])):
            if name in skills:
                local_home_skills.check_selection(secret, name, skills, info)
        return info, body

    turn_sources = []
    if project is not None and "@" in text:
        from workbench.interactive_controls import expand_mention_tokens
        expanded = expand_mention_tokens(project.path,text,chat_id=chat,lease=lease,skill_resolver=resolve_plain,
                                         strict=True,memory_sources=memory_sources,skill_sources=turn_sources,
                                         reuse_turn_history=reuse_turn_history,allow_turn_refs=allow_turn_refs)
        blocks.extend(expanded["blocks"])
        if mention_context is not None:
            # Only the strict resolver can supply these paths. A directory listing is
            # protected on dispatch, but its children are not selected rule targets.
            if expanded["mentionedFiles"]:
                mention_context["ruleTargetPaths"] = list(dict.fromkeys(expanded["mentionedFiles"]))
            if expanded.get("mentionedPaths"):
                mention_context["mentionedPaths"] = expanded["mentionedPaths"]
    blocks.extend(local_home_skills.instructions(project, lease, secret, text, skills, resolve=resolve, sources=turn_sources))
    prompt = finish_context(project, lease, text, blocks, max_prompt_bytes=eff_limit, memory_sources=memory_sources)
    if sources is not None:
        sources.extend(turn_sources)
    return snapshots, prompt


def finish_context(project, lease, text, blocks, *, max_prompt_bytes=None, memory_sources=None):
    eff_limit = max_prompt_bytes or (DEFAULT_TURN_PROMPT_BYTES if project is not None else local_members.LIMIT)
    for task in dict.fromkeys(TASK_REF.findall(text)):
        blocks.append(task_reference(project,lease,task,max_bytes=eff_limit,memory_sources=memory_sources))
    prompt = "\n\n".join(block for block in blocks if block)
    if len(prompt.encode()) > eff_limit:
        raise DraftTooLarge(f"本轮内容与附件合计超过 {eff_limit // 1024} KiB，请缩短内容或减少附件。")
    if not prompt:
        raise ValueError("任务内容为空")
    return prompt


def queue_prompt(prompt, turn):
    """Bind a complete one-turn message to its compact queue and history representation."""
    encoded = prompt.encode("utf-8")
    if len(encoded) > DEFAULT_TURN_PROMPT_BYTES:
        raise DraftTooLarge("本轮内容与附件合计超过 2 MiB，请缩短内容或减少附件。")
    if len(encoded) <= 60_000:
        return prompt
    turn["expandedContext"] = prompt
    turn["expandedContextSha256"] = hashlib.sha256(encoded).hexdigest()
    prefix = encoded[:58_000].decode("utf-8", errors="ignore")
    return prefix + "\n\n【历史节选，仅保留开头。完整正文仅用于原发送轮次，后续如需全文请重新提供。】"


def prior(db, lease, intent, digest):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='home_submissions' AND type='table'").fetchone():
        return None
    row = db.execute("SELECT * FROM home_submissions WHERE actor=? AND intent=?",(lease.sid,intent)).fetchone()
    if row and (row["digest"] != digest or row["generation"] != lease.generation):
        raise Busy("首页发送标识或授权已改变")
    return row


def pending_receipts(db, lease, visible):
    if not turns.exists(db, "home_pending"):
        return []
    rows = db.execute("""SELECT h.chat, h.intent FROM home_pending p
        CROSS JOIN home_submissions h ON h.chat=p.chat WHERE h.actor=? AND h.generation=?
        ORDER BY p.rowid DESC""", (lease.sid, lease.generation)).fetchall()
    if not rows:
        return []
    allowed = {c["id"] for c in visible}
    return [{"id": chat, "intent": intent} for chat, intent in rows if chat in allowed]


def _reservation(db, lease, intent, expected_chat):
    if not turns.exists(db, "home_submissions"):
        return None
    row = db.execute("SELECT chat,generation FROM home_submissions WHERE actor=? AND intent=?",
                     (lease.sid, intent)).fetchone()
    if not row:
        return None
    if row["generation"] != lease.generation or (expected_chat is not None and row["chat"] != expected_chat):
        raise Busy("首发回执与当前会话或授权不符")
    return row["chat"]


def _pending(db, chat):
    return turns.exists(db, "home_pending") and db.execute(
        "SELECT 1 FROM home_pending WHERE chat=?", (chat,)).fetchone()


def acknowledge(project, lease, chat, intent):
    validate_intent(intent)
    validate_intent(chat)
    with project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        if not _reservation(db, lease, intent, chat):
            raise Busy("首发回执不存在")
        if _pending(db, chat):
            if previous_status(db, lease, chat, intent) not in {"done", "complete", "failed", "stopped", "running",
                                                                "ready", "resume", "blocked", "paused"}:
                raise Busy("首发任务状态尚未确认，请稍后核对。")
            db.execute("DELETE FROM home_pending WHERE chat=?", (chat,))
    return {"acknowledged": True}


def reserve(db, lease, intent, digest, choice, chat, options, stage="locked", track=False):
    if prior(db,lease,intent,digest):
        return False
    db.execute("""CREATE TABLE IF NOT EXISTS home_submissions(actor TEXT NOT NULL,intent TEXT NOT NULL,
      generation INTEGER NOT NULL,digest TEXT NOT NULL,chat TEXT UNIQUE NOT NULL REFERENCES chats(id),
      PRIMARY KEY(actor,intent))""")
    if track:
        # Store only a pointer, in the same transaction as the first job. A fresh
        # desktop process cannot infer an intentional resend from identical inputs.
        db.execute("CREATE TABLE IF NOT EXISTS home_pending(chat TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE)")
        if db.execute("""SELECT 1 FROM home_pending p CROSS JOIN home_submissions h ON h.chat=p.chat
            WHERE h.actor=? AND h.generation=? AND h.digest=?""",
            (lease.sid, lease.generation, digest)).fetchone():
            raise Busy("同一内容已提交。请重新打开工程核对原任务。如任务已归档，请先恢复。")
    db.execute("INSERT INTO chats(id,actor,model,label) VALUES(?,?,?,?)",(chat,lease.sid,choice.id,choice.display_name))
    if options is not None:
        turns.save(db,chat,choice.id,options,published=choice)
    turns.save_routing_stage(db, chat, stage)
    db.execute("INSERT INTO home_submissions VALUES(?,?,?,?,?)",(lease.sid,intent,lease.generation,digest,chat))
    if track:
        db.execute("INSERT INTO home_pending VALUES(?)", (chat,))
    return True


def previous_status(db, lease, chat, intent):
    key = local_models.submission_key(chat, intent)
    if turns.exists(db,"home_goal_intents") and db.execute("SELECT 1 FROM home_goal_intents WHERE chat=? AND intent=?",(chat,intent)).fetchone():
        import local_goal_store
        from workbench.goal_plan import load_goal_state
        if not turns.exists(db, "research_goals"):
            return "unknown"
        row = db.execute("SELECT state FROM research_goals WHERE chat=? AND id=? AND actor=? AND generation=?",
                         (chat, key, lease.sid, lease.generation)).fetchone()
        return local_goal_store.public(load_goal_state(row[0]))["status"] if row else "unknown"
    row = db.execute("""SELECT j.status FROM jobs j JOIN send_intents s ON s.job=j.id
                         WHERE s.key=? AND j.chat=? AND j.actor=? AND j.generation=?""",
                     (key, chat, lease.sid, lease.generation)).fetchone()
    return row[0] if row else "unknown"


def receipt(key,chat,status):
    return {"project":key,"id":chat,"status":status}


def status(project,lease,intent,expected_chat=None):
    with project.transaction() as db:
        project.authorize(db,lease)
        chat = _reservation(db, lease, intent, expected_chat)
        if not chat:
            return {}
        result = receipt(project.id, chat, previous_status(db, lease, chat, intent))
        if expected_chat is not None or _pending(db, chat):
            result["intent"] = intent
        return result


def enqueue_home(library,project,lease,jobs,revision,model,intent,text,folder,files,options,stage="locked",reviewer=None,track=False):
    from workbench.parallel_subagents import reviewer_policy
    from local_goal_team import selection
    policy=selection(reviewer, model)
    response_style = ""
    core_options = options
    if options is not None:
        validated_opts = turns.validate(model,options)
        response_style = str(validated_opts.get("responseStyle") or "")
        core_options = {"effort": validated_opts["effort"], "mode": validated_opts["mode"]}
    data = files if options is None else [files, core_options]
    if response_style:
        data.append(response_style)
    digest = fingerprint(model, text, folder, data)
    if policy["mode"]!="auto": digest=fingerprint(model,text,folder,[digest,policy])
    if stage != "locked":
        digest = fingerprint(model, text, folder, [digest, stage])
    with project.transaction() as db:
        project.authorize(db,lease,"write")
        previous=prior(db,lease,intent,digest)
        if previous:
            return receipt(project.id,previous["chat"],previous_status(db,lease,previous["chat"],intent)),None
    chat=uuid.uuid5(uuid.UUID(project.id),lease.sid+":"+intent).hex
    goal = re.fullmatch(r"/goal(?:\s+([\s\S]*))?",text.strip(),re.I)
    # Keep the complete selection in the receipt fingerprint, never in attachment snapshots.
    from local_turns import research_selection
    validate_draft(text, files, max_text_bytes=DEFAULT_TURN_PROMPT_BYTES)
    refs,connector=research_selection(project,lease,None if goal else core_options,files,library.connector_trust)
    if goal:
        objective=(goal[1] or "").strip()
        if not objective or len(objective)>2000: raise ValueError("请填写 1 至 2000 字的目标与完成条件")
        if folder: raise ValueError("请为目标逐项选择输入文件")
        import local_goals
        key=local_models.submission(chat,intent,model,objective)[0]
        def open_goal(db, choice):
            if not reserve(db,lease,intent,digest,choice,chat,core_options,stage,track):
                return False
            db.execute("CREATE TABLE IF NOT EXISTS home_goal_intents(chat TEXT REFERENCES chats(id),intent TEXT,PRIMARY KEY(chat,intent))")
            db.execute("INSERT INTO home_goal_intents VALUES(?,?)",(chat,intent))
            return True
        if local_goals.create(library,(project,lease,jobs),chat,key,objective,files,model,revision,reviewer,open_chat=open_goal) is False:
            return status(project,lease,intent),None
        local_goals.resume(library,project.id,chat,key)
        return receipt(project.id,chat,"running"),None
    if policy["mode"] == "team":
        raise ValueError("指定并行模型仅适用于多智能体目标")
    sources=[]
    explicit=[]
    inputs = [] if model.startswith("ccs-via-official--") else None
    mention_context = {}
    snapshots,prompt=prepare_turn(project,lease,library.member_key,text,folder,refs,library=library,
                                  sources=sources,memory_sources=explicit,official_inputs=inputs,
                                  mention_context=mention_context)
    catalog=library.manager.catalogue(library.endpoint)
    choice=local_models.published(catalog,revision,model)
    import local_host_desktop
    prefs_snap = local_host_desktop.preferences(library)
    from workbench import handoff_policy
    with project.transaction() as db:
        project.authorize(db,lease)
        policy_snapshot=handoff_policy.effective(db,prefs_snap)
    turn={
        "draft":text,
        "files":snapshots,
        **mention_context,
        "skillSources":sources,
        "reviewerPolicy":reviewer_policy(policy,catalog),
        "handoffPolicy":policy_snapshot,
    }
    if inputs:
        turn["officialInputs"] = inputs
    db_prompt = queue_prompt(prompt, turn)
    submission=local_models.submission(chat,intent,model,prompt)
    import local_memory_auto
    turn["memorySources"]=local_memory_auto.for_turn(project,lease,text,prompt,explicit,library=library)
    if core_options is not None:
        turn["options"]=core_options
    if connector:
        turn["researchConnector"]=connector
    if response_style:
        turn["responseStyle"]=response_style
    try:
        job=jobs.enqueue(lease,chat,catalog,db_prompt,submission=submission,expected=choice,turn=turn,
                         open_chat=lambda db:reserve(db,lease,intent,digest,choice,chat,core_options,stage,track))
    except AlreadySubmitted as existing:
        return receipt(project.id,chat,existing.status),None
    return receipt(project.id,chat,"queued"),lambda:jobs.run(job)


def validate_intent(intent):
    if not isinstance(intent,str) or not re.fullmatch("[0-9a-f]{32}",intent):
        raise ValueError("无效的发送标识")


@contextmanager
def prepared(library,key,revision,model,intent,text,folder,files,options,stage="locked",reviewer=None,track=False):
    validate_intent(intent)
    if type(track) is not bool:
        raise ValueError("首发回执跟踪选项无效")
    with library.selected(key) as (project,lease,jobs):
        result, execute = enqueue_home(library,project,lease,jobs,revision,model,intent,text,folder,files,options,stage,reviewer,track)
        yield (result | {"intent":intent} if track else result), execute


def start(library,key,revision,model,intent,text,folder,files,options=None,stage="locked",reviewer=None,track=False):
    with prepared(library,key,revision,model,intent,text,folder,files,options,stage,reviewer,track) as (result,execute):
        return result | {"status":execute()} if execute else result
