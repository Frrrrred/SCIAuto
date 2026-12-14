"""Preflight and publish the Vibe scaffold relative to the selected project."""
from contextlib import ExitStack, nullcontext
import bz2
import gzip
import hashlib
import io
import lzma
import os
from pathlib import Path
import re
import stat
import tarfile

from . import manuscript_io, rule_files, scoped_handles as fs
from .scaffold_journal import Handoffs, prefix_for
from .scaffold_writer import Writer, version
from .event_log import get_workspace_guard_lock, host_control_write_scope, record_host_file_digest
from .project import Busy

FILE_LIMIT = 16 * 1024 * 1024
ARCHIVE_LIMIT = 64 * 1024 * 1024
HANDOFF = ("Process.md", "docs/HANDOFF.md")
CONTROL = ".sciauto/AGENTS.md"


def read_regular(fd):
    before = os.fstat(fd)
    if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
            or getattr(before, "st_file_attributes", 0) & fs.REPARSE):
        raise PermissionError("骨架目标必须是普通的单链接文件")
    if before.st_size > FILE_LIMIT:
        raise ValueError("骨架文件超过 16 MiB")
    os.lseek(fd, 0, os.SEEK_SET)
    with os.fdopen(os.dup(fd), "rb") as stream:
        data = stream.read(before.st_size + 1)
    if len(data) != before.st_size or rule_files.signature(os.fstat(fd)) != rule_files.signature(before):
        raise Busy("骨架文件已改变")
    return data


def import_files(source):
    if source is None:
        return {}
    name, raw = source
    if not isinstance(name, str) or not rule_files.valid_component(name) or len(raw) > FILE_LIMIT:
        raise ValueError("来源文件名或大小无效")
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(name).stem.removesuffix(".tar"))[:48] or "paper_ref"
    if not rule_files.valid_component(slug) or slug.casefold() in (".git", ".sciauto"):
        raise ValueError("来源目录名无效")
    base = "ref-papers/" + slug + "/"
    if Path(name).suffix.lower() in (".tex", ".bib"):
        return {base + name: raw}
    # Bound the expanded tar before interpreting any extended headers or member data.
    for magic, opener in ((b"\x1f\x8b", gzip.GzipFile), (b"BZh", bz2.BZ2File), (b"\xfd7zXZ\0", lzma.LZMAFile)):
        if raw.startswith(magic):
            buf = io.BytesIO(raw)
            with (opener(fileobj=buf) if opener is gzip.GzipFile else opener(buf)) as stream:
                raw = stream.read(ARCHIVE_LIMIT + 1)
            break
    if len(raw) > ARCHIVE_LIMIT:
        raise ValueError("解包总量超过 64 MiB")
    result = {}
    members = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for index, member in enumerate(archive):
            if index >= 200:
                raise ValueError("来源包超过 200 个成员")
            rel = member.name
            while rel.startswith("./"):
                rel = rel[2:]
            if member.isdir() and rel in ("", "."):
                continue
            parts = rel.rstrip("/").split("/")
            if (len(parts) > 32 or any(not rule_files.valid_component(n) or
                    n.casefold() in (".sciauto", ".git") for n in parts)):
                raise ValueError("来源包包含无效的成员名")
            if not (member.isdir() or member.isreg()) or member.size < 0 or member.size > FILE_LIMIT:
                raise ValueError("来源包成员类型或大小无效")
            for depth in range(1, len(parts) + 1):
                path = "/".join(parts[:depth])
                folder = depth < len(parts) or member.isdir()
                old = members.get(path.casefold())
                if old is not None and (old != (path, folder) or not folder):
                    raise ValueError("来源包的成员名称冲突")
                members[path.casefold()] = (path, folder)
            if member.isreg():
                with archive.extractfile(member) as body:
                    data = body.read(member.size + 1)
                if len(data) != member.size:
                    raise ValueError("来源包内容不完整")
                result[base + "/".join(parts)] = data
    return result


def member(parent, name):
    if parent is None:
        return None
    try:
        with fs.child_fd(parent, name, share=3) as fd:
            data = read_regular(fd)
            return rule_files.identity(os.fstat(fd)), data
    except FileNotFoundError:
        return None


def managed_block(data, begin, end):
    text = data.decode("utf-8-sig")
    if begin not in text and end not in text:
        return None
    if text.count(begin) != 1 or text.count(end) != 1 or text.index(end) < text.index(begin):
        raise ValueError("交接文档自动段标记有冲突")
    block = text[text.index(begin):text.index(end) + len(end)]
    return block.replace("\r\n", "\n") + "\n"


def append_block(data, block):
    newline = "\r\n" if b"\r\n" in data else "\n"
    separator = "" if not data or data.endswith((b"\r", b"\n")) else newline
    return (separator + block.replace("\n", newline)).encode()


def initialize(root, project, lease, templates, imports, build_block, begin, end):
    def check():
        if project is not None:
            project.check(lease, "write")

    with get_workspace_guard_lock(root), ExitStack() as stack:
        rootfd = stack.enter_context(rule_files.directory(root, (), project))
        dirs = {"": rootfd}
        names = {n for n, flags in fs.entries(rootfd) if n not in (".", "..") and not flags & fs.REPARSE}
        if ".sciauto" in names or project is not None:
            templates[CONTROL] = templates["AGENTS.md"]
        elif any(n.casefold() == ".sciauto" for n, _ in fs.entries(rootfd)):
            raise PermissionError("工程控制目录无效")
        # The legacy mirror is an existing user template and is preserved independently.
        paths = list(dict.fromkeys([*templates, "SCIAuto.md", *HANDOFF, *imports]))
        leaves = {rel.casefold() for rel in paths}
        for rel in paths:
            prefix = ""
            for part in rel.split("/")[:-1]:
                prefix = (prefix + "/" + part).lstrip("/")
                if prefix.casefold() in leaves:
                    raise ValueError("骨架目录与计划文件名冲突")
                if prefix not in dirs:
                    try:
                        dirs[prefix] = stack.enter_context(rule_files.directory(root, prefix.split("/"), project))
                    except FileNotFoundError:
                        dirs[prefix] = None
        def parent_for(rel):
            return dirs[rel.rpartition("/")[0]]
        for rel in HANDOFF:
            manuscript_io.check_path(root, rel, write=True)
        states = {}
        for rel in paths:
            current = member(parent_for(rel), rel.rpartition("/")[2])
            if rel in imports and current is not None and current[1] != imports[rel]:
                raise FileExistsError(f"来源文件与已有内容冲突：{rel}")
            states[rel] = current
        observed = states.copy()
        handoffs = Handoffs(root, project, lease, dirs, stack, member)
        for rel in HANDOFF:
            states[rel] = handoffs.inspect(rel, states[rel])
        for rel in ("AGENTS.md", "SCIAuto.md", CONTROL):
            if states.get(rel):
                templates["AGENTS.md"] = states[rel][1]
                break
        if CONTROL in templates:
            templates[CONTROL] = templates["AGENTS.md"]
        if any(rel in templates and states.get(rel) is None and
               (len(templates[rel]) > rule_files.LIMIT or b"\x00" in templates[rel]) for rel in ("AGENTS.md", CONTROL)):
            raise ValueError("工程指令须为不超过 64 KiB 的有效文本")
        blocks = {rel: managed_block(states[rel][1], begin, end) if states[rel] else None for rel in HANDOFF}
        block = next((b for b in blocks.values() if b), None)
        if block is None:
            block = build_block(n for n in names if not n.startswith("."))
        pending = {rel: data for rel, data in templates.items() if states[rel] is None}
        pending.update({rel: data for rel, data in imports.items() if states[rel] is None})
        for rel in HANDOFF:
            if not blocks[rel]:
                original = states[rel][1] if states[rel] else b""
                if rel in handoffs.recoveries:
                    pending[rel] = handoffs.recoveries[rel][3][len(original):]
                else:
                    pending[rel] = append_block(original, block)
                if len(original) + len(pending[rel]) > FILE_LIMIT:
                    raise ValueError("更新后的交接文档超过 16 MiB")

        def validate_directory(key):
            held = dirs[key]
            with rule_files.directory(root, key.split("/") if key else (), project) as fresh:
                if held is None or not os.path.samestat(os.fstat(held), os.fstat(fresh)):
                    raise Busy("骨架目录已改变")
            check()

        def publish(rel, data):
            prefix, _, name = rel.rpartition("/")
            if rel in HANDOFF:
                manuscript_io.check_path(root, rel, write=True)
            validate_directory(prefix)
            if states[rel]:
                published_ids[rel] = handoffs.replace(writer, rel, states[rel], states[rel][1] + data)
            else:
                published_ids[rel] = writer.put(prefix, name, data)
            validate_directory(prefix)

        check()
        # Finish every predictable refusal before the first directory or file is created.
        for key, held in dirs.items():
            if held is not None:
                validate_directory(key)
        for rel in paths:
            if member(parent_for(rel), rel.rpartition("/")[2]) != observed[rel]:
                raise Busy("预检期间骨架成员已改变")
        writer = Writer(rootfd, dirs, validate_directory) if pending else None
        if writer is not None:
            checked_folders = set()
            for rel in pending:
                parent, _, name = rel.rpartition("/")
                nearest = parent
                while dirs[nearest] is None:
                    nearest = nearest.rpartition("/")[0]
                if os.name != "nt":
                    limit = os.fpathconf(dirs[nearest], "PC_NAME_MAX")
                    if any(len(os.fsencode(part)) > limit for part in rel.split("/")):
                        raise ValueError("骨架文件名超过文件系统限制")
                if states[rel] and rel not in handoffs.recoveries:
                    writer.preflight(nearest, (parent, name, version(states[rel])))
                elif nearest not in checked_folders:
                    writer.preflight(nearest)
                checked_folders.add(nearest)
            replacements = [rel for rel in HANDOFF if rel in pending and states[rel]]
            if replacements and dirs.get(".sciauto") is not None:
                if ".sciauto" not in checked_folders:
                    writer.preflight(".sciauto")
                if os.name != "nt":
                    limit = os.fpathconf(dirs[".sciauto"], "PC_NAME_MAX")
                    if any(len(prefix_for(rel)) + 32 + len(".prepared") > limit for rel in replacements):
                        raise ValueError("恢复登记名超过文件系统限制")
        completed = []
        published_ids = {}
        try:
            for key, held in dirs.items():
                if held is None:
                    prefix, _, name = key.rpartition("/")
                    validate_directory(prefix)
                    identity = writer.mkdir(prefix, name)
                    dirs[key] = stack.enter_context(rule_files.directory(root, key.split("/"), project))
                    if rule_files.identity(os.fstat(dirs[key])) != identity:
                        raise Busy("新建骨架目录已改变")
                    validate_directory(key)
            for rel, data in pending.items():
                scope = host_control_write_scope(root / CONTROL) if rel == CONTROL else nullcontext()
                with scope:
                    publish(rel, data)
                    if rel == CONTROL:
                        record_host_file_digest(root / CONTROL, hashlib.sha256(data).hexdigest(), data)
                    completed.append(rel)
            for rel in paths:
                prefix, _, name = rel.rpartition("/")
                validate_directory(prefix)
                actual = member(dirs[prefix], name)
                previous = states[rel]
                if rel in pending:
                    expected = (previous[1] if previous else b"") + pending[rel]
                    if actual != (published_ids[rel], expected):
                        raise Busy("发布期间骨架成员已改变")
                elif actual != previous:
                    raise Busy("发布期间已有内容已改变")
        except (ValueError, OSError, Busy) as exc:
            # Do not unlink a pathname that an independent writer could have replaced.
            # Complete, exclusive publications are safe checkpoints for the next preflight.
            if completed:
                exc.add_note("已完整发布，可重试：" + "、".join(completed))
            raise
        first = states[HANDOFF[0]]
        result = (first[1] if first else b"") + pending.get(HANDOFF[0], b"")
        # Only report user documents checked above, never private mirrors or journal files.
        changes = {"created": [], "updated": [], "unchanged": []}
        for rel in (*templates, *HANDOFF, *imports):
            if rel == CONTROL:
                continue
            state = "unchanged" if rel not in pending else "created" if states[rel] is None else "updated"
            changes[state].append(rel)
        return {"handoffLines": len(result.splitlines()), "recoveryPaths": handoffs.originals, **changes}
