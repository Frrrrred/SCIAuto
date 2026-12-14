"""Rename the selected member in its held parent without replacing another object."""
from contextlib import contextmanager
from pathlib import PurePosixPath
import local_members as members
import local_skill_store as handles
from local_upload import check_name
from workbench.project import Busy


def destination_path(folder,item,name):
    check_name(name)
    source=item["path"]
    parent,_,leaf=source.rpartition("/")
    if not leaf or parent!=folder["path"]:
        raise ValueError("所选成员不属于此目录")
    target="/".join(filter(None,(parent,name)))
    members.parts(source)
    members.parts(target)
    return leaf,target


def validate_directory(fd,library,path):
    members.check_child_project(fd)
    if any(child.is_relative_to(path) for child in library.explicit):
        raise members.ProtectedMember("目录内含有独立登记的工程")


@contextmanager
def selected_entry(library,project,lease,parent,item,leaf):
    with handles.open_at(parent,leaf,handles.READ|handles.DELETE,1,0) as fd:
        key,directory,stat=members.member_info(fd,project)
        members.verify_reference(fd,lease,library.member_key,item,key,directory,stat)
        if directory:validate_directory(fd,library,project.path/item["path"])
        yield fd,key,directory,stat


def rename_opened(library,project,lease,parent,item,leaf,target):
    with selected_entry(library,project,lease,parent,item,leaf) as (fd,key,directory,stat):
        if item["path"]!=target:
            name = PurePosixPath(target).name
            if any(other != leaf and other.casefold() == name.casefold() for other, _ in members.entries(parent)):
                raise FileExistsError(name)
            handles.publish(fd,parent,name)
        return members.reference(library.member_key,lease,target,key,directory,stat)


def rename_member(library,key,folder,item,name):
    leaf,target=destination_path(folder,item,name)
    with library.selected(key) as (project,lease,_),project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        try:
            with members.checked_member(project,lease,library.member_key,folder,writable_directory=True) as (parent,directory,_):
                if not directory:raise ValueError("请选择父目录")
                return rename_opened(library,project,lease,parent,item,leaf,target)
        except (FileNotFoundError,members.ChangedReference) as error:
            raise Busy("所选成员或目录已改变，请刷新并重新选择") from error
        except OSError as error:
            if getattr(error, "winerror", None)==32:raise Busy("工程成员正在使用，请稍后重试") from error
            raise
