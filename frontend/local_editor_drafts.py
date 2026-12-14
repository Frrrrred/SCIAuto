"""Explicit, per-user Windows editor snapshots. No write to the source file."""
import hashlib
import json
import os
import re
import secrets

import local_file_changes
import local_sidebar
from sciauto import privacy, route_policy
from workbench import file_diff
from workbench.event_log import dpapi_protect, dpapi_unprotect
from workbench.project import Busy


DDL = """CREATE TABLE IF NOT EXISTS editor_drafts(
    scope TEXT NOT NULL, path TEXT NOT NULL, version TEXT NOT NULL, payload BLOB NOT NULL,
    PRIMARY KEY(scope,path))"""
FIELDS = {"list": set(), "read": {"path", "version"}, "clear": {"path", "version"},
          "keep": {"item", "filekey", "sha", "version", "draft"}}
PRIVATE_FILE = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\.|$)|\.ssh/|\.netrc$|id_(?:rsa|dsa|ed25519)|"
    r"(?:credentials?|secrets?|auth|tokens?)(?:\.|$))|\.(?:key|pem|pfx|p12|kdbx)$")
PRIVATE_TEXT = re.compile(
    r"""(?ix)-----BEGIN[\w ]*PRIVATE[ ]KEY-----|(?:https?|ssh|postgres(?:ql)?|mysql)://[^\s/@]+:[^\s/@]+@"""
    r"""|\b(?:sk-[\w-]{10,}|gh[pousr]_[\w-]{12,}|AKIA[A-Z0-9]{16}|Bearer[ \t]+\S+)"""
    r"""|(?:api[-_]?key|passw(?:or)?d|access[-_]?key|secret|token|ticket|authorization|cookie|密钥|密码|令牌)["']?\s*[:=]""")


def _available(library):
    # dpapi_protect is a pass-through off Windows. Never fall back to plaintext.
    server = route_policy.registered_server(library.endpoint) if library.endpoint is not None else None
    return (os.name == "nt" and os.getenv("SCIAUTO_CONTAINER_MODE") != "1"
            and not os.getenv("SCIAUTO_HOST_PAIR") and not getattr(library, "_host_pair", None)
            and getattr(server, "host_pair", None) is None
            and getattr(server, "bind_host", "127.0.0.1") == "127.0.0.1"
            and os.getenv("SCIAUTO_BIND_HOST", "127.0.0.1") == "127.0.0.1"
            and not str(library.personal_path).startswith("\\\\"))


def _scope(library, lease, chat):
    identity = ["editor-v1", os.getenv("COMPUTERNAME"), str(library.root), lease.project,
                lease.sid, lease.generation, lease.role, chat]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _validate(op, args):
    if not isinstance(args, dict) or not isinstance(op, str) or args.keys() != FIELDS.get(op):
        raise ValueError("草稿操作参数不完整")
    if op == "list":
        return
    item = args.get("item", args)
    path = item.get("path") if isinstance(item, dict) else None
    if not isinstance(path, str) or not path or len(path) > 4096:
        raise ValueError("无效的草稿文件路径")
    version = args["version"]
    if not (op == "keep" and version == "") and not (isinstance(version, str) and re.fullmatch("[a-f0-9]{32}", version)):
        raise ValueError("草稿版本不完整")


def _snapshot(project, lease, secret, scope, args):
    item, text = args["item"], args["draft"]
    path = item["path"]
    if not isinstance(text, str) or len(text.encode()) > file_diff.MAX_EDIT_BYTES or "\0" in text:
        raise ValueError("草稿必须是有效的工程文本")
    ticket = item.get("ticket")
    if not isinstance(ticket, str) or not ticket:
        raise ValueError("请刷新文件列表后重新打开文件")
    if PRIVATE_FILE.search(path) or any(PRIVATE_TEXT.search(s) or privacy.redact(s, secret=ticket) != s
                                        for s in (path, text)):
        raise ValueError("疑似包含凭据或密钥，仅支持本次会话内编辑")
    key, raw = local_file_changes.selected(project, lease, secret, item)
    sha = file_diff.digest(raw)
    if args["sha"] != sha or args["filekey"] != key:
        raise Busy("文件已变化，请重新打开核对")
    version = secrets.token_hex(16)
    data = dict(scope=scope, path=path, version=version, filekey=key, sha=sha, draft=text)
    return version, dpapi_protect(json.dumps(data, ensure_ascii=False).encode(), "SCIAuto Editor")


def _current(db, scope, path, version):
    row = db.execute("SELECT version,payload FROM editor_drafts WHERE scope=? AND path=?", (scope, path)).fetchone()
    if (row["version"] if row else "") != version:
        raise Busy("保留的草稿已在其他窗口更改，请重新打开文件")
    return row


def _read(row, scope, path, version):
    data = json.loads(dpapi_unprotect(row["payload"]))
    if (data.pop("scope"), data["path"], data["version"]) != (scope, path, version):
        raise PermissionError("草稿来源或版本不匹配")
    return data


def _access(library, scope, op, args, snapshot):
    with local_sidebar.preferences(library, write=op in ("keep", "clear")) as db:
        if op == "keep":
            db.execute(DDL)
        elif db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE name='editor_drafts'").fetchone():
            if op == "list":
                return {"drafts": []}
            raise Busy("找不到已保留的草稿")
        if op == "list":
            rows = db.execute("SELECT path,version FROM editor_drafts WHERE scope=? ORDER BY path", (scope,))
            return {"drafts": [dict(row) for row in rows]}
        path, version = args.get("item", args)["path"], args["version"]
        row = _current(db, scope, path, version)
        if op == "read":
            return _read(row, scope, path, version)
        if op == "clear":
            db.execute("DELETE FROM editor_drafts WHERE scope=? AND path=?", (scope, path))
        else:
            version, payload = snapshot
            db.execute("INSERT OR REPLACE INTO editor_drafts VALUES(?,?,?,?)", (scope, path, version, payload))
        return {"path": path, "version": version}


def handle(library, project, chat, op, args):
    _validate(op, args)
    if not _available(library):
        if op == "list":
            return {"available": False}
        raise PermissionError("仅本机 Windows 工作台支持跨启动保留草稿")
    with library.lane_reader(project) as (opened, lease, jobs):
        with opened.transaction() as db:
            opened.authorize(db, lease, "write")
            jobs._chat(db, lease, chat)
        scope = _scope(library, lease, chat)
        snapshot = _snapshot(opened, lease, library.member_key, scope, args) if op == "keep" else None
        result = _access(library, scope, op, args, snapshot)
        opened.check(lease, "write")
        return dict(available=True, project=lease.project, chat=chat, role=lease.role, op=op, **result)
