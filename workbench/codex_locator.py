"""Locate a local Codex CLI without running any shell or package-manager shim."""
import ctypes as ct
import os
from pathlib import Path
import shutil
import stat

from .codex_stdio import Unavailable

_FAMILY = "OpenAI.Codex_2p2nqsd0c76g0"


def _native_profile(home):
    # A redirected USERPROFILE must not inherit another profile's app registrations.
    buf = ct.create_unicode_buffer(260)
    shell = ct.WinDLL("shell32", winmode=0x800)
    hr = shell.SHGetFolderPathW(None, 0x4028, None, 0, buf)  # CSIDL_PROFILE | DONT_VERIFY
    return hr == 0 and Path(buf.value) == home


def _desktop_paths():
    """Ask Windows for registered packages of this publisher, never glob WindowsApps."""
    api = ct.WinDLL("kernel32", winmode=0x800)
    query = api.GetPackagesByPackageFamily
    count, length = ct.c_uint(), ct.c_uint()
    family = ct.c_wchar_p(_FAMILY)
    if query(family, ct.byref(count), None, ct.byref(length), None) != 122:  # insufficient buffer
        return
    names = (ct.c_wchar_p * count.value)()
    storage = ct.create_unicode_buffer(length.value)
    if query(family, ct.byref(count), names, ct.byref(length), storage):
        return

    def version(name):
        return tuple(map(int, name.split("_")[1].split(".")))

    for name in sorted(names[:count.value], key=version, reverse=True):
        size = ct.c_uint(32768)
        folder = ct.create_unicode_buffer(size.value)
        if not api.GetPackagePathByFullName(ct.c_wchar_p(name), ct.byref(size), folder):
            yield Path(folder.value) / "app/resources/codex.exe"


def _local(path):
    return (path.is_absolute() and len(path.drive) == 2 and ".." not in path.parts
            and not any(part.endswith((".", " ")) for part in path.parts)
            and ":" not in str(path)[2:] and ct.windll.kernel32.GetDriveTypeW(path.anchor) == 3)


def _resolve(path, depth=0):
    """Follow local installation junctions without traversing network links."""
    if depth > 8 or not _local(path):
        raise ValueError("invalid path")
    for entry in (*reversed(path.parents), path):
        if entry.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            target = Path(os.readlink(entry).removeprefix("\\\\?\\"))
            if not _local(target):
                raise ValueError("invalid link target")
            return _resolve(target / path.relative_to(entry), depth + 1)
    return path.resolve(strict=True)


def _native(path):
    """Reject renamed text files, DLLs, directories and unresolved execution aliases."""
    if path.name.lower() != "codex.exe":
        return False
    with path.open("rb") as stream:
        if stream.read(2) != b"MZ":
            return False
        stream.seek(60)
        stream.seek(int.from_bytes(stream.read(4), "little"))
        header = stream.read(24)
        return (len(header) == 24 and header[:4] == b"PE\0\0"
                and int.from_bytes(header[22:], "little") & 0x2002 == 2)


def _npm(prefix):
    # Current npm bundles use optional platform dependencies, nested or hoisted.
    scoped = prefix / "node_modules/@openai"
    package = scoped / "codex"
    for arch, cpu in (("x64", "x86_64"), ("arm64", "aarch64")):
        platform = "codex-win32-" + arch
        for root in (package / "node_modules/@openai" / platform, scoped / platform, package):
            vendor = root / "vendor" / (cpu + "-pc-windows-msvc")
            for sub in ("bin", "codex"):
                yield vendor / sub / "codex.exe", "npm"


def _implicit(path, cwd, source="path"):
    if path == cwd or (source != "npm" and "node_modules" in (part.lower() for part in path.parts)):
        return False
    if cwd.parent == cwd or not path.is_relative_to(cwd):
        return True
    # Starting from the user's home is common. Only allow the expected install
    # roots there, never a junction pointing back into an arbitrary project.
    if cwd != Path(os.getenv("USERPROFILE", "")):
        return False
    if source == "npm":
        return path.is_relative_to(Path(os.getenv("APPDATA", "")) / "npm")
    if source == "standalone":
        local = Path(os.getenv("LOCALAPPDATA", "")) / "Programs/OpenAI/Codex"
        return path.is_relative_to(local) or path.is_relative_to(cwd / ".codex/packages/standalone")
    return False


def _has_shim(prefix):
    for name in ("codex.cmd", "codex.ps1"):
        try:
            if stat.S_ISREG((prefix / name).lstat().st_mode):
                return True
        except OSError:
            continue
    return False


def _path_candidates(cwd):
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        prefix = Path(entry.strip('"'))
        if not _local(prefix) or not _implicit(prefix, cwd):
            continue
        try:
            prefix = _resolve(prefix)
            if not _implicit(prefix, cwd):
                continue
            yield prefix / "codex.exe", "path"
            if _has_shim(prefix):
                yield from _npm(prefix)
        except (OSError, RuntimeError, ValueError):
            continue  # Broken, inaccessible and stale PATH entries are common.


def _candidates(cwd):
    local = Path(os.getenv("LOCALAPPDATA", ""))
    if _local(local):
        yield local / "Programs/OpenAI/Codex/bin/codex.exe", "standalone"
    home = Path(os.getenv("USERPROFILE", ""))
    if _local(home):
        yield home / ".codex/packages/standalone/current/bin/codex.exe", "standalone"
        try:
            if _native_profile(home):
                for path in _desktop_paths():
                    yield path, "desktop"
        except (OSError, AttributeError, ValueError):
            pass  # Desktop discovery is optional on older Windows versions.
    yield from _path_candidates(cwd)
    roaming = Path(os.getenv("APPDATA", ""))
    if _local(roaming) and roaming / "npm" != cwd:
        yield from _npm(roaming / "npm")


def _select(options, cwd, failure):
    for path, source in options:
        try:
            real = _resolve(path)
            if source != "custom" and not _implicit(real.parent, cwd, source):
                continue
            if not _native(real):
                raise ValueError("not a native Codex executable")
            return str(real), source
        except (FileNotFoundError, NotADirectoryError):
            continue
        except PermissionError:
            failure = "cli_denied"
        except (OSError, RuntimeError, ValueError):
            if failure == "cli_missing":
                failure = "cli_invalid"
    raise Unavailable(failure)


def locate() -> tuple[str, str]:
    """A pinned Windows CLI must be usable. Never silently substitute another installation."""
    if os.name != "nt":
        command = shutil.which("codex")
        if command and Path(command).is_absolute():
            return command, "path"
        raise Unavailable("cli_missing")

    override = os.getenv("SCIAUTO_CODEX_EXE", "").strip()
    cwd = Path.cwd().resolve()
    if override:
        path = Path(override)
        if path.name.lower() != "codex.exe":
            raise Unavailable("cli_invalid")
        return _select([(path, "custom")], cwd, "cli_invalid")
    return _select(_candidates(cwd), cwd, "cli_missing")
