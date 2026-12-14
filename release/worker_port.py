"""SCIAuto frozen reader. One broker and one confined child per bounded request."""
from contextlib import ExitStack, contextmanager
import ctypes as ct
from ctypes import wintypes as w
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time


ASSETS = {"sciauto-worker.exe","python312.dll","vcruntime140.dll","vcruntime140_1.dll","encodings.zip","LICENSE.txt"}
SPAWN_LOCK = threading.Lock()
KERNEL = ct.WinDLL("kernel32", use_last_error=True)


def api(name, result, args):
    fn = getattr(KERNEL, name)
    fn.restype, fn.argtypes = result, args
    return fn


close_handle = api("CloseHandle",w.BOOL,[w.HANDLE])
open_process = api("OpenProcess",w.HANDLE,[w.DWORD,w.BOOL,w.DWORD])
get_times = api("GetProcessTimes",w.BOOL,[w.HANDLE]+[ct.POINTER(w.FILETIME)]*4)
wait = api("WaitForSingleObject",w.DWORD,[w.HANDLE,w.DWORD])
peek = api("PeekNamedPipe",w.BOOL,[w.HANDLE,ct.c_void_p,w.DWORD,ct.c_void_p,ct.POINTER(w.DWORD),ct.c_void_p])


def creation(handle):
    values = [w.FILETIME() for _ in range(4)]
    if not get_times(handle,*(ct.byref(f) for f in values)):
        raise ct.WinError(ct.get_last_error())
    return values[0].dwHighDateTime << 32 | values[0].dwLowDateTime


def pin_directory(stack, path):
    create = api("CreateFileW",w.HANDLE,[w.LPCWSTR,w.DWORD,w.DWORD,ct.c_void_p,w.DWORD,w.DWORD,w.HANDLE])
    for part in [*reversed(path.parents),path]:
        handle = create(str(part),128,3,None,3,0x02200000,None)
        if handle == w.HANDLE(-1).value:
            raise ct.WinError(ct.get_last_error())
        stack.callback(close_handle,handle)
        if part.lstat().st_file_attributes & 0x400:
            raise ValueError("linked runtime directory")


def check_build_sources(meta,source):
    if not meta["native"] or {k.removeprefix("worker/"):v for k,v in source.items() if k.startswith("worker/")}!=meta["native"]:
        raise ValueError("native reader sources differ from frozen release")
    if not meta["hacl"] or meta["hacl"]!={k:v for k,v in source.items() if k.startswith("third_party/hacl/source/")}:
        raise ValueError("native hash library differs from frozen release")


def installation(stack, path, expected, source, held):
    path = Path(path).absolute()
    pin_directory(stack,path.parent/"runtime")
    raw = stack.enter_context(held(path)).read(16385)
    if len(raw)>16384 or hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError("worker installation receipt")
    meta = json.loads(raw)
    if (meta["protocol"],set(meta["assets"]),meta["program"])!=(1,ASSETS,source["worker/version.py"]):
        raise ValueError("worker installation does not serve this program")
    check_build_sources(meta,source)
    for name, digest in meta["assets"].items():
        file = stack.enter_context(held(path.parent/"runtime"/name))
        if hashlib.file_digest(file,"sha256").hexdigest()!=digest:
            raise ValueError("worker runtime asset differs: "+name)
    return path.parent/"runtime/sciauto-worker.exe"


class MemberIdentity(ct.Structure):
    # BY_HANDLE_FILE_INFORMATION is the wire identity emitted by the native reader.
    _fields_ = [("attributes", w.DWORD), ("created", w.FILETIME), ("accessed", w.FILETIME),
                ("written", w.FILETIME), ("volume", w.DWORD), ("size_high", w.DWORD),
                ("size_low", w.DWORD), ("links", w.DWORD), ("index_high", w.DWORD),
                ("index_low", w.DWORD)]

    @property
    def index(self):
        return self.index_high << 32 | self.index_low

    @property
    def size(self):
        return self.size_high << 32 | self.size_low


def member_identity(fd):
    info = MemberIdentity()
    query = api("GetFileInformationByHandle", w.BOOL, [w.HANDLE, ct.POINTER(MemberIdentity)])
    if not query(msvcrt.get_osfhandle(fd), ct.byref(info)):
        raise ct.WinError(ct.get_last_error())
    return info


@contextmanager
def result_mapping(size):
    if not 0<=size<=1048576:
        raise ValueError("文件核验限 1 MiB")
    create=api("CreateFileMappingW",w.HANDLE,[w.HANDLE,ct.c_void_p,w.DWORD,w.DWORD,w.DWORD,w.LPCWSTR])
    view=api("MapViewOfFile",ct.c_void_p,[w.HANDLE,w.DWORD,w.DWORD,w.DWORD,ct.c_size_t])
    unmap=api("UnmapViewOfFile",w.BOOL,[ct.c_void_p])
    handle=create(w.HANDLE(-1),None,4,0,max(1,size),None)
    if not handle:
        raise ct.WinError(ct.get_last_error())
    with ExitStack() as cleanup:
        cleanup.callback(close_handle,handle)
        pointer=view(handle,4,0,0,max(1,size))
        if not pointer:
            raise ct.WinError(ct.get_last_error())
        cleanup.callback(unmap,pointer)
        yield handle,pointer


@contextmanager
def inheritable(handles):
    with SPAWN_LOCK,ExitStack() as cleanup:
        for handle in handles:
            prior=os.get_handle_inheritable(handle)
            os.set_handle_inheritable(handle,True)
            cleanup.callback(os.set_handle_inheritable,handle,prior)
        yield


class Reader:
    def __init__(self, exe, source, digest, held):
        self.exe, self.source, self.digest, self.held = exe, source, digest, held

    @contextmanager
    def start(self,fd=None):
        with self.held(self.source) as stream, ExitStack() as stack:
            handle = msvcrt.get_osfhandle(stream.fileno())
            ticket = secrets.token_hex(16)
            startup = subprocess.STARTUPINFO()
            handles=[handle]
            selected=None
            if fd is not None:
                stat=member_identity(fd)
                mapped,ptr=stack.enter_context(result_mapping(stat.size))
                handles.extend([msvcrt.get_osfhandle(fd),mapped])
                selected=(stat,ptr)
            startup.lpAttributeList={"handle_list":handles}
            command=[str(self.exe),"--broker",str(handle),ticket,*map(str,handles[1:])]
            with inheritable(handles):
                p=subprocess.Popen(command,startupinfo=startup,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE,bufsize=0,cwd=os.environ["SystemRoot"]+"/System32",
                                   env={"SystemRoot":os.environ["SystemRoot"]},creationflags=subprocess.CREATE_NO_WINDOW,close_fds=True)
            stack.callback(p._handle.Close)
            for pipe in (p.stdin,p.stdout,p.stderr):
                stack.callback(pipe.close)
            run = Request(p,ticket,member_identity(stream.fileno()),self.digest,selected)
            try:
                yield run
            finally:
                run.close()


class Request:
    def __init__(self,p,ticket,stat,digest,selected=None):
        self.selected=selected
        self.p,self.ticket,self.stat,self.digest = p,ticket,stat,digest
        self.child = None
        self.outcome = None
        self.sent = False

    def line(self):
        deadline = time.monotonic()+8
        handle = msvcrt.get_osfhandle(self.p.stdout.fileno())
        line = bytearray()
        while time.monotonic()<deadline and len(line)<256:
            count = w.DWORD()
            if not peek(handle,None,0,None,ct.byref(count),None):
                break
            if count.value:
                line.extend(self.p.stdout.read(1))
                if line.endswith(b"\n"):
                    return line.decode("ascii").strip()
            elif self.p.poll() is None:
                time.sleep(.005)
            else:
                break
        if self.p.poll() is not None:
            raise RuntimeError("Worker startup: "+self.p.stderr.read(512).decode(errors="replace"))
        raise RuntimeError("Worker startup timed out")

    def ready(self):
        kind,nonce,child,born,broker,birth = self.line().split()
        if (kind,nonce,int(broker),int(birth))!=("READY",self.ticket,self.p.pid,creation(int(self.p._handle))):
            raise ValueError("broker identity")
        original = open_process(0x101000,False,int(child))
        if not original:
            raise ct.WinError(ct.get_last_error())
        try:
            if creation(original)!=int(born) or wait(original,0)!=258:
                raise ValueError("worker identity")
        except BaseException:
            close_handle(original)
            raise
        self.child = original
        self.child_pid,self.child_birth,self.broker_birth = int(child),int(born),int(birth)

    def grant(self):
        if not self.child or self.sent:
            raise ValueError("invalid grant state")
        if self.p.stdin.write(b"G")!=1:
            raise OSError("incomplete worker grant")
        self.sent = True
        if self.line()!="RESUMED "+self.ticket:
            raise ValueError("broker did not confirm resume")

    def drain(self):
        if self.outcome is None:
            try:
                self.outcome = self.p.communicate(timeout=12)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.outcome = self.p.communicate(timeout=5)
                raise TimeoutError("original broker deadline")
        return self.outcome

    def result(self):
        out,err = self.drain()
        if not self.sent or self.p.returncode!=0 or err:
            raise RuntimeError("Worker failed: "+err[:512].decode(errors="replace"))
        source,version,*data,closed=out.decode("ascii").splitlines()
        self.verify_binding(source,closed)
        if not re.fullmatch(r"SCIAuto P[0-9]+\.[0-9]+",version):
            raise ValueError("unexpected version record")
        if self.selected is not None:
            return self.selected_result(data)
        if data:
            raise ValueError("unexpected worker data")
        return version

    def verify_binding(self,source,closed):
        kind,serial,identity,size,digest = source.split()
        actual = kind,int(serial),int(identity),int(size),digest
        if actual!=("SOURCE",self.stat.volume,self.stat.index,self.stat.size,self.digest):
            raise ValueError("child did not consume the bound source object")
        if closed!=f"CLOSED {self.ticket} {self.child_pid} 0" or wait(self.child,0)!=0:
            raise ValueError("original worker closure")

    def selected_result(self,records):
        record,=records
        stat,pointer=self.selected
        data=ct.string_at(pointer,stat.size)
        expected=f"DATA {stat.volume} {stat.index} {len(data)} {hashlib.sha256(data).hexdigest()}"
        if record!=expected:
            raise ValueError("所选文件身份或字节摘要不一致")
        return data

    def close(self):
        try:
            out,err = self.drain()
            if self.child and not self.sent:
                expected = f"CLOSED {self.ticket} {self.child_pid} 17"
                if self.p.returncode or err or out.decode("ascii").splitlines()!=[expected]:
                    raise RuntimeError("suspended worker cancellation unconfirmed")
        finally:
            if self.child:
                if wait(self.child,10000)!=0:
                    raise RuntimeError("original worker closure unconfirmed")
                if not close_handle(self.child):
                    raise ct.WinError(ct.get_last_error())
                self.child = None
