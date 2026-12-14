"""Bind a disk edit to the project member actually opened by this editor."""
from collections import OrderedDict
from hashlib import sha256
from threading import Lock
import hmac
import json
from pathlib import Path

import local_edit_conflict
import local_file_changes as changes
import local_members as members
from workbench import file_diff
from workbench.manuscript_io import check_path

_legacy_reads=OrderedDict()
_reads_lock=Lock()


def legacy_address(desk,kind,rev):
    return desk.secret,desk.project.id,desk.lease.sid,desk.lease.generation,desk.chat,kind,rev


TABLE = """CREATE TABLE IF NOT EXISTS manuscript_workspace_links (
    scope TEXT, kind TEXT, rev INTEGER, path TEXT, filekey TEXT, sha TEXT, PRIMARY KEY(scope,kind))"""


def scope(desk, kind):
    return "" if kind == "bib" else desk.chat


def linked(db, desk, kind):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='manuscript_workspace_links'").fetchone():
        return None
    return db.execute("SELECT rev,path,filekey,sha FROM manuscript_workspace_links WHERE scope=? AND kind=?",
                      (scope(desk,kind),kind)).fetchone()


_SKIP_DISCOVER_DIRS = frozenset(
    {".git", ".sciauto", "uploads", "node_modules", "__pycache__", ".venv", "venv", "build", "dist"}
)
_PREFERRED_SUBDIRS = ("paper", "manuscript", "tex", "docs", "src", "article")


def discover(desk, kind):
    root = Path(desk.project.path)
    preferred = ("references.bib","refs.bib","main.bib","bibliography.bib") if kind=="bib" else tuple(
        name+"."+kind for name in ("main","manuscript","paper","article"))
    for name in dict.fromkeys((*preferred, *(p.name for p in sorted(root.glob("*."+kind))))):
        path=root/name
        if path.is_file() and not path.is_symlink():
            try:
                check_path(root, name, write=False)
                return name
            except Exception:
                continue

    subdirs: list[Path] = []
    seen_dirs: set[str] = set()
    for dname in _PREFERRED_SUBDIRS:
        sub = root / dname
        if sub.is_dir() and not sub.is_symlink():
            subdirs.append(sub)
            seen_dirs.add(dname.lower())
    try:
        for child in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if (
                child.is_dir()
                and not child.is_symlink()
                and not child.name.startswith(".")
                and child.name.lower() not in _SKIP_DISCOVER_DIRS
                and child.name.lower() not in seen_dirs
            ):
                subdirs.append(child)
    except OSError:
        pass

    for sub in subdirs:
        candidates = list(dict.fromkeys((*preferred, *(p.name for p in sorted(sub.glob("*." + kind))))))
        for leaf in candidates:
            target = sub / leaf
            if target.is_file() and not target.is_symlink():
                rel = f"{sub.name}/{leaf}"
                try:
                    check_path(root, rel, write=False)
                    return rel
                except Exception:
                    continue
    return ""


def proof(desk, kind, rev, path, key, digest):
    fields = [desk.project.id, desk.chat, kind, rev, path, key, digest]
    stamp = hmac.digest(desk.secret,json.dumps(fields).encode(),"sha256").hex()
    return dict(path=path,filekey=key,sha=digest,stamp=stamp)


def observe(db, desk, kind, state, selected=None):
    row=linked(db,desk,kind)
    path=selected if selected is not None else (row["path"] if row and row["path"] else discover(desk,kind))
    key=digest=""
    if path:
        check_path(desk.project.path,path,write=False)
        try:
            with members.scoped(desk.project,path) as (fd,key,directory,stat):
                if directory: raise local_edit_conflict.ChangedFile()
                raw=members.read_text(fd,stat,limit=file_diff.MAX_EDIT_BYTES)
                digest=sha256(raw).hexdigest()
                source=raw.decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n")
                state=dict(state,source=source,workspaceFile=path,workspaceDirty=bool(state["rev"] and state["source"].replace("\r\n","\n").replace("\r","\n")!=source))
        except FileNotFoundError:
            if selected is not None: raise local_edit_conflict.ChangedFile() from None
            state=dict(state,workspaceFile=path,workspaceMissing=True)
    token=proof(desk,kind,state["rev"],path,key,digest)
    if selected is None:
        with _reads_lock:
            _legacy_reads.setdefault(legacy_address(desk,kind,state["rev"]),token)
            if len(_legacy_reads)>4096:
                _legacy_reads.popitem(last=False)
    return dict(state,workspace=token) if path else state


def verify_saved(db, desk, kind, state):
    row = linked(db, desk, kind)
    if not row or not row["path"]:
        return None
    current = observe(db, desk, kind, state, selected=row["path"])
    binding = current["workspace"]
    if current.get("workspaceDirty") or any(binding[key] != row[key] for key in ("path", "filekey", "sha")):
        raise local_edit_conflict.ChangedFile()
    return binding


def expected(db,desk,kind,rev,token):
    if token is not None:
        if not isinstance(token,dict): raise local_edit_conflict.ChangedFile()
        path,key,digest=(token.get(k) for k in ("path","filekey","sha"))
        if not all(isinstance(x,str) for x in (path,key,digest)): raise local_edit_conflict.ChangedFile()
        if token!=proof(desk,kind,rev,path,key,digest): raise local_edit_conflict.ChangedFile()
        return path,key,digest
    row=linked(db,desk,kind)
    if row and row["rev"]==rev:
        return row["path"],row["filekey"],row["sha"]
    with _reads_lock:
        cached=_legacy_reads.get(legacy_address(desk,kind,rev))
    if cached is not None:
        return expected(db,desk,kind,rev,cached)
    if discover(desk,kind): raise local_edit_conflict.ChangedFile()
    return "","",""


def sync(db,desk,kind,base,rev,source,token):
    path,key,digest=expected(db,desk,kind,base,token)
    if not path:
        if discover(desk,kind): raise local_edit_conflict.ChangedFile()
        return None
    check_path(desk.project.path,path,write=True)
    try:
        fd,before=desk.file_handles.enter_context(changes.writable(desk.project,path,key))
    except (FileNotFoundError,members.ChangedReference):
        raise local_edit_conflict.ChangedFile() from None
    if sha256(before).hexdigest()!=digest: raise local_edit_conflict.ChangedFile()
    after=file_diff.encoded_large(before,source)
    if before!=after:
        changes.write_checked(fd,before,after)
        desk.rollback_files.callback(changes.write_checked,fd,after,before)
    digest=sha256(after).hexdigest()
    db.execute(TABLE)
    db.execute("INSERT OR REPLACE INTO manuscript_workspace_links VALUES(?,?,?,?,?,?)",
               (scope(desk,kind),kind,rev,path,key,digest))
    return proof(desk,kind,rev,path,key,digest)
