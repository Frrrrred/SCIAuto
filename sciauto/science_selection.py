"""Generated read-only subset of release/desktop/science_bundle.py. Do not edit.

Regenerate with python -B -m release.tests.test_science_selection --generate.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import zipfile
LOCK = "science-lock.json"
READY = "sciauto-science-ready.json"
INTERPRETER = "Scripts/python.exe" if os.name == "nt" else "bin/python"
_ACTIVE = "science-selection.json"
_ERRORS = (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, subprocess.SubprocessError,
           RecursionError, OverflowError)


def _require(valid, message):
    if not valid:
        raise ValueError(message)


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _local(path, *, new=False):
    path = Path(path).absolute()
    _require(len(path.drive) <= 2 and ".." not in path.parts, "请提供本地绝对路径。")
    for item in reversed(path.parents):
        _plain(item, directory=True)
    if new:
        if os.path.lexists(path):
            raise FileExistsError("请使用不存在的新目录。")
    else:
        _plain(path, directory=True)
    return path


def _plain(path, directory=False):
    info = path.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    _require(valid and not reparse, "请使用本地普通目录和文件，不能使用链接。")
    return info.st_size


def _read(path):
    _require(_plain(path) <= 1 << 20, "组件清单过大。")
    return path.read_bytes()


def _pointer(state, name):
    path = state / name
    try:
        raw = _read(path)
    except FileNotFoundError:
        return None
    record = json.loads(raw)
    if record is None and name == _ACTIVE:
        return None
    _require(re.fullmatch("env-[a-f0-9]{16}", record["id"]), "环境标识异常，请重新导入。")
    _require(re.fullmatch("[0-9a-f]{64}", record["sha256"]), "组件记录异常，请重新导入。")
    return record


def _stamp(target):
    launcher = target / INTERPRETER
    _plain(launcher.parent, directory=True)
    _require(_plain(launcher) < 32 << 20, "解释器文件异常，请重新导入。")
    return dict(launcher=_sha(launcher.read_bytes()), config=_sha(_read(target / "pyvenv.cfg")),
                receipt=_sha(_read(target / READY)))


def _bound(state, entry):
    target = _local(state / "science" / entry["id"])
    data = _read(target / LOCK)
    _require(_sha(data) == entry["sha256"] and _stamp(target) == entry["stamp"],
             "组件清单、解释器或回执已变化，请重新导入。")
    # The workbench may itself use a different Python minor version. Import
    # already checked the wheel tags against the interpreter that made this venv.
    return target, json.loads(data)


def _health_name(entry):
    return entry["id"] + ".check.json"


def _require_healthy(state, entry):
    try:
        raw = _read(state / "science" / _health_name(entry))
    except FileNotFoundError:
        return  # The original import receipt is still authoritative.
    _require(json.loads(raw) is True, "上次复核失败，请再次复核或切回原有解释器。")


def desktop_python(state):
    """Read the active pointer only. An invalid selection must never silently change runtimes."""
    try:
        try:
            current = _pointer(_local(state), _ACTIVE)
        except FileNotFoundError:
            return None
        if current is None:
            return None
        target, _ = _bound(state, current)
        _require_healthy(state, current)
        return str(target / INTERPRETER)
    except _ERRORS:
        return ""
