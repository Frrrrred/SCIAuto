"""One-shot Linux filesystem worker for approved scaffold publications.

The controller passes a read-only project-root descriptor and one bounded request.
All named changes take place after Landlock has restricted this process.
"""
from contextlib import ExitStack, contextmanager
import ctypes
import errno
import fcntl
import hashlib
import json
import os
import signal
import stat
import struct
import sys

LIMIT = 16 * 1024 * 1024
LIBC = ctypes.CDLL(None, use_errno=True)


def checked(value):
    if value < 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))
    return value


def restrict(root):
    if not stat.S_ISDIR(os.fstat(root).st_mode) or fcntl.fcntl(root, fcntl.F_GETFL) & os.O_ACCMODE:
        raise PermissionError("写入进程需要只读工程目录句柄")
    if sys.platform != "linux" or os.uname().machine not in ("x86_64", "aarch64") or not hasattr(LIBC, "renameat2"):
        raise OSError(errno.ENOTSUP, "缺少已验证的 Linux 文件发布接口")
    if checked(LIBC.syscall(444, 0, 0, 1)) < 3:
        raise OSError(errno.ENOTSUP, "需要 Landlock ABI 3")
    checked(LIBC.prctl(38, 1, 0, 0, 0))  # PR_SET_NO_NEW_PRIVS
    checked(LIBC.prctl(47, 4, 0, 0, 0))  # PR_CAP_AMBIENT_CLEAR_ALL
    header = ctypes.create_string_buffer(struct.pack("=Ii", 0x20080522, 0))
    empty_caps = ctypes.create_string_buffer(24)  # two v3 effective/permitted/inheritable sets
    checked(LIBC.capset(header, empty_caps))
    handled = (1 << 15) - 1  # ABI 3 filesystem rights, including REFER and TRUNCATE.
    allow = sum(1 << bit for bit in (1, 2, 3, 4, 5, 7, 8, 13, 14))
    rules = checked(LIBC.syscall(444, ctypes.c_char_p(struct.pack("=Q", handled)), 8, 0))
    try:
        checked(LIBC.syscall(445, rules, 1, ctypes.c_char_p(struct.pack("=Qi", allow, root)), 0))
        checked(LIBC.syscall(446, rules, 0))
    finally:
        os.close(rules)


def key(fd):
    s = os.fstat(fd)
    return f"{s.st_dev:x}-{s.st_ino:x}"


def component(name):
    if not isinstance(name, str) or not name or name in (".", "..") or "/" in name or "\x00" in name:
        raise ValueError("无效的骨架名称")
    return name


@contextmanager
def descriptor(fd):
    try:
        yield fd
    finally:
        os.close(fd)


def directory(stack, root, reference):
    parts, expected = reference
    fd = root
    for part in parts:
        fd = stack.enter_context(descriptor(os.open(component(part), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                                                     dir_fd=fd)))
    if key(fd) != expected:
        raise PermissionError("骨架目录身份已改变")
    return fd


def version(fd):
    s = os.fstat(fd)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_size > LIMIT:
        raise PermissionError("骨架文件类型或大小无效")
    digest = hashlib.sha256()
    with os.fdopen(os.dup(fd), "rb") as stream:
        stream.seek(0)
        remaining = s.st_size
        while remaining:
            part = stream.read(min(remaining, 262144))
            if not part:
                raise PermissionError("骨架文件已改变")
            digest.update(part)
            remaining -= len(part)
    return [key(fd), digest.hexdigest()]


def read_handle(parent, name):
    return descriptor(os.open(component(name), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent))


def lease_read(fd):
    fcntl.fcntl(fd, fcntl.F_SETSIG, signal.SIGURG)
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_RDLCK)


def rename_new(src, name, dst, target):
    checked(LIBC.renameat2(src, os.fsencode(name), dst, os.fsencode(target), 1))


def copy_metadata(model, fd):
    st = os.fstat(model)
    if st.st_mode & (stat.S_ISUID | stat.S_ISGID):
        raise PermissionError("不能复制特权文件")
    if (st.st_uid, st.st_gid) != (os.fstat(fd).st_uid, os.fstat(fd).st_gid):
        os.fchown(fd, st.st_uid, st.st_gid)
    os.fchmod(fd, stat.S_IMODE(st.st_mode))
    original = {a: os.getxattr(model, a) for a in os.listxattr(model)}
    for a in os.listxattr(fd):
        if a not in original:
            os.removexattr(fd, a)
    for a, value in original.items():
        if a not in os.listxattr(fd) or os.getxattr(fd, a) != value:
            os.setxattr(fd, a, value)


def publish(parent, name, data, model):
    with descriptor(os.open(".", os.O_TMPFILE | os.O_RDWR, 0o600, dir_fd=parent)) as fd:
        with os.fdopen(os.dup(fd), "wb") as stream:
            stream.write(data)
        if model is not None:
            copy_metadata(model, fd)
        os.fsync(fd)
        os.link(f"/proc/self/fd/{fd}", name, dst_dir_fd=parent, follow_symlinks=True)
        os.fsync(parent)
        return key(fd)


def perform(root, req, data):
    op = req["op"]
    if op == "ready":
        return key(root)
    with ExitStack() as stack:
        parent = directory(stack, root, req["parent"])
        name = component(req["name"])
        if op == "mkdir":
            os.mkdir(name, 0o700, dir_fd=parent)
            os.fsync(parent)
            with descriptor(os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)) as fd:
                return key(fd)
        if op in ("put", "preflight"):
            model = None
            if req.get("model"):
                folder, leaf, expected = req["model"]
                model = stack.enter_context(read_handle(directory(stack, root, folder), leaf))
                lease_read(model)
                if version(model) != expected:
                    raise PermissionError("手记已改变")
            if op == "preflight":
                with descriptor(os.open(".", os.O_TMPFILE | os.O_RDWR, 0o600, dir_fd=parent)) as scratch:
                    if model is not None:
                        copy_metadata(model, scratch)
                return key(parent)
            return publish(parent, name, data, model)
        if op == "move":
            dest = directory(stack, root, req["dest"])
            target = component(req["target"])
            fd = stack.enter_context(read_handle(parent, name))
            lease_read(fd)
            if version(fd) != req["expected"]:
                raise PermissionError("待认领文件已改变")
            rename_new(parent, name, dest, target)
            with read_handle(dest, target) as claimed:
                if key(claimed) != key(fd):
                    # Return the displaced object only into an empty public name.
                    rename_new(dest, target, parent, name)
                    raise PermissionError("认领期间文件已改变")
            os.fsync(parent)
            os.fsync(dest)
            return key(fd)
        raise ValueError("无效的骨架写入操作")


def main():
    try:
        root = int(sys.argv[1])
        restrict(root)
        req = json.loads(sys.stdin.buffer.readline(65536))
        size = req.get("size", 0)
        if type(size) is not int or not 0 <= size <= LIMIT:
            raise ValueError("骨架文件大小无效")
        data = sys.stdin.buffer.read(size + 1)
        if len(data) != size:
            raise ValueError("骨架消息不完整")
        print(json.dumps({"id": perform(root, req, data)}))
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc), "errno": getattr(exc, "errno", None) or errno.EINVAL}))


if __name__ == "__main__":
    main()
