"""Workspace manuscript protection shared by desk and academic writebacks."""
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import shutil
from .event_log import get_workspace_guard_lock
from . import agent_tools, hooks


def check_path(root, relative, *, write):
    root=Path(root)
    path,rel=agent_tools.resolve_workspace_path(root,relative)
    if path.is_file() and path.stat().st_nlink!=1:
        raise PermissionError("仅支持独立文稿文件")
    locks=hooks._list_blind_locks_readonly(root,strict=True)
    if agent_tools._is_blind_locked_nfc_nfd(rel,locks):
        raise PermissionError("文件处于盲法保护状态")
    if write and (agent_tools._is_in_workspace_git_persistence_target(root,rel) or any(check(rel,root) for check in (hooks._is_raw_protected_rel,
            hooks._is_control_plane_protected_rel,hooks._is_host_exec_persistence_rel))):
        raise PermissionError("该路径受工程写入策略保护")
    return path,rel

def snapshot(path,relative,operation):
    with path.open("rb") as stream:
        st=os.fstat(stream.fileno())
        if st.st_nlink!=1 or st.st_size>16*1024*1024: raise ValueError("需要独立且不超过 16 MiB 的文稿")
        raw=stream.read(st.st_size+1)
        if len(raw)!=st.st_size: raise ValueError("文稿读取期间已改变")
    identity=[relative,operation,st.st_dev,st.st_ino,sha256(raw).hexdigest()]
    return raw,sha256(json.dumps(identity).encode()).hexdigest()


def preview(root,relative,operation):
    path,rel=check_path(root,relative,write=False)
    raw,version=snapshot(path,rel,operation)
    return path,rel,raw,version


def apply(root,relative,operation,expected,before,text,guard=None):
    """Claim the reviewed file and install without replacing an intervening editor's file."""
    with get_workspace_guard_lock(root):
        if guard: guard()
        path,rel=check_path(root,relative,write=True)
        current,version=snapshot(path,rel,operation)
        if expected!=version or current!=before: raise ValueError("文稿版本已改变，请重新预览")
        output=(b"\xef\xbb\xbf" if before.startswith(b"\xef\xbb\xbf") else b"")+text.encode("utf-8")
        if output==current:return False
        staging=Path(tempfile.mkdtemp(prefix=".sciauto-edit-",dir=path.parent))
        previous=staging/"original"
        candidate=staging/"new"
        try:
            with candidate.open("xb") as stream:
                stream.write(output); stream.flush(); os.fsync(stream.fileno())
            shutil.copymode(path,candidate)
            if guard: guard()
            check_path(root,relative,write=True)
            os.rename(path,previous)
            try:
                if snapshot(previous,rel,operation)!=(before,expected):
                    raise ValueError("文稿版本已改变，请重新预览")
                os.link(candidate,path)
            except BaseException:
                # Never replace a newly arrived external version. Retain the displaced original if needed.
                try: os.link(previous,path)
                except FileExistsError as error:
                    raise RuntimeError(f"检测到并发保存，原版已保留在 {previous}") from error
                previous.unlink()
                raise
            previous.unlink()
        finally:
            candidate.unlink(missing_ok=True)
            if not previous.exists():staging.rmdir()
        return True

def write_new(root,relative,data,guard=None):
    """Publish new generated output without modifying an existing manuscript."""
    with get_workspace_guard_lock(root):
        target,_=check_path(root,relative,write=True)
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            staged=Path(tmp)/"output"
            staged.write_bytes(data)
            check_path(root,relative,write=True)
            if guard: guard()
            os.link(staged,target)
