"""Clone a registered local project into a separate configured Windows library."""
from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
from uuid import uuid4

import local_agent_file
import local_host_desktop
import local_members
import local_memory
from local_subagents import token
from workbench.identity import directory_key
from workbench.project import Busy, Project
from workbench.turns import exists
from workbench import tool_permissions


def targets(library):
    for label, root in local_host_desktop.configured_roots(library):
        if root.is_relative_to(library.root) or library.root.is_relative_to(root):
            continue
        yield label, root, directory_key(root)


def migration_targets(library):
    return [{"id":label,"stamp":stamp} for label, _, stamp in targets(library)]


def destination(library, target, stamp):
    for label, root, key in targets(library):
        if label == target:
            if key != stamp:
                raise Busy("目标主机的工程库已改变")
            return root
    raise FileNotFoundError("目标工程库不可用")


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").digest()


def copy_file(fd, path):
    digest = hashlib.sha256()
    with path.open("xb") as output:
        while block := os.read(fd,1024*1024):
            output.write(block)
            digest.update(block)
    if digest.digest() != file_digest(path):
        raise OSError("目标文件内容不一致")
    return digest.digest()


def names(fd, root):
    values = {name for name, _ in local_members.entries(fd)} - {".",".."}
    return sorted(name for name in values if not (root and name.casefold()==".sciauto"))


def copy_tree(source, target):
    inventory = []
    def visit(relative):
        path = target/relative
        with local_members.scoped(source,relative) as (fd, key, directory, _):
            if not directory:
                inventory.append((relative, key, False, copy_file(fd,path)))
                return 1
            if relative:
                path.mkdir()
            members = names(fd,not relative)
            inventory.append((relative, key, True, members))
        return sum(visit("/".join(filter(None,(relative,name)))) for name in members)
    count = visit("")
    return count, inventory


def verify_copy(source, target, inventory):
    for relative, expected_key, was_directory, expected in inventory:
        with local_members.scoped(source, relative) as (fd, key, directory, _):
            if (key, directory) != (expected_key, was_directory):
                raise Busy("迁移期间源工程成员身份已改变")
            if directory:
                matched = names(fd,not relative) == expected
            else:
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    matched = hashlib.file_digest(stream,"sha256").digest() == expected == file_digest(target/relative)
            if not matched:
                raise Busy("迁移期间工程内容已改变，请重试")


PERMITTED_CONTROL_FILES = {
    "project.sqlite3", "project.sqlite3-wal", "project.sqlite3-shm", "project.sqlite3-journal",
    "memory_fabric.sqlite3", "memory_fabric.sqlite3-wal", "memory_fabric.sqlite3-shm", "memory_fabric.sqlite3-journal",
    "checkpoints.sqlite3", "checkpoints.sqlite3-wal", "checkpoints.sqlite3-shm", "checkpoints.sqlite3-journal",
    "events.sqlite3", "events.sqlite3-wal", "events.sqlite3-shm", "events.sqlite3-journal",
    "provenance.sqlite3", "provenance.sqlite3-wal", "provenance.sqlite3-shm", "provenance.sqlite3-journal",
    "AGENTS.md", "on_demand_memory.jsonl", "routing.json",
    "cas_refs.sqlite3", "cas_refs.sqlite3-wal", "cas_refs.sqlite3-shm", "cas_refs.sqlite3-journal",
}
PERMITTED_CONTROL_DIRS = {"memory", "agents", "rules", "cas", "objects", "logs", "raw", "blind_vault"}


def _is_permitted_control_entry(name: str) -> bool:
    if name in PERMITTED_CONTROL_FILES or name in PERMITTED_CONTROL_DIRS:
        return True
    if name.endswith(".lock") or name.startswith("deleted-"):
        return True
    return False


def _copy_control_extras(source_ctrl: Path, dest_ctrl: Path, *, include_history: bool = True) -> None:
    if not source_ctrl.is_dir():
        return
    from workbench.event_log import is_reparse_or_link
    def unsafe(path):
        return is_reparse_or_link(path) or path.is_file() and path.stat(follow_symlinks=False).st_nlink!=1
    for member in source_ctrl.iterdir():
        if unsafe(member):
            raise Busy("工程控制目录含有链接，请核查来源")
    route = source_ctrl / "routing.json"
    if route.exists():
        with route.open("rb") as stream:
            raw = stream.read(65537)
        from workbench.model_catalog import decode_routing_policy
        try:
            decode_routing_policy(raw)
        except ValueError as error:
            raise Busy(str(error)) from error
        (dest_ctrl / "routing.json").write_bytes(raw)
    for fname in ("on_demand_memory.jsonl",):
        src_f = source_ctrl / fname
        if src_f.is_file() and not src_f.is_symlink():
            shutil.copy2(src_f, dest_ctrl / fname)
    db_list = ("memory_fabric.sqlite3", "provenance.sqlite3") + (
        ("checkpoints.sqlite3", "events.sqlite3", "cas_refs.sqlite3") if include_history else ()
    )
    for db_name in db_list:
        src_db = source_ctrl / db_name
        if src_db.is_file() and not src_db.is_symlink():
            with closing(sqlite3.connect(src_db.as_uri() + "?mode=ro", uri=True)) as reader, closing(
                sqlite3.connect(dest_ctrl / db_name)
            ) as writer:
                reader.backup(writer)
    dir_list = ("memory", "agents", "rules", "raw") + (("cas","objects") if include_history else ())
    for dname in dir_list:
        src_d = source_ctrl / dname
        dst_d = dest_ctrl / dname
        if src_d.is_dir() and not src_d.is_symlink():
            for base, directories, files in os.walk(src_d):
                if any(unsafe(Path(base)/name) for name in [*directories,*files]):
                    raise Busy("工程控制目录含有链接，请核查来源")
            shutil.copytree(src_d, dst_d, dirs_exist_ok=True)
    if include_history:
        _verify_history(dest_ctrl)


def _verify_history(ctrl):
    from workbench.cas import CASStore
    digests = set()
    for database, sql in (("cas_refs.sqlite3","SELECT sha256 FROM cas_refs"),
                          ("checkpoints.sqlite3","SELECT file_manifest_json FROM checkpoints")):
        path = ctrl/database
        if path.exists():
            with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)) as db:
                for (value,) in db.execute(sql):
                    digests.update([value] if database=="cas_refs.sqlite3" else json.loads(value).values())
    if (ctrl/"objects").is_dir():
        digests.update(p.name for p in (ctrl/"objects").glob("*/*") if p.is_file())
    if digests:
        store=CASStore(ctrl.parent)
        for digest in digests:
            store._stream_verified(digest)


def copy_instructions(source, stage, handles, *, include_history: bool = True, local_clone=False):
    parent = handles.enter_context(local_agent_file.control_folder(source))
    members = set(names(parent,False))
    disallowed = {m for m in members if not _is_permitted_control_entry(m)}
    if local_clone:
        # Validated separately. Remote transfers keep their original allowlist.
        disallowed.discard("workflows")
    if disallowed:
        raise Busy("工程控制目录有未完成的写入或未识别的文件")
    if "AGENTS.md" in members:
        fd = handles.enter_context(local_members.child_fd(parent,"AGENTS.md"))
        local_members.member_info(fd,source)
        copy_file(fd,stage.control/"AGENTS.md")
    if hasattr(stage, "control") and Path(stage.control).name == ".sciauto":
        _copy_control_extras(Path(source.control), Path(stage.control), include_history=include_history)


def check_quiet(db):
    checks = (("jobs","status IN ('queued','armed','sent','unknown')"),
              ("research_joins","status='pending'"), ("finished_research","1"),
              ("image_jobs","state IN ('pending','unknown')"),
              ("research_goals","json_extract(state,'$.status') IN ('ready','running','resume','unknown')"))
    for table, condition in checks:
        if exists(db,table) and db.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1").fetchone():
            raise Busy("工程仍有待处理任务，请先完成或确认其状态")


def restore_history(source, db, fresh):
    with closing(sqlite3.connect(source.db.as_uri()+"?mode=ro",uri=True)) as reader:
        from local_connectors import backup_ready
        reader.execute("BEGIN")
        backup_ready(reader)
        reader.backup(db)
    db.execute("PRAGMA secure_delete=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    if "created_at" not in {r[1] for r in db.execute("PRAGMA table_info(project)")}:
        db.execute("ALTER TABLE project ADD COLUMN created_at TEXT")
    db.execute("DELETE FROM project")
    db.execute("INSERT INTO project(id,object_key,owner,created_at) VALUES(?,?,?,?)",fresh)
    db.execute("DELETE FROM grants")
    db.execute("INSERT INTO grants VALUES(?,'owner',1)",(fresh[2],))
    tool_permissions.reset_copy(db)
    db.execute("DELETE FROM changes")
    db.execute("INSERT INTO changes(event,actor,subject) VALUES('migrated',?,?)",(fresh[2],source.id))
    if exists(db,"replay_tasks"):
        db.execute("""UPDATE replay_tasks SET port=NULL,owner=NULL,state=CASE
            WHEN state IN ('complete','failed') THEN state ELSE 'detached' END""")
        db.execute("DELETE FROM replay_grants")
    for table in ("mcp_connectors","ssh_hosts","ssh_host_trust","desktop_preferences","endpoint",
                  "migration_receipt","semantic_recovery"):
        if exists(db,table):
            db.execute(f"DELETE FROM {table}")


def copy_records(source, source_db, staged, history):
    with closing(sqlite3.connect(staged.db)) as db, db:
        fresh = (staged.id,staged.key,staged.owner,staged.created_at)
        if history:
            restore_history(source,db,fresh)
        elif exists(source_db,"project_memory"):
            db.execute(local_memory.SCHEMA)
            db.executemany("INSERT INTO project_memory VALUES(?,?,?,?)",source_db.execute("SELECT * FROM project_memory"))
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("目标工程数据库未通过校验")


def receipt(project, proof, files):
    with project.transaction(write=True) as db:
        project.authorize(db,project.enter(),"manage")
        db.execute("CREATE TABLE IF NOT EXISTS migration_receipt(proof TEXT PRIMARY KEY,result TEXT NOT NULL)")
        result = {"project":project.id,"files":files,"chats":db.execute("SELECT count(*) FROM chats").fetchone()[0]}
        db.execute("INSERT INTO migration_receipt VALUES(?,?)",(proof,json.dumps(result)))
        return result


def previous(path, proof):
    if not (path/".sciauto/project.sqlite3").is_file():
        raise FileExistsError("目标已存在同名目录")
    with Project.open(path) as project, project.transaction() as db:
        project.authorize(db,project.enter(),"manage")
        if exists(db,"migration_receipt"):
            row = db.execute("SELECT result FROM migration_receipt WHERE proof=?",(proof,)).fetchone()
            if row:
                return json.loads(row[0])
    raise Busy("目标已存在同名工程，请使用其他名称")


@contextmanager
def migration_guard(source):
    from workbench.event_log import get_workspace_guard_lock
    from workbench.provenance import ProvenanceLedger, workspace_vault_dir
    with get_workspace_guard_lock(source.path):
        known = (source.control/"provenance.sqlite3").is_file() or (workspace_vault_dir(source.path)/"manifest.json").exists()
        if known and ProvenanceLedger(source.path).list_blind_locks():
            raise Busy("工程存在仍受盲法保护的数据，当前不能克隆或迁移")
        yield


def _settled(source,db,name,raw):
    try:
        state = json.loads(raw)
        nodes = state["tasks"]
        return (state["id"]==name[:-5] and state["actor"]==source.owner and state["status"]=="complete"
                and isinstance(nodes,dict) and nodes and isinstance(state["done"], list)
                and len(state["done"])==len(nodes) and set(state["done"])==set(nodes)
                and isinstance(state["chatId"],str) and state["chatId"]
                and not state.get("nodeStates") and not state.get("pending")
                and db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?",
                               (state["chatId"],source.owner)).fetchone() is not None)
    except (ValueError,TypeError,KeyError):
        return False


def _clone_workflows(source,db,destination=None):
    """Read only stable completed checkpoints. Never import locks or unfinished writes."""
    from workbench import dag_executor as dag, rule_files, scoped_handles as fs
    from local_research_impact import CHECKPOINT_BYTES
    if exists(db,"dag_operations") and db.execute(
            "SELECT 1 FROM dag_operations WHERE state IN ('dispatched','unknown','accepted') LIMIT 1").fetchone():
        raise Busy("工作流仍有执行中或待核对的任务，请先核对执行记录。")
    if exists(db,"workflow_versions") and db.execute(
            "SELECT 1 FROM workflow_versions WHERE status='pending' LIMIT 1").fetchone():
        raise Busy("请先完成或恢复尚未写完的科研成果。")
    try:
        with rule_files.directory(source.path,[".sciauto","workflows"],source) as folder:
            members = list(fs.entries(folder))
    except FileNotFoundError:
        return {}
    records = {}
    for name,flags in members:
        if name in (".",".."):
            continue
        if flags & (fs.REPARSE|fs.DIRECTORY):
            raise Busy("工作流目录含有链接或子目录。")
        if name.startswith(".") and any(name.endswith(ext) and dag.WF_ID_RE.fullmatch(name[1:-len(ext)])
                                        for ext in (".json.sciauto.lock",".dispatch.sciauto.lock")):
            continue
        if not name.endswith(".json") or not dag.WF_ID_RE.fullmatch(name[:-5]):
            raise Busy("工作流目录有未完成的写入或未识别的文件。")
        status,raw = rule_files.read(source.path,".sciauto/workflows/"+name,source,limit=CHECKPOINT_BYTES)
        if status!="ok" or not _settled(source,db,name,raw):
            raise Busy("仅能克隆属于当前账户且所有步骤均已完成的工作流。")
        records[name] = hashlib.sha256(raw).digest()
        if destination is not None:
            destination.mkdir(exist_ok=True)
            with (destination/name).open("xb") as f:
                f.write(raw)
            if file_digest(destination/name)!=records[name]:
                raise OSError("目标工作流内容不一致")
    return records


def publish(source, db, root, stamp, path, proof, history, *, local_clone=False):
    with migration_guard(source), tempfile.TemporaryDirectory(dir=root) as tmp, ExitStack() as handles:
        stage = Path(tmp)/path.name
        with Project.create(stage) as fresh:
            files, inventory = copy_tree(source,stage)
            copy_instructions(source,fresh,handles,include_history=history,local_clone=local_clone)
            if local_clone:
                workflows = _clone_workflows(source,db,fresh.control/"workflows" if history else None)
            copy_records(source,db,fresh,history)
            result = receipt(fresh,proof,files)
        verify_copy(source,stage,inventory)
        if local_clone and _clone_workflows(source,db)!=workflows:
            raise Busy("克隆期间工作流已改变，请重试。")
        if directory_key(root)!=stamp:
            raise Busy("迁移期间目录已改变，请重试")
        stage.rename(path)
        return result


def clone_project(library, key: str, new_name: str, *, include_history: bool = True) -> dict:
    """Clone a registered project into the same library root under `new_name`."""
    library.check_name(new_name)
    src_map = {p["id"]: Path(p["workdir"]) for p in library.projects()}
    if key not in src_map:
        raise FileNotFoundError("未找到待克隆的源工程")
    src = src_map[key]
    if src == library.personal_path:
        raise PermissionError("个人配置库不可克隆")
    dest = library.root / new_name
    if dest.exists():
        raise FileExistsError("同名工程目录已存在，请更换名称")
    stamp = directory_key(library.root)
    proof = json.dumps(["clone", key, stamp, new_name, bool(include_history), uuid4().hex], ensure_ascii=False)
    with Project.open(src) as project:
        if project.id != key:
            raise PermissionError("源工程身份已改变")
        lease = project.enter()
        with project.transaction(write=True) as db:
            project.authorize(db, lease, "manage")
            check_quiet(db)
            res = publish(project, db, library.root, stamp, dest, proof, bool(include_history),local_clone=True)
    matched = next((p for p in library.projects() if p["id"] == res["project"]), None)
    return matched or {"id": res["project"], "title": new_name, "workdir": str(dest), "files": res["files"]}


def check_delete_boundary(library, src):
    if any(path != src and path.is_relative_to(src) for path in library.directories()):
        raise PermissionError("工程内有独立登记的子工程")

    def fail(error):
        raise error

    for current, dirs, _ in os.walk(src, topdown=True, onerror=fail, followlinks=False):
        directory = Path(current)
        if directory != src and ".sciauto" in dirs:
            raise PermissionError("子工程需要独立授权")
        children = []
        for name in dirs:
            info = (directory / name).lstat()
            if not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                children.append(name)
        dirs[:] = children


def delete_project_permanently(library, key: str, *, confirm_name: str) -> dict:
    """Permanently delete an idle project after verifying exact project title confirmation."""
    proj_map = {p["id"]: p for p in library.projects()}
    if key not in proj_map:
        raise FileNotFoundError("未找到待删除的工程")
    info = proj_map[key]
    src = Path(info["workdir"]).resolve()
    if src == library.personal_path.resolve():
        raise PermissionError("个人主机配置库禁止删除")
    expected_title = str(info.get("title") or src.name)
    if str(confirm_name or "").strip() != expected_title:
        raise ValueError(f"确认名称不匹配（请输入完整工程名 `{expected_title}`）")
    identity = directory_key(src)
    with Project.open(src) as project:
        if project.id != key:
            raise PermissionError("源工程身份已改变")
        lease = project.enter()
        with project.transaction(write=True) as db:
            project.authorize(db, lease, "manage")
            check_quiet(db)
    with library._paths_lock:
        check_delete_boundary(library, src)
        if directory_key(src) != identity:
            raise PermissionError("源工程目录已改变")
        shutil.rmtree(src)
        library.explicit.discard(src)
    return {"deleted": True, "id": key, "title": expected_title}


def migrate_project(library, key, target, stamp, name, history, intent):
    library.check_name(name)
    token(intent)
    if type(history) is not bool:
        raise ValueError("请选择会话迁移方式")
    root = destination(library,target,stamp)
    src = Path({p["id"]:p["workdir"] for p in library.projects()}[key])
    if src==library.personal_path or src.is_relative_to(root) or root.is_relative_to(src):
        raise PermissionError("请选择独立的源工程与目标工程库")
    path = root/name
    with Project.open(src) as project:
        if project.id!=key:
            raise PermissionError("源工程身份已改变")
        lease = project.enter()
        with project.transaction(write=True) as db:
            project.authorize(db,lease,"manage")
            proof = json.dumps([key,stamp,name,history,intent],ensure_ascii=False)
            if path.exists():
                return previous(path,proof)
            check_quiet(db)
            return publish(project,db,root,stamp,path,proof,history)
