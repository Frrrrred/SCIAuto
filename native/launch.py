"""Pin the P1 controller and compile inputs before admitting this grant."""
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import sys
import types


ROOT = Path(__file__).resolve().parents[1]
CONTROLLERS = ("build", "check_sources", "observe", "qualify")


def source_paths():
    for folder in ("native", "sciauto", "tests"):
        yield from (ROOT / folder).rglob("*.py")
    yield ROOT / "native/p1_parent.cpp"
    for pattern in ("*.c", "*.h"):
        yield from (ROOT / "third_party/hacl/source").rglob(pattern)


def hold_file(path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


def pin_sources(stack):
    versions, code = {}, {}
    for path in sorted(source_paths()):
        data = stack.enter_context(hold_file(path)).read()
        key = path.relative_to(ROOT).as_posix()
        versions[key] = hashlib.sha256(data).hexdigest()
        if path.parent == ROOT / "native" and path.stem in CONTROLLERS:
            code[path.stem] = (path, data)
    encoded = json.dumps(versions, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest(), code


def load_controllers(code):
    for name in CONTROLLERS:
        path, data = code[name]
        module = types.ModuleType(name)
        module.__file__ = str(path)
        sys.modules[name] = module
        exec(compile(data, str(path), "exec"), module.__dict__)
    return sys.modules["qualify"]


def main():
    with ExitStack() as stack:
        digest, code = pin_sources(stack)
        if sys.argv[1:] == ["--fingerprint"]:
            print(digest)
            return True
        coordinator = load_controllers(code)
        return coordinator.qualify(coordinator.arguments(), digest)


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
