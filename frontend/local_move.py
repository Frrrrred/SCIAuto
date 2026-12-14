"""Move a project member between pinned directories and renew its active preview."""
import hmac
from pathlib import PurePosixPath

import local_members as members
from local_copy import destination, require_free
from local_rename import selected_entry
import local_skill_store as handles
from workbench.project import Busy


def validate_subtree(project, fd, path):
    for name, flags in members.entries(fd):
        if name in (".", ".."):
            continue
        if name.casefold() == ".sciauto" or flags & members.REPARSE:
            raise members.ProtectedMember("目录内包含受保护的工程成员")
        child_path = path + "/" + name
        members.parts(child_path)
        if flags & members.DIRECTORY:
            with members.child_fd(fd, name) as child:
                members.member_info(child, project)
                validate_subtree(project, child, child_path)


def move_opened(library, project, lease, parent, folder, item):
    path = PurePosixPath(item["path"])
    with selected_entry(library, project, lease, parent, item, path.name) as (fd, key, directory, stat):
        target = destination(item["path"], folder["path"], directory)
        if target == item["path"]:
            raise Busy("项目成员已在此目录")
        with members.checked_member(project, lease, library.member_key, folder, writable_directory=True) as (dest, is_folder, _):
            if not is_folder:
                raise Busy("请选择目标目录")
            require_free(dest, path.name)
            if directory:
                validate_subtree(project, fd, target)
            handles.publish(fd, dest, path.name)
            return members.reference(library.member_key, lease, target, key, directory, stat)


def move_member(library, key, folder, item):
    path = item["path"]
    if not members.parts(path):
        raise Busy("请选择工程中的文件或目录")
    with library.selected(key) as (project, lease, _), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        try:
            with members.current_scope(project, path.rpartition("/")[0]) as (parent, _, _, _):
                return move_opened(library, project, lease, parent, folder, item)
        except (members.ChangedReference, FileNotFoundError) as error:
            raise Busy("所选成员或目录已改变，请重新选择") from error
        except OSError as error:
            if error.winerror in (32, 33):
                raise Busy("工程成员正在使用，请关闭占用它的程序后重试") from error
            if error.winerror == 5:
                raise Busy("Windows 拒绝移动，请检查目录内文件占用及写入权限") from error
            raise


def follow_move(library, key, item, path):
    with library.selected(key) as (project, lease, _):
        with members.current_scope(project, path) as (fd, object_key, directory, stat):
            members.exact_path(fd, path)
            old = members.reference(library.member_key, lease, item["path"], object_key, directory, stat)
            if not hmac.compare_digest(old["ticket"], item["ticket"]):
                raise members.ChangedPath()
            project.check(lease)
            return members.reference(library.member_key, lease, path, object_key, directory, stat)
