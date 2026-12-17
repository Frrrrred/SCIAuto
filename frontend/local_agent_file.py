"""The current user's host-wide AGENTS.md in the SCIAuto library."""
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import os
import re
import stat as stat_mod
import local_members as fs
import local_skill_store as store
from workbench.project import Busy

NAME = "AGENTS.md"
PROJECT_PATH = ".sciauto/" + NAME
LIMIT = fs.LIMIT
PREVIOUS = "AGENTS.previous"
PENDING = "AGENTS.pending"
CONFLICT = "指令已在其他窗口或磁盘更改。可复制草稿，再载入磁盘版本。"


def snapshot(raw):
    if raw is None:
        return {"exists": False, "content": "", "version": "absent"}

    return {"exists": True, "content": raw.decode("utf-8-sig"), "version": sha256(raw).hexdigest()}


@contextmanager
def control_folder(project):
    with fs.scoped(project,"") as (root,_,_,_), store.open_at(root,".sciauto",store.READ,1,store.DIRECTORY) as fd:
        stat = os.fstat(fd)
        if getattr(stat, "st_file_attributes", 0) & fs.REPARSE or f"{stat.st_dev:x}-{stat.st_ino:x}" != project.control_key:
            raise PermissionError("个人配置目录已改变")
        yield fd


def file_snapshot(fd,project):
    _,directory,stat = fs.member_info(fd,project)
    if directory or not stat_mod.S_ISREG(stat.st_mode):
        raise ValueError("主机指令应为普通文件")
    return snapshot(fs.read_text(fd,stat))


def read_at(parent,project):
    try:
        with fs.child_fd(parent,NAME) as fd:
            return file_snapshot(fd,project)
    except FileNotFoundError:
        return snapshot(None)


def locked_member(parent,name):
    # FILE_OPEN with FILE_SHARE_READ allows readers but pins the name and bytes.
    return store.open_at(parent,name,store.READ|store.DELETE,1,store.FILE,share=1)


def clear_pending(parent,project):
    try:
        pending = locked_member(parent,PENDING)
    except FileNotFoundError:
        return
    with pending as fd:
        fs.member_info(fd,project)
        store.discard(fd)


def recover(parent,project):
    # All access is serialized by the personal project's write transaction.
    clear_pending(parent,project)
    # A stopped publisher may have moved the old file aside before committing.
    try:
        held = locked_member(parent,PREVIOUS)
    except FileNotFoundError:
        return
    with held as previous:
        file_snapshot(previous,project)
        try:
            store.publish(previous,parent,NAME)
        except FileExistsError:
            store.discard(previous)


def read(project,lease):
    with project.transaction(write=True) as db, control_folder(project) as parent:
        project.authorize(db,lease,"manage")
        recover(parent,project)
        return read_at(parent,project)


def consume_authorized(project):
    with control_folder(project) as parent:
        current = read_at(parent, project)
        if current["exists"]:
            return current
        try:
            with fs.child_fd(parent, PREVIOUS) as fd:
                return file_snapshot(fd, project)
        except FileNotFoundError:
            return current


def consume(project,lease):
    with project.transaction() as db:
        project.authorize(db,lease)
        return consume_authorized(project)


def encoded(version,content):
    if not isinstance(version,str) or not re.fullmatch(r"absent|[a-f0-9]{64}",version):
        raise ValueError("无效的主机指令版本")
    if not isinstance(content,str) or "\0" in content:
        raise ValueError("主机指令需要 UTF-8 文本")
    data = content.encode("utf8")
    if len(data)>LIMIT:
        raise ValueError("主机指令超过 64 KiB")
    return data


def publish_new(staged,parent,cleanup):
    try:
        store.publish(staged,parent,NAME)
    except FileExistsError as error:
        raise Busy(CONFLICT) from error
    cleanup.pop_all()


def replace_current(staged,parent,project,version,cleanup):
    try:
        held = locked_member(parent,NAME)
    except FileNotFoundError as error:
        raise Busy(CONFLICT) from error
    with held as previous:
        if file_snapshot(previous,project)["version"] != version:
            raise Busy(CONFLICT)
        store.publish(previous,parent,PREVIOUS)
        try:
            publish_new(staged,parent,cleanup)
        except BaseException:
            # If another editor has already created NAME, recovery keeps it.
            try:
                store.publish(previous,parent,NAME)
            except FileExistsError:
                pass
            raise
        store.discard(previous)


def publish(parent,project,data,current):
    access = store.READ | store.DELETE | 2  # FILE_WRITE_DATA
    with store.open_at(parent,PENDING,access,store.CREATE,store.FILE) as staged, ExitStack() as cleanup:
        cleanup.callback(store.discard,staged)
        store.write_bytes(staged,data)
        os.fsync(staged)
        if current["exists"]:
            replace_current(staged,parent,project,current["version"],cleanup)
        else:
            publish_new(staged,parent,cleanup)


def write(project,lease,version,data):
    with project.transaction(write=True) as db, control_folder(project) as parent:
        project.authorize(db,lease,"manage")
        recover(parent,project)
        current = read_at(parent,project)
        desired = snapshot(data)
        if current["exists"] and desired["content"] == current["content"]:
            return current
        if current["version"] != version:
            raise Busy(CONFLICT)
        publish(parent,project,data,current)
        return desired
