"""Per-user download destination and exclusive publication of completed desktop exports."""
from contextlib import ExitStack, contextmanager
from itertools import count
import os
from pathlib import Path
import secrets
import local_publication
import local_skill_store
from types import SimpleNamespace
from urllib.parse import unquote

import local_members
from local_folder_picker import pick_directory
from local_upload import check_name
from workbench import turns
from workbench.identity import directory_key
from workbench.project import Busy


EMPTY = {"path": None, "identity": None, "version": None}
TABLE = "download_destination"


def read_row(db):
    if turns.exists(db, TABLE):
        row = db.execute("SELECT path,identity,version FROM download_destination WHERE id=1").fetchone()
        return dict(row)
    return EMPTY.copy()


@contextmanager
def profile(library, write=False):
    with library.profile_scope(None) as (project, lease), project.transaction(write=write) as db:
        project.authorize(db, lease, "write" if write else "read")
        yield db


def current(library):
    if not library.personal_path.exists():
        return EMPTY.copy()
    with profile(library) as db:
        return read_row(db)


def require_version(row, version):
    if row["version"] != version:
        raise Busy("下载目录已更改，请重新操作")


def update(library, selected, version):
    path = Path(selected).resolve(strict=True) if selected else None
    identity = directory_key(path) if path else None
    library.personal_id()
    with profile(library, write=True) as db:
        require_version(read_row(db), version)
        db.execute("""CREATE TABLE IF NOT EXISTS download_destination(
            id INTEGER PRIMARY KEY CHECK(id=1),path TEXT,identity TEXT,version TEXT NOT NULL)""")
        db.execute("""INSERT INTO download_destination(id,path,identity,version) VALUES(1,?,?,?)
                      ON CONFLICT(id) DO UPDATE SET path=excluded.path,identity=excluded.identity,version=excluded.version""",
                   (str(path) if path else None, identity, secrets.token_hex(16)))
        return read_row(db)


def settings(library, op, version):
    row = current(library)
    if op == "choose":
        selected = pick_directory(row["path"])
        row = update(library, selected, version) if selected else current(library)
    elif op == "reset":
        row = update(library, None, version)
    elif op != "read":
        raise ValueError("下载设置操作无效")
    return {"path": row["path"], "version": row["version"]}


@contextmanager
def hold_folder(row):
    import stat as stat_mod
    if not row["path"]:
        raise Busy("请重新选择下载目录")
    path = Path(row["path"])
    with ExitStack() as stack:
        fd = stack.enter_context(local_members.root_fd(SimpleNamespace(path=path.anchor)))
        for part in path.parts[1:]:
            fd = stack.enter_context(local_members.child_fd(fd, part, share=3))
            st = os.fstat(fd)
            if (getattr(st, "st_file_attributes", 0) & local_members.REPARSE) or stat_mod.S_ISLNK(st.st_mode):
                raise Busy("下载目录已改变，请重新选择")
        st = os.fstat(fd)
        if f"{st.st_dev:x}-{st.st_ino:x}" != row["identity"] or directory_key(path) != row["identity"]:
            raise Busy("下载目录已改变，请重新选择")
        yield fd


def copy_body(source, target, size):
    if size < 0:
        raise ValueError("下载长度无效")
    while size:
        piece = source.read(min(size, 256 * 1024))
        if not piece:
            raise ValueError("下载内容不完整")
        local_skill_store.write_bytes(target, piece)
        size -= len(piece)


def fit_component(text, units):
    return text.encode("utf-16-le")[:units * 2].decode("utf-16-le", errors="ignore")


def numbered(destination, index):
    marker = f" ({index})"
    suffix = fit_component(destination.suffix, 254 - len(marker))
    available = 255 - len(marker) - len(suffix.encode("utf-16-le")) // 2
    return destination.with_name(fit_component(destination.stem, available) + marker + suffix)


def destination_name(destination, index, byte_limit):
    candidate = numbered(destination, index).name if index else destination.name
    if byte_limit is None or len(os.fsencode(candidate)) <= byte_limit:
        return candidate
    marker = f" ({index})" if index else ""
    # Keep the collision marker intact even when the extension uses most of NAME_MAX.
    first = destination.stem[:1]
    available = byte_limit - len(os.fsencode(first + marker))
    suffix = os.fsencode(destination.suffix)[:available].decode("utf-8", "ignore")
    stem_limit = byte_limit - len(os.fsencode(marker + suffix))
    stem = os.fsencode(destination.stem)[:stem_limit].decode("utf-8", "ignore")
    return stem + marker + suffix


def save(library, version, name, stream, size, connected=lambda: None, body_finished=lambda: None):
    check_name(name)
    row = current(library)
    require_version(row, version)
    with hold_folder(row) as parent, local_publication.staging(parent) as (fd, commit):
        copy_body(stream, fd, size)
        body_finished()
        with profile(library, write=True) as db:
            require_version(read_row(db), version)
            connected()
            with hold_folder(row):
                destination = Path(name)
                byte_limit = os.fpathconf(parent, "PC_NAME_MAX") if os.name != "nt" else None
                for index in count():
                    leaf = destination_name(destination, index, byte_limit)
                    try:
                        commit(leaf)
                        return {"name": leaf, "size": size}
                    except FileExistsError:
                        continue


def receive(library, handler):
    headers = handler.headers
    if headers.get_content_type() != "application/octet-stream":
        raise ValueError("下载请求格式无效")
    name = unquote(headers["X-SCIAuto-Name"] or "", errors="strict")
    return save(library, headers["X-SCIAuto-Folder"], name, handler.rfile,
                int(headers.get("Content-Length", "-1")), handler.connected,
                getattr(handler, "body_finished", lambda: None))
