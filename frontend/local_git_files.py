"""Read the two sides of a version comparison, with raw-byte identities."""
import hashlib
import os
import re
from collections import namedtuple
from contextlib import contextmanager

from local_git_view import check_layout, command, command_bytes, read_changes, ref_state, visible
from local_members import scoped, parts
from workbench.file_diff import digest

LIMIT = 65536
MAX_DIFF_BYTES = 16 * 1024 * 1024
CONFLICTS = {"DD","AU","UD","UA","DU","AA","UU"}
ABSENT = {"kind":"missing"}
_Entry = namedtuple("_Entry", "mode oid size")
_REGULAR = {"100644", "100755"}


def content(data):
    meta={"sha":digest(data),"size":len(data)}
    if b"\0" not in data:
        try:
            return dict(meta,kind="text",text=data.decode("utf8"))
        except UnicodeDecodeError:
            pass
    return dict(meta,kind="binary")


def large_digest(fd):
    sha=hashlib.sha256()
    for chunk in iter(lambda:os.read(fd,1024*1024),b""):
        sha.update(chunk)
    return {"sha":sha.hexdigest()}


def bounded(size,reader,identity,*,limit=LIMIT):
    if size>limit:return {"kind":"large","size":size,**identity()}
    data=reader()
    if len(data)!=size:raise ValueError("读取时文件已变化，请重新保存快照")
    return content(data)


def working(project,path,*,limit=MAX_DIFF_BYTES):
    try:
        with scoped(project,path) as (fd,_,directory,stat):
            if directory:return {"kind":"directory"}
            return bounded(stat.st_size,lambda:os.read(fd,limit+1),lambda:large_digest(fd),limit=limit)
    except FileNotFoundError:
        return ABSENT


def _controls(path):
    names=path.split("/")
    return [":(literal)"+"/".join([*names[:i],".sciauto"]) for i in range(1,len(names))]


def _batches(selectors):
    # Bound both command-line bytes and the number of returned control entries.
    batch=set()
    used=0
    for selector in selectors:
        size=len(selector.encode("utf8"))+1
        if size>8000:raise ValueError("Git 文件路径过长")
        if len(batch)==128 or used+size>8000:
            yield batch
            batch=set()
            used=0
        batch.add(selector)
        used+=size
    if batch:yield batch


def _hidden_controls(root,revisions,selectors):
    hidden=set()
    for batch in _batches(selectors):
        for rev in revisions:
            if not rev:continue
            raw=command_bytes(root,"ls-tree","-z",rev,"--",*sorted(batch))
            for line in raw.rstrip(b"\0").split(b"\0") if raw else ():
                _,name=line.split(b"\t",1)
                marker=":(literal)"+name.decode("utf8")
                if marker not in batch:raise ValueError("Git 工程边界路径不匹配")
                hidden.add(marker)
    return hidden


def _visible_paths(root,left,right,raw):
    paths=[p for p in raw.split("\0") if p and visible(root,p)]
    selectors=dict.fromkeys(s for path in paths for s in _controls(path))
    hidden=_hidden_controls(root,(left,right),selectors)
    return [p for p in paths if hidden.isdisjoint(_controls(p)) and visible(root,p)]


def _entry(root,revision,path):
    if not revision:return None
    # Fetch size, mode, object id and all historical project boundaries together.
    raw=command_bytes(root,"ls-tree","-l","-z",revision,"--",":(literal)"+path,*_controls(path))
    if not raw:return None
    metadata,name=raw.removesuffix(b"\0").split(b"\t",1)
    if name!=path.encode("utf8"):raise ValueError("文件属于独立工程或 Git 路径不匹配")
    mode,_,oid,size=metadata.decode("ascii").split()
    return _Entry(mode,oid,size)


def _read_entry(root,path,entry,limit):
    # The immutable tree cannot change, but the live project boundary can.
    checked_path(root,path)
    if not entry:return ABSENT
    mode,oid,size=entry
    if mode not in _REGULAR:return {"kind":"special","oid":oid}
    size=int(size)
    result=bounded(size,lambda:command_bytes(root,"cat-file","blob",oid),lambda:{"oid":oid},limit=limit)
    checked_path(root,path)
    return result


def tree_file(root,revision,path,*,limit=MAX_DIFF_BYTES):
    checked_path(root,path)
    return _read_entry(root,path,_entry(root,revision,path),limit)


@contextmanager
def repository(project):
    with scoped(project,""),scoped(project,".git"):
        check_layout(project.path)
        yield project.path


def changed_trees(root,left,right):
    if left and right:
        raw=command(root,"diff-tree","--no-commit-id","--name-only","--no-renames","-r","-z",left,right,"--")
    else:
        raw=command(root,"ls-tree","-r","--name-only","-z",left or right,"--")
    return _visible_paths(root,left,right,raw)


def checked_path(root,path):
    parts(path)
    if not visible(root,path):raise ValueError("文件不在当前工程的可见范围")


def names(changes):
    result={}
    for change in changes:
        result[change["path"]]=change["xy"]
        if change.get("from"):result.setdefault(change["from"],"D ")
    return result


def current_state(root):
    return ref_state(root)[1]["hash"],names(read_changes(root))


def pair(project,base,path,status,*,limit=MAX_DIFF_BYTES):
    checked_path(project.path,path)
    before=tree_file(project.path,base,path,limit=limit)
    after=working(project,path,limit=limit)
    if status in CONFLICTS:after=dict(after,conflict=status)
    return {"before":before,"after":after}


def limits(paths):
    if len(paths)>1024:raise ValueError("快照超过 1024 个变更文件")


def capture(project):
    with repository(project) as root:
        base,changes=current_state(root)
        limits(changes)
        files={}
        used=0
        for path,status in sorted(changes.items()):
            change=pair(project,base,path,status,limit=LIMIT)
            used+=sum(len(v.get("text","").encode("utf8")) for v in change.values())
            if used>32*1024*1024:raise ValueError("快照文本合计超过 32 MiB")
            files[path]=change
        if (base,changes)!=current_state(root):raise ValueError("读取期间 Git 状态改变，请重新保存快照")
        for path,expected in files.items():
            if working(project,path,limit=LIMIT)!={k:v for k,v in expected["after"].items() if k!="conflict"}:
                raise ValueError("读取期间工程文件改变，请重新保存快照")
        return {"base":base,"files":files}


def resolved_commit(root,revision):
    if not isinstance(revision,str) or not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})",revision):
        raise ValueError("请选择历史中已有的提交")
    refs=command(root,"for-each-ref","--count=1","--contains="+revision,"--format=%(refname)","refs/heads","refs/remotes","refs/tags")
    if not refs and command(root,"rev-list","-1",revision,"--not","HEAD","--").strip():
        raise ValueError("提交不在工程历史中")
    return command(root,"rev-list","--parents","-n","1",revision,"--").split()


def _mode_change(before,after):
    return (before and after and before.oid==after.oid
            and {before.mode,after.mode}==_REGULAR)


def _selected(root,base,commit,path):
    checked_path(root,path)
    before=_entry(root,base,path)
    after=_entry(root,commit,path)
    # Recursive, no-rename diffs include changed leaves, never two directory trees.
    if before==after or not any(row and row.mode!="040000" for row in (before,after)):
        raise ValueError("所选文件不在这次比较中")
    old=_read_entry(root,path,before,MAX_DIFF_BYTES)
    if _mode_change(before,after):
        return old,dict(old)
    return old,_read_entry(root,path,after,MAX_DIFF_BYTES)


def historical(project,revision,path):
    with repository(project) as root:
        commit,*parents=resolved_commit(root,revision)
        base=next(iter(parents),None)
        if path:return _selected(root,base,commit,path)
        target=[base,commit] if base else ["--root",commit]
        raw=command(root,"diff-tree","--no-commit-id","--name-only","--no-renames","-r","-z",*target,"--")
        return {"paths":_visible_paths(root,base,commit,raw),"base":base,"revision":commit}


def require_path(path,paths):
    if path not in paths:raise ValueError("所选文件不在这次比较中")
