"""Bind file and folder suggestions to the exact read-only context they preview."""
from hashlib import sha256
from heapq import nsmallest
from io import TextIOWrapper
import json
import os
from pathlib import Path
import re
from stat import FILE_ATTRIBUTE_HIDDEN, FILE_ATTRIBUTE_SYSTEM
from urllib.parse import quote, unquote

from . import agent_tools, hooks, manuscript_io, member_io, scoped_handles as fs


FILE_CHARS = 12_000
FOLDER_ENTRIES = 80
HIDDEN = FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM
MENTION_PATTERN = re.compile(r"@(file|folder|skill|agent|memory|turn):([^\s,，。；;)\]]+)")


def _encode(rel):
    # Keep Chinese labels legible. Delimiters, literal '%' and nested '@' must
    # never become part of the surrounding draft's syntax.
    return re.sub(r"[^\w./~-]", lambda m: quote(m[0], safe=""), rel)


def _stamp(st):
    # Windows stat() and fstat() can disagree on ctime for the very same file.
    return st.st_dev, st.st_ino, st.st_nlink, st.st_size, st.st_mtime_ns


def check_paths(root, paths):
    """Reauthorize the exact frozen inputs under the sender's workspace lock."""
    if not paths:
        return
    locks = hooks._list_blind_locks_readonly(Path(root), strict=True)
    if any(agent_tools._is_blind_locked_nfc_nfd(path, locks) for path in paths):
        raise PermissionError("工程引用已受盲法保护，已停止本次发送")


def historical_refs(draft):
    """Recover names only from the original user draft. Never reopen a source."""
    for match in MENTION_PATTERN.finditer(draft):
        if match[1] in ("file", "folder"):
            raw = match[2]
            encoded = re.sub(r"#v1-[0-9a-f]{24}$", "", raw)
            # Older clients inserted either literal or URI-encoded text. A
            # version-looking suffix could also be part of a legacy filename.
            for candidate in dict.fromkeys((unquote(encoded), unquote(raw), raw)):
                yield match[1], candidate.replace("\\", "/").strip().strip("/")


def check_history(root, refs):
    """Old drafts identify the folder, but lack its immutable child list."""
    if not refs:
        return
    locks = hooks._list_blind_locks_readonly(Path(root), strict=True)
    if not locks:
        return
    locked = agent_tools._is_blind_locked_nfc_nfd
    for kind, rel in refs:
        if not rel or locked(rel, locks) or (kind == "folder" and any(locked(lock, [rel]) for lock in locks)):
            raise PermissionError("历史工程引用已受盲法保护，已停止本次发送")


def _folder_entries(root, path, rel, fd):
    locks = hooks._list_blind_locks_readonly(root, strict=True)
    for name, flags in fs.entries(fd):
        if name.startswith(".") or flags & (fs.REPARSE | HIDDEN):
            continue
        if agent_tools._is_blind_locked_nfc_nfd(rel + "/" + name, locks):
            continue
        child = path / name
        if flags & fs.DIRECTORY:
            if not os.path.lexists(child / ".sciauto"):
                yield name + "/"
        elif child.is_file() and child.stat().st_nlink == 1:
            yield name


def _visible_path(root, name):
    # The common resolver strips unquoted whitespace. Reject a spelling it
    # cannot represent instead of silently reading a shorter sibling.
    if name != name.strip() or any(part.startswith(".") for part in name.replace("\\", "/").split("/")):
        raise ValueError("受保护的工程路径")
    path, rel = manuscript_io.check_path(root, name, write=False)
    target = root
    for part in rel.split("/"):
        target /= part
        if part.startswith(".") or getattr(target.lstat(), "st_file_attributes", 0) & HIDDEN:
            raise ValueError("受保护的工程路径")
    return path, rel


def _file_preview(root, rel, before, max_chars):
    with member_io.open_file(root, rel) as stream, TextIOWrapper(stream, encoding="utf-8-sig") as source:
        if _stamp(os.fstat(source.fileno())) != before:
            raise ValueError("读取前文件已改变")
        text = source.read(max_chars + 1)
        if "\x00" in text:
            raise ValueError("请选择 UTF-8 文本文件")
    body = preview = text[:max_chars]
    if len(text) > max_chars:
        body += f"\n【节选前 {max_chars} 字符】"
    return body, [rel], preview, len(text) > max_chars


def _folder_preview(root, path, rel, before):
    with member_io.directory(root, rel.split("/")) as fd:
        if _stamp(os.fstat(fd)) != before:
            raise ValueError("读取前目录已改变")
        entries = nsmallest(FOLDER_ENTRIES + 1, _folder_entries(root, path, rel, fd))
    preview = entries[:FOLDER_ENTRIES]
    body = json.dumps(preview, ensure_ascii=False)
    if len(entries) > FOLDER_ENTRIES:
        body += f"\n【节选前 {FOLDER_ENTRIES} 项】"
    # Never rescan the directory when dispatching a queued turn.
    paths = [rel, *(rel + "/" + entry.rstrip("/") for entry in preview)]
    return body, paths, preview, len(entries) > FOLDER_ENTRIES


def _snapshot(root: Path, kind: str, name: str, *, max_chars=FILE_CHARS):
    path, rel = _visible_path(root, name)
    before = _stamp(path.stat())
    if kind == "file" and path.is_file():
        body, paths, preview, truncated = _file_preview(root, rel, before, max_chars)
    elif kind == "folder" and path.is_dir():
        body, paths, preview, truncated = _folder_preview(root, path, rel, before)
    else:
        raise ValueError("引用类型不匹配")
    checked, _ = manuscript_io.check_path(root, rel, write=False)
    if checked != path or _stamp(checked.stat()) != before:
        raise ValueError("读取期间工程内容已改变")
    # The version covers the bounded input actually included in the prompt,
    # not an unbounded digest of all file bytes or an entire directory tree.
    identity = [os.path.normcase(str(root)), kind, rel, before, preview, truncated]
    version = "v1-" + sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]
    return rel, body, version, paths


def focused_file(root, name):
    try:
        rel, body, version, _ = _snapshot(root, "file", name, max_chars=8000)
    except (OSError, ValueError) as error:
        raise ValueError("当前聚焦文件不可用，请重新选择") from error
    return rel, f"【当前聚焦文件 {rel}】\n{body}\n【引用版本 {version}】"


def suggestion(root, item):
    kind = item["kind"]
    rel, _, version, _ = _snapshot(root, kind, item["value"])
    if rel != item["value"]:
        raise ValueError("候选路径已改变")
    return {**item, "version": version,
            "mentionToken": f"@{kind}:{_encode(rel)}#{version}"}


def _check_legacy(root, raw, name, tail):
    # The previous desktop editor inserted literal names, another client used
    # encodeURIComponent. If both are plausible, only reselection can decide.
    if raw != name and len(raw) <= 800:
        literal, _ = manuscript_io.check_path(root, raw, write=False)
        if literal.exists():
            raise ValueError("文件名中的百分号有歧义")
    if tail and not tail.startswith(("\r", "\n")):
        path, _ = manuscript_io.check_path(root, name, write=False)
        prefix = os.path.normcase(path.name)
        continued = os.path.normcase(path.name + tail[:255])
        for sibling in path.parent.iterdir():
            candidate = os.path.normcase(sibling.name)
            if len(candidate) > len(prefix) and continued.startswith(candidate):
                raise ValueError("旧格式引用可能匹配多个路径")


def expand(root, kind, raw, tail):
    encoded, marker, expected = raw.partition("#v1-")
    name = unquote(encoded, errors="strict")
    if not marker:
        _check_legacy(root, raw, name, tail)
    rel, body, version, paths = _snapshot(root, kind, name)
    if marker and (encoded != _encode(rel) or version != "v1-" + expected):
        raise ValueError("引用版本或路径已改变")
    title = "文件" if kind == "file" else "目录"
    return rel, f"【引用{title} {rel}】\n{body}\n【引用版本 {version}】", paths
