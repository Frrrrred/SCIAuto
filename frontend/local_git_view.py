"""Read the registered project's own Git worktree and commit graph."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
from workbench.event_log import is_reparse_or_link
import shutil
import subprocess

from local_members import scoped


PAGE = 40


_LOCAL_FILTERS = ("lfs", "nbstripout")
_FILTER_SETTINGS = {"clean": "", "smudge": "", "process": "", "required": "false"}

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_NULL_HOOKS = "NUL" if os.name == "nt" else os.devnull


def command_bytes(root, *args, allowed=(0,), read_profile=False):
    git = shutil.which("git")
    if not git:
        raise ValueError("本机未找到 Git")
    env = {key:value for key,value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
    if not read_profile:env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM="1")
    cmd = [git,"--no-pager","--no-optional-locks","--no-replace-objects","--git-dir",str(root/".git"),
           "--work-tree",str(root),"-c","core.fsmonitor=false","-c",f"core.hooksPath={_NULL_HOOKS}",
           "-c","protocol.allow=never"]
    for driver in _LOCAL_FILTERS:
        for key, value in _FILTER_SETTINGS.items():
            cmd.extend(["-c", f"filter.{driver}.{key}={value}"])
    cmd.extend(args)
    try:
        result = subprocess.run(cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                                creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("读取 Git 超时，请刷新") from exc
    if result.returncode not in allowed:
        raise ValueError("Git 无法读取工程中的版本记录")
    return result.stdout


def command(root,*args,**options):
    return command_bytes(root,*args,**options).decode("utf8","replace")


def _is_safe_filter_key(key: str) -> bool:
    parts = key.split(".")
    return len(parts) == 3 and parts[0] == "filter" and parts[1] in _LOCAL_FILTERS and parts[2] in _FILTER_SETTINGS


def check_layout(root,directory=None):
    directory=directory or root/".git"
    for name in ("","config","HEAD","index","objects","objects/info","refs","packed-refs"):
        item=directory/name
        if is_reparse_or_link(item):
            raise ValueError("Git 目录引用了外部路径")
    if not directory.is_dir():
        raise ValueError("需要位于本工程内的 Git 目录")
    if any((directory/name).exists() for name in ("objects/info/alternates","objects/info/http-alternates")):
        raise ValueError("当前 Git 目录引用了外部存储")
    if (directory/"commondir").exists():
        if is_reparse_or_link(directory/"commondir"):
            raise ValueError("当前 Git 目录引用了外部存储")
        common_rel = (directory/"commondir").read_text("utf8").strip()
        common_dir = (directory / common_rel).resolve()
        if not common_dir.is_relative_to(root.resolve()):
            raise ValueError("当前 Git 目录引用了外部存储")
    keys=command(root,"config","--no-includes","--file",str(directory/"config"),"--name-only","--list").splitlines()
    if any(key.startswith(("include.","includeif.")) or (key.startswith("filter.") and not _is_safe_filter_key(key)) for key in keys):
        raise ValueError("当前仓库配置包含外部配置或文件过滤器")


def visible(root,name):
    parts=Path(name).parts
    if not parts or any(part.casefold() in (".git",".sciauto","..") for part in parts):
        return False
    folder=root
    for part in parts:
        folder=folder/part
        if is_reparse_or_link(folder) or (folder.is_dir() and (folder.is_symlink() or (folder/".sciauto").exists())):
            return False
    return True


def submodule_directory(root,folder):
    marker=folder/".git"
    if is_reparse_or_link(marker):raise ValueError("子模块目录不在本工程范围")
    if marker.is_dir():return marker
    target=marker.read_text("utf8").strip()
    if not target.startswith("gitdir: "):raise ValueError("子模块 Git 目录无效")
    directory=(folder/target[8:]).resolve()
    if not directory.is_relative_to((root/".git/modules").resolve()):raise ValueError("子模块 Git 目录不在本工程范围")
    return directory


def submodule_scope(root):
    index=command(root,"ls-files","--stage","-z","--")
    excluded=[]
    for entry in index.split("\0"):
        if not entry.startswith("160000 "):continue
        name=entry.split("\t",1)[1]
        if not visible(root,name):
            excluded.append(":(exclude,literal)"+name)
            continue
        folder=root/name
        if (folder/".git").exists():check_layout(root,submodule_directory(root,folder))
    return excluded


def status_options(root):
    # Preserve Git's effective ignore and normalization settings without loading external drivers.
    keys=r"^core\.(excludesfile|attributesfile|autocrlf|eol|safecrlf|filemode|ignorecase|symlinks)$"
    raw=command(root,"config","--null","--get-regexp",keys,allowed=(0,1),read_profile=True)
    options=[]
    for item in raw.split("\0"):
        if item:
            key,_,value=item.partition("\n")
            options.extend(["-c",key+"="+value])
    return options


def read_changes(root):
    raw=command(root,*status_options(root),"status","--porcelain=v1","-z","--untracked-files=all","--renames",
                "--ignore-submodules=none","--",".",":(exclude,icase).sciauto",*submodule_scope(root))
    fields=iter(raw.rstrip("\0").split("\0")) if raw else iter(())
    changes=[]
    for field in fields:
        xy,path=field[:2],field[3:]
        old=next(fields) if "R" in xy or "C" in xy else None
        if visible(root,path) and (old is None or visible(root,old)):
            changes.append({"path":path,"xy":xy,"from":old})
    return changes


def ref_state(root):
    # Resolve the active ref and its upstream in the same enumeration as its tip.
    rows=command(root,"for-each-ref","--format=%(objectname)%00%(refname)%00%(HEAD)%00%(upstream)",
                 "refs/heads","refs/remotes","refs/tags")
    refs={}
    head=None
    upstream=""
    for line in rows.split("\n"):
        if not line:continue
        oid,name,marker,target=line.split("\0")
        refs[name]=oid
        if marker=="*":
            head={"branch":name.removeprefix("refs/heads/"),"hash":oid}
            upstream=target
    # An unborn or detached HEAD has no matching branch row.
    return refs,head or current(root,refs),upstream


def current(root,refs):
    ref=command(root,"symbolic-ref","--quiet","HEAD",allowed=(0,1)).strip()
    if ref:
        return {"branch":ref.removeprefix("refs/heads/"),"hash":refs.get(ref)}
    return {"branch":None,"hash":command(root,"rev-parse","--verify","HEAD^{commit}").strip()}


def selected_tips(scope,head,refs):
    head_oid=[head["hash"]] if head["hash"] else []
    if scope=="auto":return head_oid
    if scope=="all":return ["--branches","--remotes","--tags",*head_oid] if refs else head_oid
    if scope in refs and scope.startswith("refs/heads/"):return [refs[scope]]
    raise ValueError("请选择现有的本地分支")


def tracking(root,head,refs,name):
    if not name:return {}
    if name not in refs:return {"upstream":name,"upstreamGone":True}
    counts=command(root,"rev-list","--left-right","--count",head["hash"]+"..."+refs[name],"--").split()
    return {"upstream":name,"ahead":int(counts[0]),"behind":int(counts[1])}


def work_state(root):
    files=(("MERGE_HEAD","merge"),("rebase-merge","rebase"),("rebase-apply","rebase"),
           ("CHERRY_PICK_HEAD","cherry-pick"),("REVERT_HEAD","revert"))
    return next((state for name,state in files if (root/".git"/name).exists()),None)


def page_args(skip,anchor):
    if type(skip) is not int or skip<0 or skip>2147483647:
        raise ValueError("历史页码无效")
    if not isinstance(anchor,str) or (skip and not anchor):
        raise ValueError("请刷新后继续读取历史")


def read_commits(root,tips,skip):
    if not tips:return [],False
    raw=command(root,"log","--topo-order","-z","--format=%H%x00%P%x00%an%x00%aI%x00%s%x00%D",
                "--decorate=full",f"--skip={skip}",f"--max-count={PAGE+1}",*tips,"--")
    fields=raw.removesuffix("\0").split("\0") if raw else []
    rows=[]
    for i in range(0,len(fields),6):
        oid,parents,author,date,message,decoration=fields[i:i+6]
        refs=[ref.removeprefix("HEAD -> ").removeprefix("tag: ") for ref in decoration.split(", ") if ref]
        rows.append(dict(hash=oid,parents=parents.split(),author=author,date=date,message=message,refs=refs))
    return rows[:PAGE],len(rows)>PAGE


def _first_page(root,tips,head,refs,upstream):
    # Keep submodule checks adjacent to status. Join both history readers
    # before comparing references or releasing the project's scoped handles.
    with ThreadPoolExecutor(max_workers=2) as readers:
        history=readers.submit(read_commits,root,tips,0)
        progress=readers.submit(tracking,root,head,refs,upstream)
        changes=read_changes(root)
        rows,more=history.result()
        return rows,more,changes,progress.result()


def snapshot(root,scope,skip,anchor):
    check_layout(root)
    refs,head,upstream=ref_state(root)
    stamp=hashlib.sha256(json.dumps([scope,head,refs],sort_keys=True).encode()).hexdigest()
    if anchor and anchor!=stamp:raise ValueError("分支或提交已改变，请刷新")
    tips=selected_tips(scope,head,refs)
    if skip:
        rows,more=read_commits(root,tips,skip)
        changes=[]
        progress=tracking(root,head,refs,upstream)
    else:
        rows,more,changes,progress=_first_page(root,tips,head,refs,upstream)
    if ref_state(root)!=(refs,head,upstream):raise ValueError("读取期间分支已改变，请刷新")
    branches=[{"ref":name,"hash":oid} for name,oid in refs.items() if name.startswith("refs/heads/")]
    return dict(repo=True,head=head|progress,state=work_state(root),branches=branches,changes=changes,commits=rows,hasMore=more,anchor=stamp)


def inspect(project,lease,scope,skip,anchor):
    project.check(lease,"read");page_args(skip,anchor)
    with scoped(project,""):
        if not os.path.lexists(project.path/".git"):return {"repo":False}
        with scoped(project,".git"):
            result=snapshot(project.path,scope,skip,anchor)
        project.check(lease,"read")
        return result
