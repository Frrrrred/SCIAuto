"""Download large SSH artifacts in verified blocks before publishing in the project."""
import base64
from contextlib import contextmanager, ExitStack
import errno
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
from tempfile import NamedTemporaryFile

from local_downloads import destination_name
import local_members
import local_publication
import local_skill_store
from local_upload import check_name
import local_remote_project as projects
from remote_blocks import BLOCK, sha
from workbench.project import Busy


class _Restart(Exception):
    """A verified response or local receipt proves this partial file is stale."""


class _Superseded(_Restart):
    """The peer confirmed the newer version selected by the user."""


def checked_reply(transfer,state,reply):
    args=projects.request_for("block-get",transfer.record)
    tag=sha(args["credential"].encode())[:16]
    if (reply.get("path"),reply.get("offset"),reply.get("generation"),reply.get("role"),reply.get("credentialTag"))!=(
            transfer.item,state["offset"],args["expected"],"owner",tag):
        raise ValueError("文件路径、进度或工程凭据不符")
    if reply.get("changed") is True or (
            state["offset"] and (reply["identity"]!=state["identity"] or reply["size"]!=state["size"])):
        raise _Restart("远程结果已改变")
    data=base64.b64decode(reply["data"],validate=True)
    if sha(data)!=reply["blockHash"] or len(data)!=min(BLOCK,reply["size"]-state["offset"]):
        raise ValueError("远程结果分块校验失败")
    return data


def _prefix(transfer):
    scope = transfer.intent + "/" + transfer.item
    return "remote-" + sha(scope.encode())[:24] + "_"


def _identity(info):
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _ordinary(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= BLOCK
            and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _read_part(transfer, state, leaf):
    if not re.fullmatch(r"remote-[a-z0-9_]+\.part", leaf):
        raise _Restart("暂存记录无效")
    path = transfer.profile.control / leaf
    expected = state.get("proofs", {}).get(leaf)  # Old records have only a final SHA-256.
    try:
        before = path.lstat()
        if not _ordinary(before) or (expected is not None and expected != _identity(before)):
            raise _Restart("暂存文件已改变")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags | getattr(os, "O_BINARY", 0)), "rb") as stream:
            # Windows Python can report creation time via lstat and change time via fstat.
            if not os.path.samestat(os.fstat(stream.fileno()), before):
                raise _Restart("暂存文件已改变")
            return stream.read(BLOCK + 1)
    except FileNotFoundError as exc:
        raise _Restart("暂存文件已丢失") from exc


def _discard(transfer, state):
    # Legacy records can still finish, but cannot prove ownership for deletion.
    prefix = _prefix(transfer)
    for leaf in state["parts"]:
        if not leaf.startswith(prefix) or not re.fullmatch(r"remote-[a-z0-9_]+\.part", leaf):
            continue
        path = transfer.profile.control / leaf
        try:
            info = path.lstat()
            if _ordinary(info) and _identity(info) == state.get("proofs", {}).get(leaf):
                path.unlink()
        except OSError:
            pass  # A cleanup failure cannot undo a published file.


@contextmanager
def result_staging(parent):
    # Some Docker volumes and macOS have no O_TMPFILE. Only use an exclusive
    # same-directory hard link, never a rename which could replace a result.
    with ExitStack() as stack:
        try:
            normal=stack.enter_context(local_publication.staging(parent))
        except OSError as exc:
            if os.name=="nt" or exc.errno not in (errno.ENOTSUP,errno.EOPNOTSUPP,errno.EINVAL):
                raise
        else:
            yield normal
            return
        name=".sciauto-"+secrets.token_hex(16)+".part"
        fd=os.open(name,os.O_RDWR|os.O_CREAT|os.O_EXCL,0o600,dir_fd=parent)
        stack.callback(os.close,fd)
        def same():
            return os.path.samestat(os.fstat(fd),os.stat(name,dir_fd=parent,follow_symlinks=False))
        def publish_new(leaf):
            if not same():
                raise Busy("结果暂存文件已变更")
            os.link(name,leaf,src_dir_fd=parent,dst_dir_fd=parent,follow_symlinks=False)
        try:
            yield fd,publish_new
        finally:
            if same():
                os.unlink(name,dir_fd=parent)


def publish(transfer,state,name,result):
    digest=hashlib.sha256()
    source=transfer.source
    with local_members.scoped(source,"",writable_directory=True) as (parent,_,_,_), result_staging(parent) as (fd,commit):
        for leaf in state["parts"]:
            raw = _read_part(transfer, state, leaf)
            digest.update(raw)
            local_skill_store.write_bytes(fd,raw)
        if digest.hexdigest()!=state["sha256"] or os.fstat(fd).st_size!=state["size"]:
            raise _Restart("结果文件摘要校验失败")
        if state.get("expectedSha256") and digest.hexdigest() != state["expectedSha256"]:
            raise _Restart("取回的结果与本轮核验摘要不一致")
        os.fsync(fd)
        existing={n.casefold() for n,_ in local_members.entries(parent)}
        for i in range(len(existing)+1):
            leaf=destination_name(Path(name),i,None if os.name=="nt" else os.fpathconf(parent,"PC_NAME_MAX"))
            if leaf.casefold() not in existing:
                check_name(leaf)
                commit(leaf)
                result.update(name=leaf,sha256=state["sha256"])
                return
        raise Busy("工程中存在同名文件")


def receive(transfer,prior):
    parts=local_members.parts(transfer.item)
    if len(parts)<2 or parts[0]!="files":
        raise ValueError("请选择工程中的结果文件")
    try:
        return _receive(transfer, prior, parts[-1])
    except _Restart as exc:
        if prior:
            # A concurrent download may already have advanced past our receipt.
            expanded=transfer.receipts(prior)
            transfer.commit(prior, None)
            _discard(transfer, expanded)
        if isinstance(exc, _Superseded):
            raise Busy("旧版下载进度已失效，请重新取回当前版本。") from exc
        raise Busy(f"{exc}，本次下载已停止。请再次点击取回，从头下载。") from exc


def _confirm_replacement(transfer, expected):
    # A caller-supplied digest alone cannot invalidate somebody's download.
    # Offset zero returns a fresh full-file digest under the peer's pinned read.
    reply = transfer.exchange("block-get", artifact=transfer.item, offset=0, identity=None)
    try:
        checked_reply(transfer, {"offset": 0}, reply)
    except _Restart as exc:
        raise Busy("远端文件正在变化，未能核验新版本。已保留原下载进度。") from exc
    if reply.get("sha256") != expected:
        raise Busy("续传的文件与本轮核验摘要不一致，请先核对原下载。")
    raise _Superseded()


def _receive(transfer, prior, name):
    state=prior or dict(offset=0,identity=None,parts=[])
    expected = getattr(transfer, "expected_sha256", None) or state.get("expectedSha256")
    if expected and prior and expected != state["sha256"]:
        _confirm_replacement(transfer, expected)
    reply=transfer.exchange("block-get",artifact=transfer.item,offset=state["offset"],identity=state["identity"])
    raw=checked_reply(transfer,state,reply)
    if expected and not prior and reply["sha256"] != expected:
        raise Busy("远程文件与本轮核验的结果版本不一致，未取回。")
    offset=state["offset"]+len(raw)
    result=dict(doneBytes=offset,totalBytes=reply["size"],pending=offset<reply["size"],path=transfer.item)
    temp=NamedTemporaryFile(dir=transfer.profile.control,prefix=_prefix(transfer),suffix=".part",delete=False)
    leaf = Path(temp.name).name
    current = dict(parts=[leaf], proofs={})
    try:
        with temp:
            temp.write(raw)
            temp.flush()
            os.fsync(temp.fileno())
            original = os.fstat(temp.fileno())
        final = Path(temp.name).lstat()
        if not _ordinary(final) or not os.path.samestat(original, final):
            raise _Restart("暂存文件已改变")
        current["proofs"][leaf] = _identity(final)
        proofs = {**state.get("proofs", {}), **current["proofs"]}
        updated=dict(parts=state["parts"]+[leaf],proofs=proofs,offset=offset,size=reply["size"],
                     identity=reply["identity"],sha256=state.get("sha256") or reply["sha256"])
        if expected:
            updated["expectedSha256"] = expected
        if result["pending"]:
            transfer.commit(prior,updated)
            return result
        updated=transfer.receipts(dict(updated,pages=state.get("pages",0)))
        transfer.commit(prior,None,lambda:publish(transfer,updated,name,result))
    except BaseException:
        _discard(transfer, current)
        raise
    _discard(transfer, updated)
    return result
