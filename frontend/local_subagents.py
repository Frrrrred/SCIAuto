"""Store scoped subagent definitions. Reading and saving a definition never starts a service."""
import hashlib
import json
from workbench.event_log import host_control_write_scope, record_host_file_digest, is_reparse_or_link
import re
import sqlite3
import unicodedata
from urllib.parse import urlsplit
from uuid import uuid4

from workbench.project import Busy

FIELDS = {"name","description","prompt","skills","mcpServers"}
SERVER = re.compile(r"[A-Za-z0-9_-]{1,64}")
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
TOKEN = re.compile(r"[a-f0-9]{32}")
SCHEMA = """CREATE TABLE IF NOT EXISTS subagent_profiles(
    filename TEXT PRIMARY KEY, name_key TEXT NOT NULL UNIQUE, version TEXT NOT NULL, fields TEXT NOT NULL)"""


class InvalidProfile(ValueError):
    pass


def ensure(condition, message):
    if not condition:
        raise InvalidProfile(message)


def text(value, limit):
    ensure(isinstance(value,str), "字段需要文本")
    ensure(value.strip() and "\x00" not in value, "字段不可为空或含空字符")
    ensure(len(value.encode("utf-16-le")) <= 2*limit, "字段长度超过上限")
    return value


def sequence(value, limit):
    ensure(isinstance(value,list) and len(value)<=limit,"列表格式或数量无效")
    return value


def distinct(items):
    ensure(len(set(items))==len(items), "条目重复")


def pairs(value):
    ensure(isinstance(value,dict) and len(value)<=64, "环境变量或请求头格式无效")
    for key,item in value.items():
        text(key,256)
        text(item,4096)


def connection(cfg):
    ensure(isinstance(cfg,dict), "服务器配置格式无效")
    kind=cfg.get("type")
    if kind=="stdio":
        ensure(cfg.keys()<={"type","command","args","env"}, "未知的命令字段")
        text(cfg.get("command"),2048)
        for arg in sequence(cfg.get("args",[]),128):
            text(arg,2048)
        pairs(cfg.get("env",{}))
    else:
        ensure(kind in ("http","sse") and cfg.keys()<={"type","url","headers"}, "未知的服务器类型或字段")
        url=urlsplit(text(cfg.get("url"),4096))
        ensure(url.scheme in ("http","https") and url.hostname,"请输入 HTTP 或 HTTPS 地址")
        pairs(cfg.get("headers",{}))


def server_name(item):
    ensure(isinstance(item,dict) and item.keys()<={"name","config"}, "服务器条目无效")
    name=text(item.get("name"),64)
    ensure(SERVER.fullmatch(name),"服务器名称无效")
    if "config" in item:
        connection(item["config"])
    return name


def project_references(servers):
    for server in servers:
        config=server.get("config",{})
        if "url" in config:
            ensure(urlsplit(config["url"]).username is None,"工程 URL 不可包含用户名或密码")
        for extra in ("env","headers"):
            for value in config.get(extra,{}).values():
                ensure(re.fullmatch(r"(?:Bearer )?\$\{[A-Za-z_][A-Za-z0-9_]*\}",value),
                       "工程的环境变量和请求头请使用 ${VARIABLE} 引用")


def validated(data):
    ensure(isinstance(data,dict) and data.keys()==FIELDS,"子智能体字段无效")
    name=text(data["name"],64).strip()
    ensure(not re.search(r"[\r\n/\\]",name) and not name.startswith("-"),"名称包含禁用字符")
    canonical=unicodedata.normalize("NFKC",name).casefold()
    ensure(":" not in canonical,"名称不可含冒号")
    description=text(data["description"],1000).strip()
    text(data["prompt"],50000)
    skills=sequence(data["skills"],50)
    for slug in skills:
        ensure(SLUG.fullmatch(text(slug,63)),"技能标识无效")
    distinct(skills)
    distinct([server_name(item) for item in sequence(data["mcpServers"],50)])
    content=json.dumps(data|{"name":name,"description":description},ensure_ascii=False)
    ensure(len(content.encode("utf8"))<=512000,"子智能体配置过大")
    return canonical,content


def record(row):
    return json.loads(row["fields"]) | {"filename":row["filename"],"version":row["version"],"valid":True}


def _markdown_only_items(project, existing_filenames: set[str], existing_names: set[str]) -> list[dict]:
    from pathlib import Path
    from workbench import subagent_profiles as sp

    if getattr(project, "path", None) is None:
        return []
    agents_dir = Path(project.path) / ".sciauto" / "agents"
    if not agents_dir.is_dir() or is_reparse_or_link(agents_dir):
        return []
    extra = []
    for md_file in sorted(agents_dir.glob("*.md")):
        if md_file.stem in existing_filenames or is_reparse_or_link(md_file) or md_file.stat().st_nlink != 1:
            continue
        try:
            original = md_file.read_bytes()
            raw = original.decode("utf-8-sig")
        except OSError:
            continue
        meta, body = sp._parse_frontmatter_md(raw)
        name = str(meta.get("name") or md_file.stem).strip()
        if not name:
            continue
        canon = unicodedata.normalize("NFKC", name).casefold()
        if canon in existing_names:
            continue
        existing_names.add(canon)
        raw_skills = meta.get("skills")
        skills = [str(s) for s in raw_skills if SLUG.fullmatch(str(s))] if isinstance(raw_skills, list) else []
        fid = hashlib.sha256(f"md:{md_file.name}".encode("utf-8")).hexdigest()[:32]
        ver = hashlib.sha256(original).hexdigest()[:32]
        extra.append(
            {
                "name": name,
                "description": str(meta.get("description") or f"声明式子智能体 ({md_file.name})")[:1000],
                "prompt": body or f"你是科研专家角色 {name}。",
                "skills": skills[:50],
                "mcpServers": meta.get("mcpServers",[]) if isinstance(meta.get("mcpServers",[]),list) else [],
                "filename": fid,
                "version": ver,
                "valid": True,
            }
        )
    return extra


def disk_profile(project, filename, version, data=None, *, remove=False):
    """Resolve an opaque id to its original ordinary file, retaining other front matter."""
    from workbench.memory_fabric import _atomic_write_ctrl_file
    agents=project.path/".sciauto"/"agents"
    if not agents.is_dir() or is_reparse_or_link(agents):
        return None
    for path in agents.glob("*.md"):
        if hashlib.sha256(("md:"+path.name).encode()).hexdigest()[:32]!=filename:
            continue
        with host_control_write_scope(path):
            if is_reparse_or_link(path) or path.stat().st_nlink!=1:
                raise PermissionError("专家文件不是独立普通文件")
            raw=path.read_bytes()
            if hashlib.sha256(raw).hexdigest()[:32]!=version:
                raise Busy("专家文件版本已改变，请刷新")
            if remove:
                path.unlink()
                record_host_file_digest(path,None,None)
                return {"removed":True}
            if data is None:
                return next((x for x in _markdown_only_items(project,set(),set()) if x["filename"]==filename),None)
            lines=raw.decode("utf-8-sig").splitlines()
            end=next((k for k,line in enumerate(lines[1:],1) if line.strip()=="---"),0) if lines[:1]==["---"] else 0
            editable=("name","description","skills","mcpServers")
            front=[line for line in lines[1:end] if line.split(":",1)[0].strip() not in editable]
            front.extend(key+": "+json.dumps(data[key],ensure_ascii=False) for key in editable)
            nl="\r\n" if b"\r\n" in raw else "\n"
            output=nl.join(["---",*front,"---",data["prompt"].replace("\r\n","\n").replace("\n",nl),""]).encode("utf-8")
            if raw.startswith(b"\xef\xbb\xbf"):
                output=b"\xef\xbb\xbf"+output
            _atomic_write_ctrl_file(path,output)
            digest=hashlib.sha256(output).hexdigest()
            record_host_file_digest(path,digest,output)
            return dict(data,filename=filename,version=digest[:32],valid=True)
    return None


def _listing_with_db(project, lease, db):
    from workbench import turns
    rows = list(db.execute("SELECT * FROM subagent_profiles ORDER BY name_key")) if turns.exists(db, "subagent_profiles") else []
    items = [record(row) for row in rows]
    seen_files = {row["filename"] for row in rows}
    seen_names = {row["name_key"] for row in rows}
    items.extend(_markdown_only_items(project, seen_files, seen_names))
    return {"items": items, "canWrite": lease.role in ("editor", "owner")}


def listing(project,lease,*,db=None):
    if db is not None:
        return _listing_with_db(project, lease, db)
    with project.transaction() as tx:
        project.authorize(tx,lease)
        return _listing_with_db(project, lease, tx)


def token(value):
    ensure(isinstance(value,str) and TOKEN.fullmatch(value),"记录或版本标识无效")


def changed(cursor):
    if cursor.rowcount != 1:
        raise Busy("配置已更改或移除，请关闭草稿并刷新列表")


def missing(filename,version):
    token(filename)
    token(version)
    raise Busy("配置已更改或移除，请刷新列表")


def require_new(filename,version):
    if filename is not None or version is not None:
        missing(filename,version)


def store(project,lease,filename,version,prepared):
    name,content=prepared
    new_version=uuid4().hex
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute(SCHEMA)
        if getattr(project,"path",None) is not None:
            rows=db.execute("SELECT filename,name_key FROM subagent_profiles").fetchall()
            disks=_markdown_only_items(project,{r[0] for r in rows},set())
            if any(x["filename"]!=filename and unicodedata.normalize("NFKC",x["name"]).casefold()==name for x in disks) or any(r[0]!=filename and r[1]==name for r in rows):
                raise FileExistsError("该名称已存在")
            if filename and not any(r[0]==filename for r in rows):
                saved=disk_profile(project,filename,version,json.loads(content))
                if saved:
                    return saved
        try:
            if filename is None and version is None:
                filename=uuid4().hex
                db.execute("INSERT INTO subagent_profiles(filename,name_key,version,fields) VALUES(?,?,?,?)",
                           (filename,name,new_version,content))
            else:
                token(filename)
                token(version)
                changed(db.execute("UPDATE subagent_profiles SET name_key=?,version=?,fields=? WHERE filename=? AND version=?",
                                   (name,new_version,content,filename,version)))
        except sqlite3.IntegrityError as error:
            raise FileExistsError("该名称已存在") from error
        saved = record(db.execute("SELECT * FROM subagent_profiles WHERE filename=?",(filename,)).fetchone())
    if getattr(project, "path", None) is not None and project.path.name != ".sciauto-personal":
        from workbench import subagent_profiles as sp
        sp.export_profile_markdown(
            project.path,
            filename=saved["filename"],
            name=saved["name"],
            description=saved["description"],
            prompt=saved["prompt"],
            skills=saved["skills"],
            mcp_servers=saved["mcpServers"],
        )
    return saved


def remove(project,lease,filename,version):
    token(filename)
    token(version)
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute(SCHEMA)
        if not db.execute("SELECT 1 FROM subagent_profiles WHERE filename=?",(filename,)).fetchone() and getattr(project,"path",None) is not None:
            result=disk_profile(project,filename,version,remove=True)
            if result:
                return result
        changed(db.execute("DELETE FROM subagent_profiles WHERE filename=? AND version=?",(filename,version)))
    if getattr(project, "path", None) is not None and project.path.name != ".sciauto-personal":
        from workbench import subagent_profiles as sp
        sp.remove_profile_markdown(project.path, filename=filename)
    return {"removed":True}
