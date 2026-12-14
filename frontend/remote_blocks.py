"""Portable, bounded SSH block operations for a single account on the peer."""
import base64
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile

BLOCK = 4 << 20


class MissingBlock(ValueError):
    """A block disappeared or changed after the initial inventory."""


def checked(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def cache(home, source):
    checked(re.fullmatch("[0-9a-f]{32}",source), "invalid project")
    folder = home / (".sciauto-blocks-" + source)
    folder.mkdir(mode=0o700, exist_ok=True)
    checked(not folder.is_symlink() and folder.is_dir(), "invalid cache")
    return folder


def entry(folder, key):
    checked(re.fullmatch("[0-9a-f]{64}", key), "invalid digest")
    return folder / key


def read_block(folder, key):
    path = entry(folder, key)
    checked(not path.is_symlink() and path.is_file(), "missing block")
    with path.open("rb") as stream:
        block = stream.read(BLOCK + 1)
    checked(len(block) <= BLOCK and sha(block) == key, "invalid block")
    return block


def missing(folder, keys):
    for key in keys:
        try:
            read_block(folder, key)
        except (ValueError, OSError):
            yield key


def store(folder, blocks):
    size = 0
    for key, encoded in blocks.items():
        path = entry(folder, key)
        raw = base64.b64decode(encoded,validate=True)
        size += len(raw)
        checked(size <= BLOCK and sha(raw) == key, "corrupt upload")
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            pending = Path(temp) / "block"
            pending.write_bytes(raw)
            os.replace(pending, path)
    return {"stored":list(blocks),"bytes":size}


def exchange(home, req):
    folder = cache(home, req["source"])
    if req["op"] == "block-plan":
        return {"missing":list(missing(folder, req["keys"]))}
    return store(folder, req["blocks"])


def _cache_entries(directory):
    for name in sorted(os.listdir(directory)):
        if not re.fullmatch("[0-9a-f]{64}",name):
            continue
        st=os.stat(name,dir_fd=directory,follow_symlinks=False)
        if stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_size<=BLOCK:
            yield name,st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns


def _tree_bytes(folder):
    total=0
    for base,_,files in os.walk(folder,followlinks=False):
        for leaf in files:
            st=(Path(base)/leaf).lstat()
            if stat.S_ISREG(st.st_mode):
                total+=st.st_size
    return total


def storage(path,req,source):
    """Account only for managed blocks, never remove a snapshot or a job output."""
    folder=cache(path.parent,source)
    if os.name!="posix":
        raise ValueError("远端缓存管理需要 Linux 或 macOS 主机")
    fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        entries=list(_cache_entries(fd))
        token=sha(repr((source,req["intent"],entries)).encode("ascii"))
        total=sum(row[3] for row in entries)
        if req["op"]=="storage-info":
            return dict(blocks=len(entries),cacheBytes=total,snapshotBytes=_tree_bytes(path/"files"),confirmation=token)
        checked(req.get("confirmation")==token,"远端缓存已变化，请重新查看空间后确认")
        for name,dev,ino,size,modified,changed in entries:
            st=os.stat(name,dir_fd=fd,follow_symlinks=False)
            checked((st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)==
                    (dev,ino,size,modified,changed),"远端缓存已变化，请重新查看空间")
            os.unlink(name,dir_fd=fd)
        return dict(removedBytes=total,blocks=len(entries))
    finally:
        os.close(fd)


def assemble(root, req, member):
    folder = cache(root.parents[2], req["manifest"]["source"])
    blank = bytes(BLOCK)
    root.mkdir()
    for name in req["manifest"]["directories"]:
        member(root, name).mkdir(parents=True,exist_ok=True)
    hashes = {}
    for name, item in req["inventory"].items():
        dest = member(root, name)
        dest.parent.mkdir(parents=True,exist_ok=True)
        digest = hashlib.sha256()
        with dest.open("xb") as output:
            previous = object()
            for key in item["blocks"]:
                if key != previous:
                    try:
                        raw = read_block(folder,key)
                    except (ValueError, OSError) as error:
                        raise MissingBlock(key) from error
                    previous, zeros = key, raw == blank
                if zeros:
                    output.seek(len(raw),os.SEEK_CUR)
                else:
                    output.write(raw)
                digest.update(raw)
            output.truncate()
        checked(digest.hexdigest()==item["sha256"] and dest.stat().st_size==item["size"],"corrupt snapshot")
        hashes[name]=digest.hexdigest()
    return hashes


def signature(stream):
    st = os.fstat(stream.fileno())
    checked(stat.S_ISREG(st.st_mode) and st.st_nlink == 1,"invalid result")
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def _open_result(root, path):
    if os.name != "posix":
        checked(path.resolve(strict=True) == path and path.is_file(), "invalid result file")
        return path.open("rb")
    # Anchor the whole walk at the authenticated copy, even if a running task
    # renames a directory between two components. Never block on a new FIFO.
    from contextlib import ExitStack
    parts = path.relative_to(root).parts
    directory = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        parent = os.open(root, directory)
        stack.callback(os.close, parent)
        for component in parts[:-1]:
            parent = os.open(component, directory, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        return os.fdopen(fd, "rb")


def download(root, req, member):
    name = req["artifact"]
    checked(name.startswith("files/") and not any(p.startswith(".sciauto") for p in name.split("/")),"invalid result path")
    path = member(root, name)
    offset = req["offset"]
    checked(type(offset) is int and offset >= 0, "invalid result offset")
    changed = {"path": name, "offset": offset, "changed": True}
    try:
        opened = _open_result(root, path)
    except FileNotFoundError:
        if offset:
            return changed
        raise
    with opened as stream:
        identity = signature(stream)
        if offset and identity != req["identity"]:
            return changed
        checked(0 <= offset <= identity[2],"invalid result offset")
        info = {"path":name,"offset":offset,"identity":identity,"size":identity[2]}
        if offset == 0:
            digest = hashlib.sha256()
            for piece in iter(lambda:stream.read(BLOCK),b""):
                digest.update(piece)
            info["sha256"]=digest.hexdigest()
        stream.seek(offset)
        block = stream.read(BLOCK)
        if signature(stream) != identity:
            return changed
    return dict(info,data=base64.b64encode(block).decode("ascii"),blockHash=sha(block))
