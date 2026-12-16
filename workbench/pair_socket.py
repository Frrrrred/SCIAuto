"""Linux native Docker pairing over a private, read-only bind mount.

The host-only parent stays 0700. Only the leaf is mounted in the workbench,
whose UID is fixed by the workbench image, never by the installing account.
"""
from contextlib import contextmanager
from http.client import HTTPSConnection
import os
from pathlib import Path
import socket
import stat
import struct
from threading import Thread


WORKBENCH_UID = 1000
_SOCKET = "pair.sock"


def _grant(path, owner, client):
    """Grant only the workbench UID the necessary access, even with umask 077."""
    os.chmod(path, owner << 6)
    if os.getuid() == WORKBENCH_UID:
        return
    # Linux posix_acl_xattr_header v2, then ordered posix_acl_xattr_entry
    # records (linux/posix_acl_xattr.h). No setfacl or broad fallback chmod.
    unspecified = 0xFFFFFFFF
    entries = (
        (0x01, owner, unspecified),  # user_obj
        (0x02, client, WORKBENCH_UID),
        (0x04, 0, unspecified),      # group_obj
        (0x10, client, unspecified), # mask
        (0x20, 0, unspecified),      # other
    )
    acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)
    try:
        os.setxattr(path, "system.posix_acl_access", acl, follow_symlinks=False)
    except OSError as exc:
        raise PermissionError("无法设置工作台专用配对权限，请使用支持 POSIX ACL 的本机状态目录。") from exc


def grant_read(path):
    _grant(path, 6, 4)


def _validate_state(folder):
    state = folder.parent.parent
    if (folder.name != "client" or folder.parent.name != "host-pair" or state.resolve() != state
            or state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o022):
        raise PermissionError("宿主配对状态目录不安全")


def _prepare(folder):
    _validate_state(folder)
    for path in (folder.parent, folder):
        path.mkdir(mode=0o700, exist_ok=True)
        st = path.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise PermissionError("宿主配对目录无效")
        if path == folder.parent and st.st_mode & 0o077:
            raise PermissionError("宿主配对父目录必须仅允许当前用户访问")
    # Traverse the mount by known filename only; no listing or write access.
    _grant(folder, 7, 1)


@contextmanager
def _address(folder):
    # sockaddr_un.sun_path is short. The fd aliases the identical directory inode.
    fd = os.open(folder, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield f"/proc/self/fd/{fd}/{_SOCKET}"
    finally:
        os.close(fd)


class SocketHTTPSConnection(HTTPSConnection):
    """Keep HTTP, TLS hostname validation, pinning and bearer checks unchanged."""

    def __init__(self, folder, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.folder = folder

    def connect(self):
        if not stat.S_ISSOCK((self.folder / _SOCKET).lstat().st_mode):
            raise PermissionError("配对套接字无效")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stream:
            stream.settimeout(self.timeout)
            with _address(self.folder) as address:
                stream.connect(address)
            self.sock = self._context.wrap_socket(stream, server_hostname=self.host)


@contextmanager
def serve(server, folder: Path):
    """Use the same request slots, TLS context and grants as the loopback listener."""
    from socketserver import UnixStreamServer

    class Listener(UnixStreamServer):
        def process_request(self, request, client_address):
            server.process_request(request, ("127.0.0.1", 0))

    _prepare(folder)
    path = folder / _SOCKET
    if path.is_symlink() or (path.exists() and not path.is_socket()):
        raise PermissionError("配对套接字路径已被占用")
    path.unlink(missing_ok=True)
    with _address(folder) as address, Listener(address, None) as listener:
        _grant(path, 6, 2)
        thread = Thread(target=listener.serve_forever, args=(0.1,), daemon=True)
        thread.start()
        try:
            yield
        finally:
            listener.shutdown()
            thread.join()
