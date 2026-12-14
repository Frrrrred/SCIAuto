"""Copy a selected project member, publishing its entire staged tree in one rename."""
from contextlib import ExitStack, contextmanager
from pathlib import PurePosixPath
from threading import Event, Lock
from time import monotonic
from uuid import UUID, uuid4
import os

import local_members as members
import local_skill_store as handles
from local_agent_file import control_folder
from local_host_files import CHUNK, ZIP_ENTRIES
from workbench.project import Busy


class CopyCancelled(Busy):
    def __init__(self):
        super().__init__("复制已取消")


class CopyJobs:
    def __init__(self):
        self.lock = Lock()
        self.active = {}
        self.pending = {}

    def reserve(self, lease):
        intent = uuid4().hex
        with self.lock:
            now = monotonic()
            self.pending = {k:end for k,end in self.pending.items() if end > now}
            if len(self.pending) >= 256:
                raise Busy("等待开始的复制过多，请稍后重试")
            self.pending[job_key(lease,intent)] = now + 60
        return {"intent":intent}

    @contextmanager
    def run(self, key):
        flag = Event()
        with self.lock:
            if self.pending.pop(key, 0) <= monotonic():
                raise CopyCancelled()
            self.active[key] = flag
        try:
            yield flag
        finally:
            with self.lock:
                self.active.pop(key, None)

    def cancel(self, key):
        with self.lock:
            if self.pending.pop(key, None) is not None:
                return True
            flag = self.active.get(key)
            if flag is None:
                return False
            flag.set()
            return True

    def publish(self, key, fd, parent, name):
        with self.lock:
            check_cancel(self.active[key])
            handles.publish(fd, parent, name)
            del self.active[key]


def check_cancel(flag):
    if flag.is_set():
        raise CopyCancelled()


def job_key(lease, intent):
    if not isinstance(intent, str):
        raise ValueError("复制标识无效")
    return (lease.project, lease.sid, lease.generation, UUID(intent).hex)


def reserve_copy(library, key):
    with library.selected(key) as (project, lease, _):
        project.check(lease, "write")
        return library.copies.reserve(lease)


def cancel_copy(library, key, intent):
    with library.selected(key) as (project, lease, _):
        project.check(lease, "write")
        return {"cancelled": library.copies.cancel(job_key(lease, intent))}


def destination(source, folder, is_folder):
    path = PurePosixPath(source)
    if not source:
        raise Busy("请选择工程中的文件或目录")
    if is_folder and PurePosixPath(folder).is_relative_to(path):
        raise Busy("无法将目录复制到自身或其子目录")
    target = (PurePosixPath(folder) / path.name).as_posix()
    members.parts(target)
    return target


def require_free(parent, name):
    try:
        with members.child_fd(parent, name):
            raise FileExistsError(name)
    except FileNotFoundError:
        pass


def copy_content(source, target, remaining, check):
    while remaining:
        check()
        chunk = os.read(source, min(CHUNK, remaining))
        if not chunk:
            raise Busy("复制期间源文件长度已改变")
        handles.write_bytes(target, chunk)
        remaining -= len(chunk)
    check()


class TreeCopy:
    def __init__(self, project, check):
        self.project = project
        self.files = []
        self.check = check
        self.directories = []
        self.count = 0

    def children(self, fd):
        names = []
        for name, flags in members.entries(fd):
            if name in (".", ".."):
                continue
            if flags & members.REPARSE or name.casefold() == ".sciauto":
                raise members.ProtectedMember("目录内包含受保护的工程成员")
            self.count += 1
            if self.count > ZIP_ENTRIES:
                raise Busy("复制目录的成员数量超过上限")
            names.append(name)
        return names

    def fill(self, source, target, is_folder, stat, path, source_path):
        self.check()
        if not is_folder:
            self.files.append((source_path, (stat.st_ino,stat.st_size,stat.st_mtime_ns)))
            copy_content(source, target, stat.st_size, self.check)
            return
        names = self.children(source)
        self.directories.append((source_path, stat.st_ino, set(names)))
        for name in names:
            next_path = path + "/" + name
            members.parts(next_path)
            with members.child_fd(source, name) as child:
                _, directory, child_stat = members.member_info(child, self.project)
                with new_item(target, name, directory) as output:
                    self.fill(child, output, directory, child_stat, next_path, source_path+"/"+name)

    def validate(self):
        for path, ino, expected in self.directories:
            self.check()
            with members.scoped(self.project, path) as (fd, _, _, stat):
                if stat.st_ino != ino or {n for n,_ in members.entries(fd)} - {".",".."} != expected:
                    raise Busy("复制期间源目录已改变，请重新选择")
        for path, expected in self.files:
            self.check()
            with members.scoped(self.project, path) as (_, _, _, stat):
                if (stat.st_ino,stat.st_size,stat.st_mtime_ns) != expected:
                    raise Busy("复制期间源文件已改变，请重新选择")


def new_item(parent, name, directory):
    kind = handles.DIRECTORY if directory else handles.FILE
    access = handles.READ | handles.DELETE
    if not directory:
        access |= 2  # FILE_WRITE_DATA
    return handles.open_at(parent, name, access, handles.CREATE, kind)


def staged_copy(library, project, lease, key, folder, item, check):
    with ExitStack() as stack:
        parent, directory, _ = stack.enter_context(members.checked_member(project, lease, library.member_key, folder, writable_directory=True))
        if not directory:
            raise Busy("请选择目标目录")
        source, is_folder, stat = stack.enter_context(members.checked_member(project, lease, library.member_key, item))
        target = destination(item["path"], folder["path"], is_folder)
        if is_folder:
            from local_rename import validate_directory
            validate_directory(source, library, project.path/item["path"])
        name = PurePosixPath(target).name
        require_free(parent, name)
        tree = TreeCopy(project, check)
        control = stack.enter_context(control_folder(project))
        with handles.stage_under(control) as (stage, _), new_item(stage, "payload", is_folder) as output:
            tree.fill(source, output, is_folder, stat, target, item["path"])
            tree.validate()
            check()
            with project.transaction(write=True) as db:
                project.authorize(db, lease, "write")
                library.copies.publish(key, output, parent, name)
        return {"name":name, "path":target, "directory":is_folder}


def copy_member(library, project_id, folder, item, intent, connected=None):
    with library.selected(project_id) as (project, lease, _):
        project.check(lease, "write")
        key = job_key(lease, intent)
        with library.copies.run(key) as flag:
            def check():
                if connected is not None:
                    connected()
                check_cancel(flag)
                project.check(lease, "write")
            return staged_copy(library, project, lease, key, folder, item, check)
