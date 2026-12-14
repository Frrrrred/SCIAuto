"""Publish new skill directories relative to pinned directory handles (Win32 / POSIX dir_fd)."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import stat as stat_mod
from uuid import uuid4

import local_members as fs
import local_skill_origin
from workbench.file_handles import CREATE, DELETE, DIRECTORY, FILE, OPEN_IF, READ, info, open_at, rename_new, write_bytes
if os.name == "nt":
    from ctypes import wintypes as wt


def _posix_fd_path(fd: int) -> str:
    return os.readlink(f"/proc/self/fd/{fd}")


def publish(stage, parent, name):
    if os.name != "nt":
        from workbench.scaffold_linux import rename_new as rename_posix
        source = Path(_posix_fd_path(stage))
        parent_fd = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not os.path.samestat(os.fstat(stage), os.stat(source.name, dir_fd=parent_fd, follow_symlinks=False)):
                raise PermissionError("待发布成员身份已更改")
            rename_posix(parent_fd, source.name, parent, name)
        finally:
            os.close(parent_fd)
        return
    rename_new(stage, parent, name)


def discard(fd):
    if os.name != "nt":
        target = Path(_posix_fd_path(fd))
        import shutil
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target, ignore_errors=True)
        else:
            target.unlink(missing_ok=True)
        return
    if os.fstat(fd).st_file_attributes & fs.DIRECTORY:
        for name, flags in list(fs.entries(fd)):
            if name in (".", ".."):
                continue
            with open_at(fd, name, READ | DELETE, 1, 0) as child:
                if flags & fs.REPARSE:
                    info(child, wt.BOOLEAN(1), 1, 13)
                else:
                    discard(child)
    info(fd, wt.BOOLEAN(1), 1, 13)  # FileDispositionInformation.


@contextmanager
def stage_under(control):
    with open_at(control, "install-" + uuid4().hex, READ | DELETE, CREATE, DIRECTORY) as fd:
        with ExitStack() as cleanup:
            cleanup.callback(discard, fd)
            yield fd, cleanup


def write_new_file(parent, name, data):
    with open_at(parent, name, 0x100002, CREATE, FILE) as fd:
        write_bytes(fd, data)


def copy_files(stage, files):
    directories = {(): stage}
    with ExitStack() as stack:
        for path, data in files.items():
            *folders, name = path.split("/")
            prefix = ()
            for folder in folders:
                child = (*prefix, folder)
                if child not in directories:
                    handle = open_at(directories[prefix], folder, READ, CREATE, DIRECTORY)
                    directories[child] = stack.enter_context(handle)
                prefix = child
            write_new_file(directories[prefix], name, data)


def skills_folder(stack, project, root):
    parent = root
    for name in (".agents", "skills"):
        parent = stack.enter_context(open_at(parent, name, READ, OPEN_IF, DIRECTORY))
        fs.member_info(parent, project)
        fs.check_child_project(parent)
    return parent


def install(project, lease, package):
    project.check(lease, "write")
    with fs.scoped(project, "") as (root, _, _, _), fs.child_fd(root, ".sciauto") as control:
        st = os.fstat(control)
        is_reparse = bool((getattr(st, "st_file_attributes", 0) & fs.REPARSE) or stat_mod.S_ISLNK(st.st_mode))
        if f"{st.st_dev:x}-{st.st_ino:x}" != project.control_key or is_reparse:
            raise PermissionError("工程控制目录已改变")
        try:
            with fs.scoped(project,".agents/skills"):pass
        except FileNotFoundError:pass
        with stage_under(control) as (stage, cleanup):
            copy_files(stage, package.files)
            with local_skill_origin.prepared(project, lease, stage, package) as keep_origin, project.transaction(write=True) as db, ExitStack() as stack:
                project.authorize(db, lease, "write")
                parent = skills_folder(stack, project, root)
                publish(stage, parent, package.slug)
                cleanup.pop_all()
                keep_origin()
    return {"slug": package.slug}
