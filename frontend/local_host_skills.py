"""Versioned skill packages in the current Windows user's host profile."""
import hashlib
import hmac

from workbench import turns
from workbench.project import SkillUnavailable
import local_home_skills as project_skills
import local_host_files
import local_installed_skills
import local_lab_skills as lab
import local_members
import local_sidebar
import local_skill_package

TABLE="host_skill_packages"

def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS host_skill_packages(
        slug TEXT PRIMARY KEY, revision INTEGER NOT NULL, digest TEXT, manifest TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS host_skill_files(
        slug TEXT, path TEXT, content BLOB NOT NULL, PRIMARY KEY(slug,path))""")

def current(db,slug):
    if db is not None and turns.exists(db,TABLE):
        row=db.execute("SELECT revision,digest,manifest FROM host_skill_packages WHERE slug=?",(slug,)).fetchone()
        if row:return tuple(row)
    return 0,None,None

def proof(secret,revision,value):
    return hmac.digest(secret,f"host-skill/{revision}/{value}".encode(),"sha256").hex()

def preview(package,secret,lease,revision):
    result=package.preview(secret,lease)
    return result | {"ticket":proof(secret,revision,result["ticket"]),"revision":revision}

def write_package(db,package,revision):
    db.execute("INSERT OR REPLACE INTO host_skill_packages VALUES(?,?,?,?)",
               (package.slug,revision,package.digest,package.files["SKILL.md"].decode("utf-8-sig")))
    db.execute("DELETE FROM host_skill_files WHERE slug=?",(package.slug,))
    db.executemany("INSERT INTO host_skill_files VALUES(?,?,?)",
                   [(package.slug,name,data) for name,data in package.files.items()])

def inspect_skill(library,key,archive):
    with library.selected(key) as (project,lease,_):
        project.check(lease,"manage")
        package=local_skill_package.parse(archive)
        with local_sidebar.preferences(library) as db:
            revision,digest,_=current(db,package.slug)
            return preview(package,library.member_key,lease,revision) | {"replaces":digest is not None}

def install(library,key,archive,ticket):
    with library.selected(key) as (project,lease,_):
        project.check(lease,"manage")
        package=local_skill_package.parse(archive)
        with local_sidebar.preferences(library,True) as db:
            schema(db)
            revision=current(db,package.slug)[0]
            expected=preview(package,library.member_key,lease,revision)["ticket"]
            if not isinstance(ticket,str) or not hmac.compare_digest(expected.encode(),ticket.encode()):
                raise PermissionError("主机技能或所选工程已改变，请重新预览")
            project.check(lease,"manage")
            write_package(db,package,revision+1)
            return {"slug":package.slug,"revision":revision+1}

def uninstall(library,key,slug,revision):
    with library.selected(key) as (project,lease,_),local_sidebar.preferences(library,True) as db:
        project.check(lease,"manage")
        previous,digest,_=current(db,slug)
        if type(revision) is not int or revision!=previous or not digest:
            raise PermissionError("主机技能已改变，请刷新")
        db.execute("UPDATE host_skill_packages SET revision=revision+1,digest=NULL,manifest=NULL WHERE slug=?",(slug,))
        db.execute("DELETE FROM host_skill_files WHERE slug=?",(slug,))
        return {"slug":slug,"revision":revision+1}

def info(secret,lease,slug,revision,digest,body):
    fields=project_skills.metadata(body)
    stamp=proof(secret,revision,f"{lease.project}/{lease.sid}/{lease.generation}/{slug}/{digest}")
    return dict(slug=slug,label=fields["name"],description=fields.get("description","")[:256],stamp=stamp,
                scope="host",revision=revision,packageDigest=digest,version=fields.get("version",""),
                source=hashlib.sha256(body.encode()).hexdigest())

def rows(library,lease):
    with local_sidebar.preferences(library) as db:
        if db is None or not turns.exists(db,TABLE):return []
        return [lab.card(info(library.member_key,lease,*row),row[-1]) for row in db.execute(
            "SELECT slug,revision,digest,manifest FROM host_skill_packages WHERE digest IS NOT NULL ORDER BY slug")]

def shadows(project,slug):
    try:
        with local_members.scoped(project,f"{project_skills.ROOT}/{slug}") as (fd,key,_,_):
            if any(name.casefold()=="skill.md" for name,_ in local_members.entries(fd)):return True
            with project.transaction() as db:
                released=turns.exists(db,"skill_remainders") and db.execute(
                    "SELECT 1 FROM skill_remainders WHERE slug=? AND directory=?",(slug,key)).fetchone()
            return not released
    except FileNotFoundError:return False
    except (OSError,ValueError):return True

def catalog(library,project,lease):
    items=project_skills.catalog(project,lease,library.member_key,lab.card)
    import local_skill_updates
    origins=local_skill_updates.installed(project,lease)
    for row in items:
        if row["slug"] in origins:row["installReceipt"]=origins[row["slug"]]
    seen={row["slug"] for row in items}
    host=rows(library,lease)
    for row in host:
        if row["slug"] not in seen and not shadows(project,row["slug"]):
            items.append(row)
            seen.add(row["slug"])
    installed = local_installed_skills.inventory(library,lease)
    shadowed = []
    for row in installed:
        if not row["invocable"]:
            continue
        if row["slug"] not in seen and not shadows(project, row["slug"]):
            items.append(row)
            seen.add(row["slug"])
        else:
            shadowed.append(row)
    project.check(lease)
    return {"items":items,"referenceSkills":[r for r in installed if not r["invocable"]],"shadowedSkills":shadowed,"hostSkills":host,"canInstall":lease.role in ("owner","editor"),"canManageHost":lease.role=="owner"}


def host_only_catalog(library):
    return local_installed_skills.rows(library, None)


def resolved(library,project,lease,slug):
    if not project_skills.SLUG.fullmatch(slug):raise ValueError("技能名称无效")
    if not shadows(project,slug):
        import local_skill_updates as updates
        matches=[s for s,origin in updates.installed(project,lease).items() if slug in updates.aliases(origin)]
        if len(matches)>1:raise ValueError("技能别名有多个来源，请选择具体名称")
        if matches:slug=matches[0]
    if shadows(project,slug):
        row, body = project_skills.skill(project,lease,library.member_key,slug)
        return lab.card(row,body),body
    with local_sidebar.preferences(library) as db:
        revision,digest,body=current(db,slug)
    if digest is not None:
        project.check(lease)
        return lab.card(info(library.member_key,lease,slug,revision,digest,body),body),body
    row, body = local_installed_skills.lookup(library, lease, slug)
    project.check(lease)
    return row, body

def file_tree(paths,root,stamp):
    entries={}
    for path,size in paths:
        parts=path.split("/")
        for i,name in enumerate(parts,1):
            key=root+"/"+"/".join(parts[:i])
            folder=i<len(parts)
            entries[key]=dict(name=name,path=key,directory=folder,size=0 if folder else size,ticket=stamp+":"+key)
    return [entries[key] for key in sorted(entries)]

def detail(library,project,lease,row,body):
    if row.get("origin") == "local-installed":
        return local_installed_skills.detail(row, body)
    slug=row["slug"];root="host-skills/"+slug
    with local_sidebar.preferences(library) as db:
        check_current(db,row)
        paths=list(db.execute("SELECT path,length(content) FROM host_skill_files WHERE slug=? ORDER BY path",(slug,)))
    fields=project_skills.metadata(body)
    return dict(slug=slug,root=root,version=row["version"],overview=lab.overview(body),body=lab.skill_markdown(body),
                example=fields.get("example",""),license=fields.get("license",""),fileCount=len(paths),
                sizeBytes=sum(r[1] for r in paths),truncated=False,files=file_tree(paths,root,row["stamp"]))

def check_current(db,row):
    if current(db,row["slug"])[0]!=row["revision"]:raise PermissionError("主机技能版本已改变，请重新打开")

def file(library,row,item):
    if row.get("origin") == "local-installed":
        return local_installed_skills.file_preview(row, item)
    prefix="host-skills/"+row["slug"]+"/"
    path=item.get("path","") if isinstance(item,dict) else ""
    if not path.startswith(prefix):raise PermissionError("请选择当前技能文件")
    with local_sidebar.preferences(library) as db:
        check_current(db,row)
        result=db.execute("SELECT content FROM host_skill_files WHERE slug=? AND path=?",(row["slug"],path[len(prefix):])).fetchone()
    if result is None:raise FileNotFoundError("技能包内没有此文件")
    data=result[0]
    mime=local_host_files.image_type(data[:local_members.LIMIT])
    if mime and len(data)<=local_host_files.IMAGE_LIMIT:
        import base64
        return dict(kind="image",mime=mime,base64=base64.b64encode(data).decode("ascii"),size=len(data))
    return local_host_files.text_preview(data[:local_members.LIMIT],len(data))
