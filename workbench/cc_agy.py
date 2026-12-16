"""Read one administrator-selected CC Switch Antigravity projection. No discovery or network."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import stat

from . import cc_profiles, cc_switch_client as cc, rule_files, scoped_handles as fs

_LIMIT = 1_048_576
_LOCAL = ("127.0.0.1", "localhost")


def _invalid_number(_):
    raise ValueError


def _read(location):
    path = Path(location)
    if (not path.is_absolute() or path.name != "config.json" or os.pathsep in location[len(path.drive):]
            or path.anchor.startswith(("//", "\\\\")) or len(path.parts) > 128
            or not all(rule_files.valid_component(part) for part in path.parts[1:])):
        raise ValueError
    if os.name == "nt":
        import ctypes
        # A drive letter may refer to a network share.
        if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path.anchor)) not in (2, 3, 6):
            raise ValueError
    # Open only the named components relative to their parents. No directory listing,
    # following symlinks/junctions, checking sibling files or blocking on a pipe.
    with ExitStack() as stack:
        parent = stack.enter_context(fs.path_fd(path.anchor))
        for part in path.parts[1:-1]:
            parent = stack.enter_context(fs.child_fd(parent, part, share=3))
            if not rule_files.is_directory(os.fstat(parent)):
                raise ValueError
        fd = stack.enter_context(fs.child_fd(parent, path.name))
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or not 0 < before.st_size <= _LIMIT
                or getattr(before, "st_file_attributes", 0) & fs.REPARSE
                or (os.name == "posix" and before.st_mode & 0o022)):
            raise ValueError
        with open(fd, "rb", closefd=False) as source:
            raw = source.read(_LIMIT + 1)
        after = os.fstat(fd)
        if len(raw) != before.st_size or after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns:
            raise ValueError
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=cc._unique_object, parse_constant=_invalid_number)


def _text(value):
    if not isinstance(value, str) or not 0 < len(value) <= 512 or value.strip() != value or not value.isprintable():
        raise ValueError
    return value


def _catalogue(conn, rows):
    if not isinstance(rows, list) or len(rows) > 4096:
        raise ValueError
    seen, data = set(), []
    for row in rows:
        mid = _text(row["modelId"])
        if mid in seen:
            raise ValueError
        seen.add(mid)
        if (row.get("hidden") or row.get("disabled") or row.get("visibility", "").lower() in ("hide", "hidden")
                or any(row.get(key) is False for key in ("visible", "enabled", "supportedInApi", "supported_in_api"))):
            continue
        # The live connection derives member_revisions solely from keys pointing to current members.
        if mid.removeprefix("models/").startswith("ccs-"):
            if not conn.stack_members or not cc_profiles.member_revision(conn, mid):
                raise ValueError
        model = {"id": mid}
        if row.get("displayName") not in (None, ""):
            model["display_name"] = _text(row["displayName"])
        data.append(model)
    return json.dumps({"data": data}, ensure_ascii=False).encode()


def projection(conn):
    """None leaves automatic discovery untouched. Invalid explicit input must never fall back."""
    location = os.environ.get("SCIAUTO_AGY_CONFIG")
    if not location or conn.profile != "agy":
        return None
    try:
        if (conn.mode != "proxy" or conn.stack_enabled is not True or conn.host not in _LOCAL
                or type(conn.port) is not int or not 1 <= conn.port <= 65535):
            raise ValueError
        config = _read(location)
        gateway = config["gateway"]
        if gateway["enabled"] is not True or gateway["url"] not in (f"http://{host}:{conn.port}/agy" for host in _LOCAL):
            raise ValueError
        wire = gateway["wireProtocol"]
        if wire == "genai":
            return wire, None
        if wire == "openai":
            return wire, _catalogue(conn, config["models"]["list"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
        pass
    # Avoid chaining JSON parse errors or OS diagnostics containing arbitrary local values.
    raise ValueError("Antigravity 聚合目录无效")
