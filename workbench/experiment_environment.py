"""Local evidence at review time. No package imports, driver probes or child processes.

Conda refers only to records beside the selected launcher, CUDA only to process
configuration. Package proofs and executed Python versions belong to run receipts.
"""
from contextlib import ExitStack
import ctypes
from hashlib import sha256
import os
from pathlib import Path
import stat
import sys

from sciauto.json_codec import strict_loads
from . import dag_receipts, rule_files, runtime_paths, scoped_handles as fs
from .tools_pkg.execution_receipt import launcher_path_digest


MAX_EXECUTABLE_BYTES = 256 << 20
MAX_ENTRIES = 4096
MAX_RECORD_BYTES = 2 << 20
MAX_METADATA_BYTES = 32 << 20
CHUNK = 256 << 10
_CUDA = ("CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER", "CUDA_PATH", "CUDA_HOME")


def _paths(launcher):
    path = Path(launcher)
    if not path.is_absolute() or ".." in path.parts or path.anchor.startswith(("//", "\\\\")):
        raise ValueError
    if not path.name or len(path.parts) > 128:
        raise ValueError
    if os.name != "nt":
        # The symlink location identifies the venv, its target supplies the executable bytes.
        return path, path.resolve(strict=True)
    _check_windows(path)
    return path, path


def _check_windows(path):
    if not all(rule_files.valid_component(part) for part in path.parts[1:]):
        raise ValueError
    if fs.kernel.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) not in (2, 3, 6):
        raise ValueError


def _directory(stack, path):
    # Pin Windows components in order, without ever traversing a junction or network link.
    if os.name != "nt":
        return stack.enter_context(fs.path_fd(path.resolve(strict=True)))
    fd = stack.enter_context(fs.path_fd(path.anchor))
    for part in path.parts[1:]:
        fd = stack.enter_context(fs.child_fd(fd, part, share=3))
        if not rule_files.is_directory(os.fstat(fd)):
            raise ValueError
    return fd


def _regular(fd):
    before = os.fstat(fd)
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & fs.REPARSE:
        raise ValueError
    return before


def _blocks(fd, before, limit):
    left = before.st_size
    if not 0 < left <= limit:
        raise ValueError
    while left:
        block = os.read(fd, min(CHUNK, left))
        if not block:
            raise ValueError
        left -= len(block)
        yield block
    if os.read(fd, 1) or rule_files.signature(before) != rule_files.signature(os.fstat(fd)):
        raise ValueError


def _record(directory, name, remaining):
    with fs.child_fd(directory, name) as fd:
        before = _regular(fd)
        if before.st_nlink != 1:
            raise ValueError
        raw = b"".join(_blocks(fd, before, min(MAX_RECORD_BYTES, remaining)))
    info = strict_loads(raw)
    if not isinstance(info, dict):
        raise ValueError
    for key in ("name", "version", "build"):
        if not isinstance(info.get(key), str) or not info[key].strip():
            raise ValueError
    return info["name"].casefold(), sha256(raw).hexdigest(), before


def _names(directory):
    count = 0
    for name, flags in fs.entries(directory):
        if name in (".", ".."):
            continue
        count += 1
        if count > MAX_ENTRIES:
            raise ValueError
        if name.casefold().endswith(".json"):
            if flags & (fs.REPARSE | fs.DIRECTORY) or not rule_files.valid_component(name):
                raise ValueError
            yield name


def _inventory(directory):
    start = os.fstat(directory)
    if not rule_files.is_directory(start):
        raise ValueError
    remaining = MAX_METADATA_BYTES
    signatures, packages = {}, {}
    for name in _names(directory):
        package, digest, before = _record(directory, name, remaining)
        if package in packages:
            raise ValueError
        packages[package] = digest
        signatures[name] = rule_files.signature(before)
        remaining -= before.st_size
    if not packages or set(signatures) != set(_names(directory)):
        raise ValueError
    for name, signature in signatures.items():
        with fs.child_fd(directory, name) as fd:
            if signature != rule_files.signature(os.fstat(fd)):
                raise ValueError
    if rule_files.signature(start) != rule_files.signature(os.fstat(directory)):
        raise ValueError
    return "present", len(packages), dag_receipts.digest(packages)


def _conda(path):
    prefix = path.parent
    if prefix.name.casefold() in ("bin", "scripts"):
        prefix = prefix.parent
    try:
        with ExitStack() as stack:
            root = _directory(stack, prefix)
            try:
                folder = fs.child_fd(root, "conda-meta", share=3)
            except FileNotFoundError:
                return "absent", 0, None
            with folder as directory:
                return _inventory(directory)
    except (OSError, ValueError, OverflowError):
        return "unverified", None, None


def _cuda():
    config = {key: os.environ.get(key) for key in _CUDA}
    if any(len(value) > 32768 for value in config.values() if value is not None):
        raise ValueError
    visibility = "unset" if all(v is None for v in config.values()) else "configured"
    if config["CUDA_VISIBLE_DEVICES"] in ("", "-1") or config["NVIDIA_VISIBLE_DEVICES"] in ("", "none", "void"):
        visibility = "disabled"
    return visibility, dag_receipts.digest(config)


def _snapshot(path, fd):
    before = _regular(fd)
    stamp = runtime_paths.python_launcher_stamp(path)
    cuda, config = _cuda()
    binary = sha256()
    for piece in _blocks(fd, before, MAX_EXECUTABLE_BYTES):
        binary.update(piece)
    status, count, metadata = _conda(path)
    if not os.path.samestat(before, path.stat()) or rule_files.signature(before) != rule_files.signature(os.fstat(fd)):
        raise ValueError
    if (cuda, config) != _cuda() or stamp != runtime_paths.python_launcher_stamp(path):
        raise ValueError
    version = None
    if os.path.normcase(path) == os.path.normcase(sys.executable):
        version = ".".join(map(str, sys.version_info[:3]))
    return dict(schemaVersion=1, launcherStamp=stamp, launcherPathSha256=launcher_path_digest(path),
                executableSha256=binary.hexdigest(), pythonVersion=version,
                platform=sys.platform if sys.platform in ("win32", "linux", "darwin") else "other",
                condaStatus=status, condaCount=count, condaSha256=metadata,
                cudaVisibility=cuda, cudaConfigSha256=config)


def capture(launcher):
    """Return bounded, redacted evidence for the explicitly selected local Python."""
    try:
        path, physical = _paths(launcher)
        with ExitStack() as stack:
            parent = _directory(stack, physical.parent)
            with fs.child_fd(parent, physical.name) as fd:
                snapshot = _snapshot(path, fd)
        return dict(snapshot, environmentSha256=dag_receipts.digest(snapshot))
    except (OSError, TypeError, ValueError, OverflowError, RuntimeError):
        raise ValueError("无法稳定核对本地 Python 执行环境。") from None
