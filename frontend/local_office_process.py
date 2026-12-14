"""Run each LibreOffice/child conversion in a request-owned Windows Job or POSIX process group."""
from contextlib import ExitStack, suppress
import ctypes as ct
import os
import signal
import subprocess
import time

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

if os.name == "nt":
    import _winapi
    from ctypes import wintypes as wt

    kernel = ct.WinDLL("kernel32", use_last_error=True)

    def api(name, result, *args):
        function = getattr(kernel, name)
        function.restype, function.argtypes = result, args
        return function

    create = api("CreateJobObjectW", wt.HANDLE, ct.c_void_p, wt.LPCWSTR)
    set_info = api("SetInformationJobObject", wt.BOOL, wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
    query = api("QueryInformationJobObject", wt.BOOL, wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD, ct.c_void_p)
    assign = api("AssignProcessToJobObject", wt.BOOL, wt.HANDLE, wt.HANDLE)
    terminate = api("TerminateJobObject", wt.BOOL, wt.HANDLE, wt.UINT)
    resume = api("ResumeThread", wt.DWORD, wt.HANDLE)

    class BasicLimits(ct.Structure):
        _fields_ = [("process_time", ct.c_int64), ("job_time", ct.c_int64), ("flags", wt.DWORD),
                    ("min_working", ct.c_size_t), ("max_working", ct.c_size_t), ("active", wt.DWORD),
                    ("affinity", ct.c_size_t), ("priority", wt.DWORD), ("scheduling", wt.DWORD)]

    class Limits(ct.Structure):
        _fields_ = [("basic", BasicLimits), ("io", ct.c_uint64 * 6), ("memory", ct.c_size_t * 4)]

    class Accounting(ct.Structure):
        _fields_ = [("times", ct.c_int64 * 4), ("faults", wt.DWORD), ("total", wt.DWORD),
                    ("active", wt.DWORD), ("terminated", wt.DWORD)]

    def checked(result):
        if not result:
            raise ct.WinError(ct.get_last_error())
        return result
else:
    def assign(_job, _proc):
        return True

    def checked(result):
        return result


def new_job(stack):
    if os.name != "nt":
        return {"pids": []}
    job = checked(create(None, None))
    stack.callback(_winapi.CloseHandle, job)
    limits = Limits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    checked(set_info(job, 9, ct.byref(limits), ct.sizeof(limits)))
    return job


def member_handles(job, stack):
    capacity = 16
    while True:
        length = 8 + capacity * ct.sizeof(ct.c_size_t)
        ids = ct.create_string_buffer(length)
        if query(job, 3, ids, length, None):
            break
        if ct.get_last_error() != 234:  # ERROR_MORE_DATA
            raise ct.WinError(ct.get_last_error())
        capacity *= 2
    count = wt.DWORD.from_buffer(ids, 4).value
    handles = []
    for pid in (ct.c_size_t * count).from_buffer(ids, 8):
        try:
            handle = _winapi.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        except OSError as error:
            if error.winerror == 87:
                continue
            raise
        stack.callback(_winapi.CloseHandle, handle)
        handles.append(handle)
    return handles


def stop_job(job, process):
    if os.name != "nt":
        pid = process.pid if hasattr(process, "pid") else int(process)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(pid, sig)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                if hasattr(process, "poll") and process.poll() is not None:
                    return
                with suppress(ProcessLookupError):
                    os.kill(pid, 0)
                    time.sleep(0.05)
                    continue
                return
        return

    with ExitStack() as stack:
        handles = member_handles(job, stack)
        checked(terminate(job, 1))
        for handle in [process, *handles]:
            if _winapi.WaitForSingleObject(handle, 10000) != _winapi.WAIT_OBJECT_0:
                raise OSError("文档转换进程未及时退出")
    status = Accounting()
    deadline = time.monotonic() + 10
    while True:
        checked(query(job, 1, ct.byref(status), ct.sizeof(status), None))
        if not status.active:
            return
        if time.monotonic() >= deadline:
            raise OSError("文档转换进程未及时退出")
        time.sleep(.05)


def launch(stack, job, args, folder, *, startup=None, env=None):
    if os.name != "nt":
        proc = subprocess.Popen(
            list(args),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(folder),
            env=env,
            start_new_session=True,
            close_fds=True,
        )
        stack.callback(stop_job, job, proc)
        return proc

    flags = _NO_WINDOW | 0x4  # CREATE_SUSPENDED
    process, thread, _, _ = _winapi.CreateProcess(str(args[0]), subprocess.list2cmdline(args),
            None, None, startup is not None, flags, env, str(folder), startup or subprocess.STARTUPINFO())
    stack.callback(_winapi.CloseHandle, process)
    stack.callback(_winapi.CloseHandle, thread)
    try:
        checked(assign(job, process))
    except OSError:
        _winapi.TerminateProcess(process, 1)
        _winapi.WaitForSingleObject(process, _winapi.INFINITE)
        raise
    stack.callback(stop_job, job, process)
    if resume(thread) == 0xffffffff:
        raise ct.WinError(ct.get_last_error())
    return process


def run(args, folder, authorize, timeout):
    with ExitStack() as stack:
        job = new_job(stack)
        temp = os.path.abspath(folder)
        env = dict(os.environ, TMP=temp, TEMP=temp, TMPDIR=temp)
        process = launch(stack, job, args, folder, env=env)
        deadline = time.monotonic() + timeout
        if os.name != "nt":
            while process.poll() is None:
                authorize()
                if time.monotonic() >= deadline:
                    raise TimeoutError("文档转换超时")
                time.sleep(0.15)
            authorize()
            return process.returncode
        while _winapi.WaitForSingleObject(process, 150) == _winapi.WAIT_TIMEOUT:
            authorize()
            if time.monotonic() >= deadline:
                raise TimeoutError("文档转换超时")
        authorize()
        return _winapi.GetExitCodeProcess(process)
