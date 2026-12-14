"""Remove an authorized member from the visible tree, preserving it in project storage."""
import errno
import json
import os
from uuid import uuid4

if os.name == "nt":
    from ctypes import wintypes

from local_agent_file import control_folder
import local_members as members
from local_move import validate_subtree
from local_rename import selected_entry
import local_skill_store as handles
from workbench.project import Busy


def clear_unpublished(entry):
    if os.name != "nt":
        handles.discard(entry)
        return
    try:
        with handles.open_at(entry, "origin.json", handles.READ | handles.DELETE, 1, handles.FILE) as manifest:
            handles.info(manifest, wintypes.BOOLEAN(1), 1, 13)
    except FileNotFoundError:
        pass
    handles.info(entry, wintypes.BOOLEAN(1), 1, 13)


def archive(project, fd, path, directory):
    receipt = "deleted-" + uuid4().hex
    manifest = {"project": project.id, "path": path, "directory": directory}
    with control_folder(project) as control:
        with handles.open_at(control, receipt, handles.READ | handles.DELETE, handles.CREATE, handles.DIRECTORY) as entry:
            try:
                handles.write_new_file(entry, "origin.json", json.dumps(manifest, ensure_ascii=False).encode("utf8"))
                handles.publish(fd, entry, "member")
            except OSError:
                clear_unpublished(entry)
                raise
    return {"path": path, "receipt": receipt}


def remove_selected(library, project, lease, item):
    path = item["path"]
    if not members.parts(path):
        raise ValueError("请选择工程内的文件或目录")
    parent_path, _, name = path.rpartition("/")
    with members.current_scope(project, parent_path) as (parent, _, _, _):
        with selected_entry(library, project, lease, parent, item, name) as (fd, _, directory, _):
            if directory:
                validate_subtree(project, fd, path)
            return archive(project, fd, path, directory)


def delete_member(library, key, item):
    with library.selected(key) as (project, lease, _), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        try:
            return remove_selected(library, project, lease, item)
        except (FileNotFoundError, members.ChangedReference) as error:
            raise Busy("所选文件或目录已改变，请刷新并重新选择") from error
        except OSError as error:
            if (os.name == "nt" and getattr(error, "winerror", None) in (32, 33)) or (os.name != "nt" and error.errno == errno.EBUSY):
                raise Busy("工程成员正在使用，请关闭占用后重试") from error
            raise
