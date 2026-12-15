"""Local renderer project for the pinned ClawsGO Windows desktop distribution."""

import argparse
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import stat
import struct
import tempfile
from urllib.parse import unquote, urlsplit


ASAR_SHA256 = "8a47be03e636444e805102b26f5bb034c1f8c2c6cb289057151504ede1092f9c"
BASELINE_TREE = "9748d7f38d589b79ef84e490012f76602c1110ae6a759e8227b82cd7821a3a3f"
DEFAULT_HOME = Path(
    os.environ.get("SCIAUTO_RENDERER_DIR")
    or Path(__file__).resolve().parent.parent.parent.parent / "work/sciauto-renderer-1.1.5"
)
_REPARSE_ATTR = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _has_linked_ancestor(path: Path) -> bool:
    cur = path.absolute()
    while True:
        try:
            st = os.lstat(cur)
        except OSError:
            return True
        if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR):
            return True
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    return False


def _file_sha(path, buffer):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while size := stream.readinto(buffer):
            digest.update(buffer[:size])
    return digest.hexdigest()


def inventory(root):
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"missing source directory: {root}")
    root_linked = _has_linked_ancestor(root)
    entries = {}
    # Reuse the read buffer, never the digest. An upgrade may preserve size and mtime.
    buffer = memoryview(bytearray(64 * 1024))
    stack = [(str(root), "")]
    while stack:
        cur_dir, rel_prefix = stack.pop()
        with os.scandir(cur_dir) as it:
            for entry in it:
                st = entry.stat(follow_symlinks=False)
                if root_linked or entry.is_symlink() or (getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR):
                    raise ValueError(f"linked project member: {Path(entry.path)}")
                rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
                if stat.S_ISDIR(st.st_mode):
                    stack.append((entry.path, rel))
                elif stat.S_ISREG(st.st_mode):
                    entries[rel] = _file_sha(entry.path, buffer)
    return entries


def tree_id(entries):
    return sha(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode())


class EntryLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        ref = attr.get("src") if tag == "script" else attr.get("href") if tag == "link" else None
        if ref:
            self.links.append(ref)


def check_entry(source, entries):
    page = EntryLinks()
    page.feed((source / "index.html").read_text(encoding="utf-8"))
    for ref in page.links:
        parsed = urlsplit(ref)
        if not parsed.scheme and not parsed.netloc and unquote(parsed.path).lstrip("/") not in entries:
            raise ValueError(f"missing local page dependency: {ref}")
    return len(page.links)


def walk_members(children, folder):
    for name, node in children.items():
        if name in (".", "..") or Path(name).name != name or ":" in name:
            raise ValueError("unexpected package member name")
        member = folder / name
        if "files" in node:
            yield from walk_members(node["files"], member)
        else:
            yield member, node


def unpack(stream, source):
    stream.seek(0)
    _, header_size, _, text_size = struct.unpack("<4I", stream.read(16))
    header = json.loads(stream.read(text_size))
    entries = {}
    for relative, node in walk_members(header["files"]["dist-app"]["files"], Path()):
        stream.seek(8 + header_size + int(node["offset"]))
        data = stream.read(node["size"])
        digest = sha(data)
        if len(data) != node["size"] or digest != node["integrity"]["hash"]:
            raise ValueError(f"member digest differs: {relative}")
        dest = source / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as out:
            out.write(data)
        entries[relative.as_posix()] = digest
    return entries


def restore(archive, home):
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ASAR_SHA256:
            raise ValueError("expected the verified Windows 1.1.5 app.asar")
        if home.exists():
            raise FileExistsError(f"workspace already exists: {home}")
        home.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home.parent) as tmp:
            stage = Path(tmp) / "project"
            source = stage / "src"
            entries = unpack(stream, source)
            refs = check_entry(source, entries)
            receipt = {"asar": ASAR_SHA256, "root": "dist-app", "entry_links": refs, "tree": tree_id(entries), "files": entries}
            (stage / "baseline.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            stage.rename(home)
    return home / "src"


def edited_modules(home):
    views = home / "views"
    if not views.exists():
        return {}
    original = json.loads((views / "baseline.json").read_bytes())["files"]
    edited = inventory(views / "src")
    missing = original.keys() - edited.keys()
    if missing:
        raise ValueError(f"missing editable module: {min(missing)}")
    return {name: digest for name, digest in edited.items() if original.get(name) != digest}


def _cache_io_path(folder):
    """Keep both full digests when installed under a long Windows user profile."""
    if os.name != "nt":
        return folder
    path = str(folder)
    if path.startswith(("\\\\?\\", "\\\\.\\")):
        return folder
    if path.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + path[2:])
    return Path("\\\\?\\" + path)


def export_cache_path(folder):
    """Keep Win32 extended paths internal. Compose and desktop launchers expect host paths."""
    path = str(folder)
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\") and path[5:7] == ":\\":
        return path[4:]
    return path


def cache_path(home, kind):
    source = Path(__file__).resolve().parents[1]
    local = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".cache"))
    root = Path(os.environ.get("SCIAUTO_BUILD_CACHE") or (local / "SCIAuto" / "renderer-cache"))
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("渲染缓存需要独立的绝对目录")
    home = Path(home).resolve()
    identity = sha((os.path.normcase(str(source)) + chr(0) + os.path.normcase(str(home))).encode())
    folder = root / identity / kind
    if folder.resolve().is_relative_to(home) or folder.resolve().is_relative_to(source):
        raise ValueError("缓存不能位于渲染输入或源码目录中")
    for parent in (folder, *folder.parents):
        if parent.exists() and (parent.is_symlink() or getattr(parent.lstat(), "st_file_attributes", 0) & _REPARSE_ATTR):
            raise ValueError("缓存路径不可通过重解析点")
    folder = _cache_io_path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def checked_target(folder, name):
    target = folder / name
    if os.path.lexists(target) and (_has_linked_ancestor(target) or not target.is_dir()):
        raise ValueError("渲染缓存目标不可信")
    return target


def build(home):
    source = home / "src"
    entries = inventory(source)
    overrides = edited_modules(home)
    entries.update(overrides)
    editable = home / "views" / "src"
    check_entry(editable if "index.html" in overrides else source, entries)
    dest = checked_target(cache_path(home, "builds"), tree_id(entries))
    if not dest.exists():
        dest.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage = Path(tmp) / "dist-app"
            shutil.copytree(source, stage)
            for name in overrides:
                (stage / name).parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(editable / name, stage / name)
            if inventory(stage) != entries:
                raise ValueError("source changed during build")
            try:
                stage.rename(dest)
            except FileExistsError:
                pass
    if inventory(dest) != entries:
        raise ValueError("cached build changed")
    return dest


def verify(home):
    baseline = json.loads((home / "baseline.json").read_bytes())
    entries = inventory(home / "src")
    if baseline["asar"] != ASAR_SHA256 or entries != baseline["files"] or tree_id(entries) != BASELINE_TREE:
        raise ValueError("source differs from recorded local baseline")
    return f"{len(entries)} files; {check_entry(home / 'src', entries)} entry references; {tree_id(entries)}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["restore", "build", "verify"])
    parser.add_argument("--workspace", type=Path, default=DEFAULT_HOME)
    install = Path(os.environ.get("LOCALAPPDATA", ".")) / "Programs/@clawsgodesktop/resources/app.asar"
    parser.add_argument("--asar", type=Path, default=install)
    args = parser.parse_args()
    home = args.workspace.resolve()
    if args.action == "restore":
        print(restore(args.asar, home))
    elif args.action == "build":
        print(export_cache_path(build(home)))
    else:
        print(verify(home))


if __name__ == "__main__":
    main()
