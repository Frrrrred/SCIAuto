"""Three-way updates for commit-pinned project skills. Local edits remain owned by the researcher."""
from contextlib import ExitStack
import hashlib
import hmac
import json
import os
from uuid import uuid4

import local_members as fs
import local_skill_origin as origins
import local_skill_store as store
import local_skill_package as packages
from sciauto import fs_atomic
from workbench.file_handles import DELETE,DIRECTORY,READ,open_at

def digest(data):return hashlib.sha256(data).hexdigest()


def working_tree(project, lease, slug):
    path=".agents/skills/"+slug
    if not (project.path/path).exists():return {},None
    files={}
    def visit(fd,prefix):
        for name,_ in fs.entries(fd):
            if name in (".",".."):continue
            rel=prefix+name
            fs.parts(rel)
            with fs.child_fd(fd,name) as child:
                _,folder,stat=fs.member_info(child,project)
                if folder:
                    fs.check_child_project(child)
                    visit(child,rel+"/")
                else:
                    if stat.st_size>packages.EXPANDED_BYTES:raise ValueError("用户文件超出技能更新容量")
                    with os.fdopen(os.dup(child),"rb") as stream:files[rel]=stream.read()
    with fs.scoped(project,path) as (fd,key,_,_):
        visit(fd,"")
        return files,origins.read(project,lease,slug,key)


def compare(base,local,new):
    updates,conflicts,retained={},[],[]
    for path in sorted(set(base)|set(local)|set(new)):
        old=base.get(path)
        current=digest(local[path]) if path in local else None
        incoming=digest(new[path]) if path in new else None
        if current==old: value=new.get(path)
        elif incoming==old or current==incoming:
            value=local.get(path)
            if current!=old:retained.append(path)
        else:
            conflicts.append(path);value=local.get(path)
        if value is not None:updates[path]=value
    return updates,conflicts,retained


def installed(project,lease):
    parent=project.path/".agents/skills"
    if not parent.is_dir():return {}
    result={}
    with fs.scoped(project,".agents/skills") as (fd,_,_,_):
        for name,flags in fs.entries(fd):
            if name in (".","..") or not packages.skills.SLUG.fullmatch(name):continue
            with fs.child_fd(fd,name) as child:
                key,folder,_=fs.member_info(child,project)
                origin=origins.read(project,lease,name,key) if folder else None
                if origin:result[name]=origin
    return result


def aliases(origin):
    return [s.strip() for s in str((origin.get("capability") or {}).get("aliases") or "").split(",") if packages.skills.SLUG.fullmatch(s.strip())]


def inspection(project,lease,package,secret):
    basic=package.preview(secret,lease)
    manifest=(package.origin or {}).get("capability",{})
    candidates=[]
    for slug,record in installed(project,lease).items():
        cap=record.get("capability") or {}
        if slug!=package.slug and manifest.get("capability") and cap.get("capability")==manifest["capability"]:
            candidates.append(dict(slug=slug,comparisons={k:bool(manifest.get(k) and manifest[k]==cap.get(k)) for k in ("outputs","state","permissions")},origin=record["commit"]))
    basic.update(mergeCandidates=candidates,aliases=aliases(package.origin or {}))
    files,origin=working_tree(project,lease,package.slug)
    if not files and origin is None:return basic,package.files
    if not origin or not origin.get("files") or any(origin.get(k)!=package.origin.get(k) for k in ("repository","directory")):
        return dict(basic,conflicts=["source_ownership"],retained=sorted(files)),files
    result,conflicts,retained=compare({r["path"]:r["sha256"] for r in origin["files"]},files,package.files)
    version=json.dumps([origin,{k:digest(v) for k,v in sorted(files.items())}],sort_keys=True).encode()
    token=hmac.digest(secret,basic["ticket"].encode()+version,"sha256").hex()
    return dict(basic,ticket=token,previous=origin["commit"],conflicts=conflicts,retained=retained),result


def recover_swap(project,lease,slug):
    """Resolve a previously interrupted two-rename update under the project update lock."""
    with project.transaction() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='skill_swaps'").fetchone():return
        row=db.execute("SELECT old_key,new_key,backup FROM skill_swaps WHERE slug=?",(slug,)).fetchone()
    if not row:return
    import re
    old_key,new_key,backup=row
    if not re.fullmatch("skill-previous-[0-9a-f]{32}",backup):raise ValueError("技能恢复记录无效")
    project.check(lease,"write")
    with fs.scoped(project,"") as (root,_,_,_),fs.child_fd(root,".sciauto",7) as control,ExitStack() as stack:
        if origins.identity(control)!=project.control_key:raise PermissionError("工程目录已改变")
        parent=store.skills_folder(stack,project,root)
        try:
            with fs.child_fd(parent,slug) as current:found=origins.identity(current)
        except FileNotFoundError:found=None
        if found is None:
            with open_at(control,backup,READ|DELETE,1,DIRECTORY) as old:
                if origins.identity(old)!=old_key:raise PermissionError("待恢复技能目录已改变")
                store.publish(old,parent,slug)
        elif found not in (old_key,new_key):
            raise ValueError("技能目录已被替换，请核对保留的旧版本")
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute("DELETE FROM skill_swaps WHERE slug=? AND backup=?",(slug,backup))


def update(project,lease,package,secret,ticket):
    root=project.path
    with fs_atomic.cross_process_lock(root/".sciauto/skill-update"):
        recover_swap(project,lease,package.slug)
        view,files=inspection(project,lease,package,secret)
        if view.get("conflicts"):raise ValueError("技能升级存在冲突："+", ".join(view["conflicts"]))
        if not hmac.compare_digest(str(ticket),view["ticket"]):
            if view.get("previous")==package.origin["commit"]:raise FileExistsError(package.slug)
            raise PermissionError("请重新预览当前工程技能")
        if "previous" not in view:return store.install(project,lease,package)
        return swap(project,lease,package.slug,files,package)


def swap(project,lease,slug,files,package=None):
    with fs.scoped(project,"") as (root,_,_,_),fs.child_fd(root,".sciauto",7) as control,ExitStack() as stack:
        if origins.identity(control)!=project.control_key:raise PermissionError("工程控制目录已改变")
        parent=store.skills_folder(stack,project,root)
        with store.stage_under(control) as (stage,cleanup):
            store.copy_files(stage,files)
            if package:commit=stack.enter_context(origins.prepared(project,lease,stage,package))
            backup="skill-previous-"+uuid4().hex
            with fs.child_fd(parent,slug) as current,project.transaction(write=True) as journal:
                project.authorize(journal,lease,"write")
                journal.execute("CREATE TABLE IF NOT EXISTS skill_swaps(slug TEXT PRIMARY KEY,old_key TEXT,new_key TEXT,backup TEXT)")
                journal.execute("INSERT INTO skill_swaps VALUES(?,?,?,?)",(slug,origins.identity(current),origins.identity(stage),backup))
            with open_at(parent,slug,READ|DELETE,1,DIRECTORY) as old,project.transaction(write=True) as db:
                project.authorize(db,lease,"write")
                store.publish(old,control,backup)
                try:
                    if files:
                        store.publish(stage,parent,slug)
                        cleanup.pop_all()
                except BaseException:
                    store.publish(old,parent,slug)
                    raise
                if package:commit()
                elif files and not any(path.casefold()=="skill.md" for path in files):
                    db.execute("CREATE TABLE IF NOT EXISTS skill_remainders(slug TEXT,directory TEXT,PRIMARY KEY(slug,directory))")
                    db.execute("INSERT OR REPLACE INTO skill_remainders VALUES(?,?)",(slug,origins.identity(stage)))
                db.execute("DELETE FROM skill_swaps WHERE slug=? AND backup=?",(slug,backup))
                # Keep the complete prior snapshot if user files were concurrently edited.
            return dict(slug=slug,retained=sorted(files) if not package else [],previousSnapshot=backup)


def uninstall(project,lease,slug,expected):
    import re
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*",slug):raise ValueError("无效技能")
    with fs_atomic.cross_process_lock(project.path/".sciauto/skill-update"):
        recover_swap(project,lease,slug)
        local,origin=working_tree(project,lease,slug)
        if not origin or not origin.get("files") or origin.get("commit")!=expected:raise ValueError("安装来源或基线未核实")
        base={r["path"]:r["sha256"] for r in origin["files"]}
        kept={k:v for k,v in local.items() if digest(v)!=base.get(k)}
        return swap(project,lease,slug,kept)
