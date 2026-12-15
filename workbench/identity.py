"""Windows & POSIX identity, safe filesystem checks, and process-tree primitives."""
from contextlib import contextmanager
import ctypes as ct
import hashlib
from pathlib import Path
import os
import re
import signal
import stat as stat_mod
import subprocess

_PID_IDENTITY_CACHE: dict[tuple, object] = {}

if os.name == "nt":
    from ctypes import wintypes as wt

    def function(dll, name, args, result=wt.BOOL):
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
        return fn

    def checked(result):
        if not result:
            raise ct.WinError(ct.get_last_error())
        return result

    class Attributes(ct.Structure):
        _fields_ = [("length", wt.DWORD), ("descriptor", ct.c_void_p), ("inherit", wt.BOOL)]

    class _IoCounters(ct.Structure):
        _fields_ = [
            ("ReadOperationCount", ct.c_ulonglong),
            ("WriteOperationCount", ct.c_ulonglong),
            ("OtherOperationCount", ct.c_ulonglong),
            ("ReadTransferCount", ct.c_ulonglong),
            ("WriteTransferCount", ct.c_ulonglong),
            ("OtherTransferCount", ct.c_ulonglong),
        ]

    class _JobBasicLimits(ct.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ct.c_longlong),
            ("PerJobUserTimeLimit", ct.c_longlong),
            ("LimitFlags", wt.DWORD),
            ("MinimumWorkingSetSize", ct.c_size_t),
            ("MaximumWorkingSetSize", ct.c_size_t),
            ("ActiveProcessLimit", wt.DWORD),
            ("Affinity", ct.c_size_t),
            ("PriorityClass", wt.DWORD),
            ("SchedulingClass", wt.DWORD),
        ]

    class _JobExtendedLimits(ct.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JobBasicLimits),
            ("IoInfo", _IoCounters),
            ("ProcessMemoryLimit", ct.c_size_t),
            ("JobMemoryLimit", ct.c_size_t),
            ("PeakProcessMemoryUsed", ct.c_size_t),
            ("PeakJobMemoryUsed", ct.c_size_t),
        ]

    kernel = ct.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    security = ct.WinDLL("advapi32", use_last_error=True, winmode=0x800)
    _DEFAULT_KERNEL = kernel
    _DEFAULT_SECURITY = security

    local_free = function(kernel, "LocalFree", [ct.c_void_p], ct.c_void_p)
    close_handle = function(kernel, "CloseHandle", [wt.HANDLE], wt.BOOL)
    _get_current_process = function(kernel, "GetCurrentProcess", [], wt.HANDLE)
    _open_process = function(kernel, "OpenProcess", [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE)
    _get_exit_code_process = function(kernel, "GetExitCodeProcess", [wt.HANDLE, ct.POINTER(wt.DWORD)], wt.BOOL)
    _get_process_times = function(kernel, "GetProcessTimes", [wt.HANDLE] + [ct.POINTER(wt.FILETIME)] * 4, wt.BOOL)
    _wait_single = function(kernel, "WaitForSingleObject", [wt.HANDLE, wt.DWORD], wt.DWORD)
    _create_dir_w = function(kernel, "CreateDirectoryW", [wt.LPCWSTR, ct.POINTER(Attributes)], wt.BOOL)
    _create_job_w = function(kernel, "CreateJobObjectW", [ct.c_void_p, wt.LPCWSTR], wt.HANDLE)
    _set_job_info = function(kernel, "SetInformationJobObject", [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD], wt.BOOL)
    _assign_job = function(kernel, "AssignProcessToJobObject", [wt.HANDLE, wt.HANDLE], wt.BOOL)
    _terminate_job = function(kernel, "TerminateJobObject", [wt.HANDLE, wt.UINT], wt.BOOL)

    _get_token_info = function(
        security, "GetTokenInformation", [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD)], wt.BOOL
    )
    _convert_sid_to_str = function(security, "ConvertSidToStringSidW", [ct.c_void_p, ct.POINTER(wt.LPWSTR)], wt.BOOL)
    _open_process_token = function(security, "OpenProcessToken", [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)], wt.BOOL)
    _convert_str_to_sid = function(security, "ConvertStringSidToSidW", [wt.LPCWSTR, ct.POINTER(ct.c_void_p)], wt.BOOL)
    _convert_sddl = function(
        security,
        "ConvertStringSecurityDescriptorToSecurityDescriptorW",
        [wt.LPCWSTR, wt.DWORD, ct.POINTER(ct.c_void_p), ct.c_void_p],
        wt.BOOL,
    )
    _get_named_sec_info = function(
        security,
        "GetNamedSecurityInfoW",
        [wt.LPWSTR, ct.c_int, wt.DWORD, ct.POINTER(ct.c_void_p), ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.POINTER(ct.c_void_p)],
        wt.DWORD,
    )
else:
    wt = None
    kernel = None
    security = None
    _DEFAULT_KERNEL = None
    _DEFAULT_SECURITY = None

    def function(dll, name, args, result=None):
        def _unsupported(*_a, **_k):
            raise OSError(f"Win32 API {name} unavailable on POSIX")
        return _unsupported

    def checked(result):
        if not result:
            raise OSError("Operation failed")
        return result

    def local_free(_ptr):
        return None

    def close_handle(_h):
        return True


def is_reparse_or_link(path: str | Path) -> bool:
    """Detect POSIX/Windows symlinks AND Windows directory junctions / mount points (`FILE_ATTRIBUTE_REPARSE_POINT`)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(
        stat_mod.S_ISLNK(st.st_mode)
        or (getattr(st, "st_file_attributes", 0) & 0x400)
        or getattr(os.path, "isjunction", lambda _: False)(path)
    )


def sha256_file(path: str | Path) -> str:
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def atomic_write_bytes(
    dest: Path,
    data: bytes,
    *,
    fsync: bool = False,
    mode: int = 0o600,
    retry_perm: bool = False,
) -> None:
    from sciauto import fs_atomic
    fs_atomic.atomic_write_bytes(dest, data, fsync=fsync, mode=mode, retry_perm=retry_perm)


def _posix_process_stat(pid):
    for cand in (f"/proc/{int(pid)}/task/{int(pid)}/stat", f"/proc/{int(pid)}/stat"):
        p = Path(cand)
        if p.is_file():
            raw = p.read_text(encoding="utf-8", errors="replace")
            return raw.rsplit(")", 1)[1].split()
    raise FileNotFoundError(str(pid))


def _posix_birth(pid: int) -> int:
    try:
        return int(_posix_process_stat(pid)[19])
    except Exception:
        return 1


def token_sid(token):
    size = wt.DWORD()
    _get_token_info(token, 1, None, 0, ct.byref(size))
    if not 0 < size.value <= 65536:
        raise OSError("Windows token has no supported user information")
    buf = ct.create_string_buffer(size.value)
    checked(_get_token_info(token, 1, buf, size, ct.byref(size)))
    sid = ct.cast(buf, ct.POINTER(ct.c_void_p))[0]
    return sid_text(sid)


def sid_text(sid):
    output = wt.LPWSTR()
    checked(_convert_sid_to_str(sid, ct.byref(output)))
    try:
        return output.value
    finally:
        local_free(ct.cast(output, ct.c_void_p))


def current_sid():
    if os.name != "nt":
        uid = os.getuid() if hasattr(os, "getuid") else 0
        return f"posix-uid-{uid}"
    pid = os.getpid()
    cache_ok = kernel is _DEFAULT_KERNEL and security is _DEFAULT_SECURITY
    if cache_ok:
        cached = _PID_IDENTITY_CACHE.get(("sid", pid))
        if isinstance(cached, str):
            return cached
    proc = _get_current_process()
    token = wt.HANDLE()
    checked(_open_process_token(proc, 8, ct.byref(token)))
    try:
        sid = token_sid(token)
    finally:
        checked(close_handle(token))
    if cache_ok:
        _PID_IDENTITY_CACHE[("sid", pid)] = sid
    return sid


def process_birth(handle):
    times = [wt.FILETIME() for _ in range(4)]
    checked(_get_process_times(handle, *(ct.byref(value) for value in times)))
    return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime


def current_process():
    pid = os.getpid()
    if os.name != "nt":
        return pid, _posix_birth(pid)
    cache_ok = kernel is _DEFAULT_KERNEL
    if cache_ok:
        cached = _PID_IDENTITY_CACHE.get(("proc", pid))
        if isinstance(cached, tuple):
            return cached
    res = (pid, process_birth(_get_current_process()))
    if cache_ok:
        _PID_IDENTITY_CACHE[("proc", pid)] = res
    return res


def process_create_token(pid: int) -> int | None:
    """Return 64-bit OS process-creation timestamp token for live `pid` (`None` if dead or inaccessible)."""
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            handle = _open_process(0x1000, False, int(pid))
            if not handle:
                return None
            try:
                exit_code = wt.DWORD(0)
                if not _get_exit_code_process(handle, ct.byref(exit_code)) or int(exit_code.value) != 259:
                    return None
                times = [wt.FILETIME() for _ in range(4)]
                if not _get_process_times(handle, *(ct.byref(v) for v in times)):
                    return 1
                return (int(times[0].dwHighDateTime) << 32) | int(times[0].dwLowDateTime)
            finally:
                close_handle(handle)
        except Exception:
            return None
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass
    except OSError:
        return None
    return _posix_birth(int(pid))


def attach_win_job_kill_on_close(proc: subprocess.Popen):
    if os.name != "nt":
        return None
    try:
        job = _create_job_w(None, None)
        if not job:
            return None
        info = _JobExtendedLimits()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _set_job_info(job, 9, ct.byref(info), ct.sizeof(info)):
            close_handle(job)
            return None
        if not _assign_job(job, wt.HANDLE(int(proc._handle))):
            close_handle(job)
            return None
        return (kernel, job)
    except Exception:
        return None


def terminate_process_tree(
    proc: subprocess.Popen | None,
    *,
    job_ctx=None,
    communicate: bool = False,
    timeout: float = 4.0,
) -> None:
    job_killed = False
    if job_ctx is not None and os.name == "nt":
        _k32, job = job_ctx
        try:
            job_killed = bool(_terminate_job(job, 1))
        except (OSError, ValueError):
            pass
        try:
            close_handle(job)
        except (OSError, ValueError):
            pass
    if proc is None:
        return
    if (job_ctx is None or job_killed) and proc.poll() is not None:
        return
    if os.name == "nt":
        if not job_killed:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=timeout,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, ProcessLookupError, ValueError):
            pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        if communicate:
            proc.communicate(timeout=2)
        else:
            proc.wait(timeout=2)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass


def invalid_process_identity(pid, birth):
    limit = 0xffffffff if os.name == "nt" else 0x7fffffff
    return (pid is not None and (type(pid) is not int or not 0 < pid <= limit)
            or birth is not None and (type(birth) is not int or birth <= 0))


def definitely_exited(pid, birth, *, wait_ms=0):
    """Allow a bounded Windows Job shutdown wait only when explicitly requested."""
    if not pid or not birth or invalid_process_identity(pid, birth):
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return True
        except (OSError, OverflowError):
            return False
        try:
            fields = _posix_process_stat(pid)
            return fields[0] == "Z" or int(fields[19]) != int(birth)
        except (OSError, ValueError, IndexError):
            return False
    handle = _open_process(0x101000, False, pid)
    if not handle:
        return ct.get_last_error() == 87
    try:
        return process_birth(handle) != birth or _wait_single(handle, min(150, max(0, wait_ms))) == 0
    finally:
        checked(close_handle(handle))


def valid_sid(sid):
    if isinstance(sid, str) and re.fullmatch(r"posix-uid-(?:0|[1-9]\d{0,9})", sid, re.ASCII):
        return sid
    if not isinstance(sid, str) or not re.fullmatch(r"S-1-(?:0|[1-9]\d{0,14})(?:-(?:0|[1-9]\d{0,9})){1,15}", sid, re.ASCII):
        raise ValueError("需要有效的 Windows 用户 SID")
    if os.name == "nt":
        out = ct.c_void_p()
        checked(_convert_str_to_sid(sid, ct.byref(out)))
        local_free(out)
    return sid


def private_directory(path):
    if os.name != "nt":
        os.mkdir(path, 0o700)
        os.chmod(path, 0o700)
        st = os.lstat(path)
        if stat_mod.S_ISLNK(st.st_mode) or (st.st_mode & 0o077) != 0:
            raise PermissionError("私有控制目录权限校验失败")
        return
    with private_security_descriptor() as desc:
        attrs = Attributes(ct.sizeof(Attributes), desc, False)
        checked(_create_dir_w(str(path), ct.byref(attrs)))


@contextmanager
def private_security_descriptor():
    sid = current_sid()
    sddl = f"O:{sid}D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)"
    desc = ct.c_void_p()
    checked(_convert_sddl(sddl, 1, ct.byref(desc), None))
    try:
        yield desc
    finally:
        local_free(desc)


def directory_key(path):
    path = Path(path).absolute()
    if path.resolve(strict=True) != path:
        raise PermissionError("工程路径包含重定向")
    stat = path.stat(follow_symlinks=False)
    reparse = getattr(stat, "st_file_attributes", 0) & 0x400
    if not stat.st_ino or not stat_mod.S_ISDIR(stat.st_mode) or reparse:
        raise PermissionError("无法绑定工程目录对象")
    return f"{stat.st_dev:x}-{stat.st_ino:x}"


def file_owner(path):
    if os.name != "nt":
        st = os.lstat(path)
        return f"posix-uid-{st.st_uid}"
    sid, descriptor = ct.c_void_p(), ct.c_void_p()
    error = _get_named_sec_info(str(path), 1, 1, ct.byref(sid), None, None, None, ct.byref(descriptor))
    if error:
        raise ct.WinError(error)
    try:
        return sid_text(sid)
    finally:
        local_free(descriptor)
