"""Publish a complete binary file in the selected Windows project directory."""

import base64
import hashlib

import local_members

LIMIT=16*1024*1024


def upload(library,key,folder,name,encoded):
    check_name(name)
    if not isinstance(encoded,str) or len(encoded)>4*((LIMIT+2)//3):
        raise ValueError("文件超过 16 MiB")
    content=base64.b64decode(encoded,validate=True)
    if len(content)>LIMIT:
        raise ValueError("文件超过 16 MiB")
    publish(library,key,folder,name,content)
    return {"name":name,"size":len(content),"sha256":hashlib.sha256(content).hexdigest()}


def check_name(name):
    if not isinstance(name,str) or local_members.parts(name)!=[name]:
        raise ValueError("请输入普通文件名")


def create_member(library,key,folder,name,kind,text):
    check_name(name)
    from workbench.project import Busy
    content=initial_content(kind,text)
    try:publish(library,key,folder,name,content)
    except local_members.ChangedReference as error:
        raise Busy("所选目录已改变，请关闭并重新选择目录") from error
    return {"name":name,"kind":kind,"size":len(content or b"")}


def initial_content(kind,text):
    if kind=="directory" and text=="":return None
    if kind!="file" or not isinstance(text,str):raise ValueError("新建类型或内容无效")
    content=text.encode("utf8")
    if len(content)>LIMIT:raise ValueError("文件超过 16 MiB")
    return content


def publish(library,key,folder,name,content):
    from contextlib import nullcontext
    import local_publication
    import local_skill_store

    with library.selected(key) as (project,lease,_):
        project.check(lease,"write")
        with local_members.checked_member(project,lease,library.member_key,folder,writable_directory=True) as (parent,directory,_stat):
            if not directory:
                raise ValueError("请选择工程目录")
            local_members.parts("/".join(filter(None,(folder["path"],name))))
            stage = local_publication.staging(parent) if content is not None else nullcontext()
            with stage as opened:
                if opened is not None:
                    local_skill_store.write_bytes(opened[0], content)
                with project.transaction(write=True) as db:
                    project.authorize(db,lease,"write")
                    with local_members.checked_member(project,lease,library.member_key,folder,writable_directory=True):
                        if any(n.casefold() == name.casefold() for n, _ in local_members.entries(parent)):
                            raise FileExistsError(name)
                        if opened is None:
                            local_publication.create_directory(parent, name)
                        else:
                            opened[1](name)
