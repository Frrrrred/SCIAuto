"""Hold the verified optical source and its backend modules for an authorized caller."""
from contextlib import ExitStack, contextmanager
import ctypes as ct
from ctypes import wintypes as w
import hashlib
import importlib.abc
import importlib.util
import json
import msvcrt
import os
from pathlib import Path
import re
import subprocess
import sys


def digest(data):
    return hashlib.sha256(data).hexdigest()


def held(path):
    create = ct.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ct.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == w.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    stream = os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")
    stat = os.fstat(stream.fileno())
    if stat.st_file_attributes & 0x400 or stat.st_nlink != 1:
        stream.close()
        raise ValueError("source object is linked")
    return stream


def mounted_volume(medium):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = [str(shell), "-NoProfile", "-NonInteractive", "-File", str(Path(__file__).with_name("medium.ps1")),
               "query", str(medium)]
    result = subprocess.run(command, check=True, capture_output=True)
    info = json.loads(result.stdout.decode("utf-8-sig"))
    root = info["Root"]
    if (not info["Attached"] or not os.path.samefile(info["Backing"], medium) or
        not re.fullmatch(r"\\\\\?\\Volume\{[0-9a-fA-F-]{36}\}\\", root)):
        raise ValueError("the medium and volume are not bound by Windows")
    flags, serial = w.DWORD(), w.DWORD()
    get = ct.WinDLL("kernel32", use_last_error=True).GetVolumeInformationW
    get.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD, ct.POINTER(w.DWORD), ct.POINTER(w.DWORD),
                    ct.POINTER(w.DWORD), w.LPWSTR, w.DWORD]
    if not get(root, None, 0, ct.byref(serial), None, ct.byref(flags), None, 0):
        raise ct.WinError(ct.get_last_error())
    if not flags.value & 0x80000:
        raise ValueError("source volume is writable")
    return {"root":str(Path(root)),"device":info["Device"],"flags":flags.value,"serial":serial.value,
            "filesystem":info["FileSystem"],"read_only":True}


def mount_info(medium):
    return Path(mounted_volume(medium)["root"])


class FixedModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, blobs, root):
        self.root, self.blobs, self.loaded = root, blobs, {}

    def find_spec(self, fullname, path=None, target=None):
        if fullname.partition(".")[0] not in ("workbench", "sciauto"):
            return None
        stem = fullname.replace(".", "/")
        filename = stem + "/__init__.py" if stem + "/__init__.py" in self.blobs else stem + ".py"
        if filename not in self.blobs:
            raise ModuleNotFoundError(fullname)
        spec = importlib.util.spec_from_loader(fullname, self, is_package=filename.endswith("/__init__.py"))
        spec.loader_state = filename
        return spec

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        key = module.__spec__.loader_state
        module.__file__ = str(self.root / key)
        self.loaded[key] = digest(self.blobs[key])
        exec(compile(self.blobs[key], module.__file__, "exec"), module.__dict__)


def pin_leaves(stack, root, hashes, observations):
    if not hashes:
        raise ValueError("empty source table")
    actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    if actual != set(hashes):
        raise ValueError("optical source namespace differs from the release")
    blobs = {}
    retained = 0
    for name, expected in hashes.items():
        stream = stack.enter_context(held(root / name))
        data = stream.read((1 << 20) + 1)
        retained += len(data)
        if retained > 1 << 20 or digest(data) != expected:
            raise ValueError("source hash or limit differs")
        stat = os.fstat(stream.fileno())
        observations[name] = {"volume":str(stat.st_dev),"file_id":str(stat.st_ino),"bytes":len(data)}
        blobs[name] = data
    return blobs


@contextmanager
def verified_projection(args):
    with ExitStack() as stack:
        raw = stack.enter_context(held(args.capsule)).read(65537)
        if len(raw) > 65536 or digest(raw) != args.expected:
            raise ValueError("unrecognized source capsule")
        capsule = json.loads(raw)
        backing = stack.enter_context(held(args.medium))
        if hashlib.file_digest(backing, "sha256").hexdigest() != capsule["medium_sha256"]:
            raise ValueError("wrong backing bytes")
        initial = mounted_volume(args.medium)
        root = Path(initial["root"])
        observations = {}
        blobs = pin_leaves(stack, root, capsule["image"]["source"], observations)
        try:
            if __package__:
                from .worker_port import Reader, installation
            else:
                from worker_port import Reader, installation
            source = "worker/version.py"
            exe = installation(stack,args.worker_install,args.worker_digest,capsule["image"]["source"],held)
            yield Reader(exe,root/source,digest(blobs[source]),held), FixedModules(blobs, root)
        finally:
            if mounted_volume(args.medium) != initial:
                raise ValueError("source changed before close")


@contextmanager
def frozen_backend(args):
    with verified_projection(args) as (reader, finder):
        sys.meta_path.insert(0, finder)
        try:
            yield reader
        finally:
            sys.meta_path.remove(finder)


def frozen_version(args,project,lease):
    return frozen_read(args,project,lease)


def frozen_read(args, project, lease, fd=None):
    # The HTTP host serves concurrent requests. Load this pinned adapter privately.
    with verified_projection(args) as (reader, finder):
        spec = finder.find_spec("workbench.frozen_worker")
        adapter = importlib.util.module_from_spec(spec)
        finder.exec_module(adapter)
        return adapter.read_version(project,lease,reader) if fd is None else adapter.read(project,lease,reader,fd)
