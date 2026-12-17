"""CPython audit policy for a reviewed, disposable recomputation interpreter.

The guard depends only on the standard library. Audit events catch
accidental accesses in trusted scripts, not arbitrary native calls.
"""
import os
from pathlib import Path
import stat
import sys
import sysconfig


def _plain(root, path):
    """Check each existing component without following a redirect."""
    current = root
    for part in path.relative_to(root).parts:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return current == path
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return False
        if not stat.S_ISDIR(info.st_mode):
            return current == path and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    return True


def _checkpoint_caller(frame, target):
    # The generated _sci_io helpers, including tempfile's internal opener.
    while frame:
        code = frame.f_code
        if code.co_filename == "<recompute>":
            return code.co_name in ("read", "publish") and frame.f_locals.get("target") == target
        frame = frame.f_back
    return False


def _path(work, raw):
    path = Path(os.fsdecode(raw))
    if ".." in path.parts or (path.anchor and not path.is_absolute()):
        raise ValueError
    return work / path


def _loading(caller):
    # A package can read resources (e.g. its bundled timezone database)
    # while importlib initializes it. Never walk past the user script.
    while caller and caller.f_code.co_filename != "<recompute>":
        if caller.f_globals.get("__name__") in ("importlib._bootstrap_external",
                                               "_frozen_importlib_external", "zipimport"):
            return True
        caller = caller.f_back
    return False


class CopyAccess:
    _writing = os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND
    _filesystem = {"open", "os.listdir", "os.scandir", "os.rename", "os.remove", "os.mkdir"}
    _blocked = {
        "os.chdir", "os.chmod", "os.chown", "os.rmdir", "os.utime", "os.truncate", "os.link", "os.symlink",
        "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.forkpty", "os.system", "os.startfile",
        "os.setxattr", "os.removexattr", "subprocess.Popen", "pty.spawn", "sqlite3.load_extension",
    }

    def __init__(self, work, origin, inputs, outputs, slot):
        self._platform_probe = False
        self.work = work
        self.origin = Path(origin).resolve()
        self.inputs = {work / name for name in inputs}
        self.outputs = {work / name for name in outputs}
        self.slot = work / slot
        config = sysconfig.get_paths()
        self.libraries = {Path(config[key]) for key in ("stdlib", "platstdlib", "purelib", "platlib")}
        self.libraries.add(Path(sys.base_prefix) / "DLLs")
        self.library_parents = {path.parent for path in self.libraries}
        self.library_parents.add(Path(sys.prefix))

    def _import(self, path, caller):
        # Trust actual loader activity, not open('/.../python/Lib/...') in a script.
        if not _loading(caller):
            return False
        if path.is_relative_to(self.origin) or path.is_relative_to(self.work):
            return False
        if path in self.library_parents:
            return path.is_dir()
        return any(path.is_relative_to(lib) and path.resolve().is_relative_to(lib.resolve())
                   for lib in self.libraries)

    def _checkpoint(self, path, caller):
        inside = path.parent == self.slot.parent and (path == self.slot or path.name.startswith(".sci-saving-"))
        return (inside or path == self.slot.parent) and _checkpoint_caller(caller, self.slot)

    def _file(self, raw, writing, caller):
        path = _path(self.work, raw)
        if not path.is_relative_to(self.work):
            return not writing and self._import(path, caller)
        permitted = path in self.outputs or (not writing and path in self.inputs) or self._checkpoint(path, caller)
        return permitted and _plain(self.work, path)

    def _filesystem_access(self, event, args, caller):
        if event == "open":
            return self._file(args[0], args[2] & self._writing, caller)
        if event in ("os.listdir", "os.scandir"):
            return self._import(_path(self.work, args[0]), caller)
        if event == "os.rename":
            return args[2:] == (-1, -1) and all(self._file(path, True, caller) for path in args[:2])
        if event == "os.remove":
            return args[1] == -1 and self._file(args[0], True, caller)
        return self._output_directory(args)

    def _output_directory(self, args):
        # Staging already created every output parent. Allow mkdir(exist_ok=True)
        # on those existing directories without granting a new write scope.
        path = _path(self.work, args[0])
        return (args[2] == -1 and any(path in out.parents for out in self.outputs)
                and _plain(self.work, path) and path.is_dir())

    def allows(self, event, args):
        if event in self._filesystem:
            return self._filesystem_access(event, args, sys._getframe(2))
        if event == "sqlite3.connect":
            return args[0] == ":memory:"
        if event.startswith("socket."):
            return event == "socket.gethostname"  # platform.machine(), no network.
        return event not in self._blocked

    def audit(self, event, args):
        if self._platform_probe and event == "open" and args[0] == os.devnull:
            # CPython falls back to sys.getwindowsversion() on OSError.
            raise PermissionError("No shell during Windows version detection")
        try:
            if self.allows(event, args):
                return
        except (TypeError, ValueError, OSError, OverflowError, RuntimeError):
            pass
        # Only installed in the private child. Raising PermissionError alone
        # would let a broad except block produce a successful result anyway.
        try:
            os.write(2, b"SCIAUTO_COPY_ACCESS_DENIED\n")
        finally:
            os._exit(77)


def install(origin, inputs, outputs, slot):
    policy = CopyAccess(Path.cwd().resolve(), origin, inputs, outputs, slot)
    if policy.work.is_relative_to(policy.origin):
        raise ValueError("The recomputation directory must be outside the original project")
    sys.addaudithook(policy.audit)
    if sys.platform == "win32":
        # Warm the stdlib cache before any user code. If WMI is unavailable
        # the stdlib tries 'ver' with DEVNULL. Refuse that probe before spawn.
        import platform
        policy._platform_probe = True
        try:
            platform.uname()
        finally:
            policy._platform_probe = False
