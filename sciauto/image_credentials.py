"""One current-user credential for the official OpenAI Images endpoint (Windows Vault / POSIX 0600)."""
from contextlib import contextmanager
import ctypes as ct
import os
from pathlib import Path
import re
import secrets
import stat as stat_mod
import sys

TARGET = "SCIAuto/OpenAI/Images"

if os.name == "nt":
    from ctypes import wintypes as wt

    class Credential(ct.Structure):
        _fields_ = [
            ("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR),
            ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME),
            ("CredentialBlobSize", wt.DWORD), ("CredentialBlob", ct.c_void_p),
            ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD), ("Attributes", ct.c_void_p),
            ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR),
        ]


def _safe_directory(meta, managed):
    mode = stat_mod.S_IMODE(meta.st_mode)
    if not stat_mod.S_ISDIR(meta.st_mode):
        raise PermissionError("Images 凭据目录类型错误")
    if managed:
        if meta.st_uid != os.geteuid() or mode != 0o700:
            raise PermissionError("Images 凭据目录必须由当前用户拥有且权限为 0700")
    elif meta.st_uid not in (0, os.geteuid()) or mode & 0o022 and not (
            meta.st_uid == 0 and mode & stat_mod.S_ISVTX):
        raise PermissionError("Images 凭据上级目录不安全")


@contextmanager
def _credential_directory(*, create, exclusive):
    import fcntl
    base = Path(os.environ.get("SCIAUTO_CREDENTIAL_DIR") or (Path.home() / ".config/sciauto/credentials"))
    base = base.absolute()
    if len(base.parts) < 2 or ".." in base.parts:
        raise PermissionError("Images 凭据目录无效")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(base.anchor, flags)
    try:
        for index, part in enumerate(base.parts[1:], 2):
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    yield None
                    return
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                    os.fsync(fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            except (NotADirectoryError, PermissionError) as exc:
                raise PermissionError("Images 凭据目录类型、权限或链接无效") from exc
            os.close(fd)
            fd = child
            _safe_directory(os.fstat(fd), index == len(base.parts))
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        _safe_directory(os.fstat(fd), True)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _credential_file(parent, name):
    if parent is None:
        yield None
        return
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:
        yield None
        return
    except OSError as exc:
        raise PermissionError("Images 凭据文件无法安全打开") from exc
    with os.fdopen(fd, "rb", buffering=0) as stream:
        st = os.fstat(fd)
        if (not stat_mod.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1
                or stat_mod.S_IMODE(st.st_mode) not in (0o400, 0o600)):
            raise PermissionError("Images 凭据必须是当前用户的私有普通文件")
        yield stream


_OFFICIAL_FILE = "openai_images.key"


@contextmanager
def _slot_directory(name, *, create=False):
    """Reclaim only private unpublished files belonging to this slot, under the writer lock."""
    with _credential_directory(create=create, exclusive=True) as parent:
        if parent is not None:
            pattern = re.compile(r"\.sciauto-" + re.escape(name) + r"-[0-9a-f]{32}\.tmp")
            for entry in os.listdir(parent):
                if not pattern.fullmatch(entry):
                    continue
                info = os.stat(entry, dir_fd=parent, follow_symlinks=False)
                if (stat_mod.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                        and info.st_nlink == 1 and stat_mod.S_IMODE(info.st_mode) == 0o600):
                    os.unlink(entry, dir_fd=parent)
                    os.fsync(parent)
        yield parent


def _replace_private(parent, name, value):
    with _credential_file(parent, name):
        pass
    tmp = f".sciauto-{name}-{secrets.token_hex(16)}.tmp"
    fd = os.open(tmp, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    with os.fdopen(fd, "w+b") as stream:
        st = os.fstat(fd)
        published = False
        try:
            stream.write(value)
            stream.flush()
            os.fsync(fd)
            stream.seek(0)
            if stream.read(len(value) + 1) != value:
                raise OSError("Images 凭据暂存校验失败")
            os.replace(tmp, name, src_dir_fd=parent, dst_dir_fd=parent)
            published = True
            os.fsync(parent)
            with _credential_file(parent, name) as current:
                if current is None or not os.path.samestat(st, os.fstat(current.fileno())):
                    raise OSError("Images 凭据提交后身份已变化")
        finally:
            if not published:
                try:
                    named = os.stat(tmp, dir_fd=parent, follow_symlinks=False)
                    if os.path.samestat(st, named):
                        os.unlink(tmp, dir_fd=parent)
                except FileNotFoundError:
                    pass


def _posix_store(value: bytes) -> None:
    validate(value)
    with _slot_directory(_OFFICIAL_FILE, create=True) as parent:
        _replace_private(parent, _OFFICIAL_FILE, value)


def _posix_revision() -> str | None:
    with _slot_directory(_OFFICIAL_FILE) as parent, _credential_file(parent, _OFFICIAL_FILE) as stream:
        if stream is None:
            return None
        st = os.fstat(stream.fileno())
        return f"{st.st_dev}:{st.st_ino}:{st.st_mtime_ns}"


def _posix_read() -> str | None:
    with _slot_directory(_OFFICIAL_FILE) as parent, _credential_file(parent, _OFFICIAL_FILE) as stream:
        if stream is None:
            return None
        raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError("Images 凭据长度无效")
        return validate(raw.strip()).decode("ascii")


_VAULT_API = None


def vault():
    global _VAULT_API
    if _VAULT_API is None:
        api = ct.WinDLL("advapi32.dll", use_last_error=True, winmode=0x800)
        api.CredWriteW.argtypes = [ct.POINTER(Credential), wt.DWORD]
        api.CredWriteW.restype = wt.BOOL
        api.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(ct.POINTER(Credential))]
        api.CredReadW.restype = wt.BOOL
        api.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
        api.CredDeleteW.restype = wt.BOOL
        api.CredFree.argtypes = [ct.c_void_p]
        api.CredFree.restype = None
        _VAULT_API = api
    return _VAULT_API


def validate(value):
    if not re.fullmatch(rb"sk-[A-Za-z0-9_-]{12,2400}", value):
        raise ValueError("OpenAI Images 项目密钥格式无效")
    return value


def store(value):
    if os.name != "nt":
        return _posix_store(value)
    _windows_store(TARGET, validate(value))


def _windows_store(target, value):
    blob = ct.create_string_buffer(value)
    entry = Credential(Type=1, TargetName=target, UserName="SCIAuto Images",
                       CredentialBlobSize=len(value), CredentialBlob=ct.addressof(blob), Persist=2)
    try:
        if not vault().CredWriteW(ct.byref(entry), 0):
            raise ct.WinError(ct.get_last_error())
    finally:
        ct.memset(blob, 0, len(blob))


def revision():
    """Return target metadata without copying the credential blob."""
    if sys.platform != "win32":
        return _posix_revision()
    api = vault()
    ref = ct.POINTER(Credential)()
    if not api.CredReadW(TARGET, 1, 0, ct.byref(ref)):
        error = ct.get_last_error()
        if error == 1168:
            return None
        raise ct.WinError(error)
    try:
        stamp = ref.contents.LastWritten
        return str((stamp.dwHighDateTime << 32) | stamp.dwLowDateTime)
    finally:
        api.CredFree(ref)


def read():
    if os.name != "nt":
        return _posix_read()
    raw = _windows_read(TARGET)
    return validate(raw).decode("ascii") if raw is not None else None


def _windows_read(target):
    api = vault()
    ref = ct.POINTER(Credential)()
    if not api.CredReadW(target, 1, 0, ct.byref(ref)):
        error = ct.get_last_error()
        if error == 1168:  # ERROR_NOT_FOUND
            return None
        raise ct.WinError(error)
    try:
        return ct.string_at(ref.contents.CredentialBlob, ref.contents.CredentialBlobSize)
    finally:
        api.CredFree(ref)


if __name__ == "__main__":
    store(sys.stdin.buffer.read(2561).rstrip(b"\r\n"))
