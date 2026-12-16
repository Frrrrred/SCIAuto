"""Read direct DeepSeek Harness skill entries without running DSH or following links."""
from __future__ import annotations

from io import BytesIO
from itertools import islice
import os
from pathlib import Path
import re
import stat
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from sciauto import privacy
from sciauto.contracts import DomainError
from . import skill_sources
from .ecosystem_hub import is_reparse_point

_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_PRIVATE = re.compile(
    r"(?i)-----BEGIN [\w ]*PRIVATE KEY-----|\bsk-[A-Za-z0-9_-]{16,}|"
    r"(?:api[_-]?key|token|password|passwd|secret|authorization)['\"]?\s*[:=]\s*['\"]?[\w+/.-]+"
)
_EXTRAS = {"references": {".md", ".txt"}, "scripts": {".py", ".r", ".js", ".sh"},
           "assets": {".md", ".txt", ".tex", ".typ"}}
_MAX_ROOT = 512
_MAX_SKILLS = 256
_MAX_FILE = 64 * 1024


def _local(path: Path) -> bool:
    return (path.is_absolute() and path.parent != path and ".." not in path.parts
            and not path.anchor.startswith(("\\\\", "//")))


def _directory(path: Path) -> bool:
    if not _local(path):
        return False
    # Verify from the filesystem root down before reading the target directory.
    return not any(is_reparse_point(p) for p in (*reversed(path.parents), path)) and path.is_dir()


def _host_path(home, key, default=None):
    value = os.environ.get(key) if home == Path.home() else None
    path = Path(value) if value else default
    return path if path and _local(path) else None


def home_root(home: Path) -> Path | None:
    return _host_path(home, "DSH_HOME", home / ".dsh")


def _configured_dirs(root):
    from .dsh_extensions import custom_skill_dirs
    return custom_skill_dirs(root)


def _roots(home, project, project_only):
    if project is not None:
        yield "project-dsh", project / ".dsh" / "skills"
        yield "project-agents", project / ".agents" / "skills"
    if project_only:
        return
    root = home_root(home)
    if root and _directory(root):
        for entry in islice(_configured_dirs(root), 8):
            path = Path(entry)
            if _local(path) and root in path.parents:
                yield "custom", path
        yield "user-dsh", root / "skills"
    yield "user-agents", home / ".agents" / "skills"
    bundled = _host_path(home, "DSH_BUNDLED_SKILL_DIR")
    if bundled:
        yield "bundled", bundled


def _regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size <= _MAX_FILE


def _read(path):
    if not _directory(path.parent) or is_reparse_point(path):
        return None
    before = path.lstat()
    if not _regular(before):
        return None
    with path.open("rb") as file:
        current = os.fstat(file.fileno())
        if not os.path.samestat(before, current) or not _regular(current):
            return None
        data = file.read(_MAX_FILE + 1)
    if len(data) > _MAX_FILE or b"\0" in data:
        return None
    privacy.check_bytes(data)
    text = data.decode("utf-8-sig")
    return None if _PRIVATE.search(text) else text


def _description(lines):
    for index, line in enumerate(lines):
        if re.fullmatch(r"description:\s*[>|][-+]?\s*", line):
            end = index + 1
            while end < len(lines) and (not lines[end] or lines[end].startswith(" ")):
                end += 1
            description = " ".join(s.strip() for s in lines[index+1:end] if s.strip())
            lines[index:end] = ["description: " + description]
            return True
    return False


def _fields(lines):
    meta = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, colon, value = line.partition(":")
        if not colon or not re.fullmatch(r"[\w-]+", key) or key in meta:
            return {}
        meta[key] = value.strip().strip("'\"")
    return meta


def _header(text):
    """Accept literal fields only. Do not reinterpret YAML tags, aliases or policy."""
    if not text or not text.startswith(("---\n", "---\r\n")):
        return None
    lines = text.splitlines()
    if "---" not in lines[1:]:
        return None
    end = lines.index("---", 1)
    body = "\n".join(lines[end+1:]).strip()
    fields = lines[1:end]
    if _description(fields):
        text = "\n".join(["---", *fields, *lines[end:]])
    return _fields(fields), body, text


def _invocable(meta):
    return (meta.get("user-invocable", "true").lower() == "true"
            and meta.get("disable-model-invocation", "false").lower() == "false"
            and meta.get("scope", "").lower() in ("", "project", "user"))


def _valid_name(slug):
    return (len(slug) <= 62 and _NAME.fullmatch(slug) and slug not in ("goal", "compact")
            and not re.fullmatch(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", slug))


def _entry(path, scope):
    text = _read(path)
    parsed = _header(text)
    if not parsed:
        return None
    meta, body, portable = parsed
    slug = meta.get("name", "")
    description = meta.get("description", "")
    if not (_valid_name(slug) and _invocable(meta) and body and description):
        return None
    if re.search(r"(?:[A-Za-z]:[\\/]|(?:^|\s)/|^~[\\/])", description):
        description = ""
    version = meta.get("version", "")
    return dict(slug=slug, name=slug, description=description[:256],
                version=version if re.fullmatch(r"[\w.+-]{1,32}", version) else "local",
                sourceEcosystem="dsh", dshScope=scope, localDir=str(path.parent), _manifest=path,
                _rawText=text, _body=body, _portable=portable,
                cost=skill_sources.project_skill_token_cost(name=slug, description=description, body_text=text))


def _children(directory, limit):
    try:
        if _directory(directory):
            with os.scandir(directory) as entries:
                return sorted((directory / e.name for e in islice(entries, limit)), key=lambda p: p.name)
    except (OSError, ValueError):
        pass
    return ()


def _manifests(directory, scope):
    for child in _children(directory, _MAX_ROOT):
        if child.name.startswith("."):
            continue
        if child.suffix == ".md":
            yield child
        elif not scope.endswith("-agents") and _directory(child):
            # An installed .agents bundle already belongs to the general skill catalog.
            yield child / "SKILL.md"


def scan(home: Path, project: Path | None = None, *, project_only=False) -> list[dict]:
    """Highest precedence first. The ecosystem hub resolves cross-source conflicts."""
    rows = []
    seen = set()
    for scope, root in _roots(home, project, project_only):
        if root in seen:
            continue
        seen.add(root)
        for path in _manifests(root, scope):
            try:
                row = _entry(path, scope)
            except (OSError, ValueError):
                continue
            if row:
                row["_bundle"] = path.parent != root
                rows.append(row)
                if len(rows) == _MAX_SKILLS:
                    return rows
    return rows


def _resource_name(name):
    return (re.fullmatch(r"[\w-][\w .-]{0,95}", name)
            and not re.search(r"(?i)secret|password|token|private|credential|api[_-]?key", name))


def _resource_paths(directory):
    budget = 128
    for kind, suffixes in _EXTRAS.items():
        folders = [directory / kind]
        while folders and budget:
            for child in _children(folders.pop(), budget):
                budget -= 1
                if not _resource_name(child.name):
                    continue
                if _directory(child):
                    folders.append(child)
                elif child.suffix.lower() in suffixes and child.name.lower() != "skill.md":
                    yield child


def _resources(directory):
    budget = 512 * 1024
    count = 0
    for path in _resource_paths(directory):
        text = _read(path)
        if text:
            budget -= len(text.encode("utf8"))
            count += 1
            if budget < 0 or count > 48:
                raise DomainError("skill_too_large", "DSH 技能附件超过 48 个文件或 512 KiB。")
            yield path.relative_to(directory).as_posix(), text


def pack(row: dict) -> bytes:
    """Only a trusted server-side discovery row is accepted. No sibling files for flat entries."""
    try:
        manifest = row["_manifest"]
        current = _entry(manifest, row["dshScope"])
        if not current or current["slug"] != row["slug"] or current["_rawText"] != row["_rawText"]:
            raise ValueError()
        files = {"SKILL.md": current["_portable"]}
        if row["_bundle"]:
            files.update(_resources(manifest.parent))
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            for name, text in sorted(files.items()):
                archive.writestr(ZipInfo(f"{current['slug']}/{name}"), text.encode("utf8"), ZIP_DEFLATED)
        return buffer.getvalue()
    except DomainError:
        raise
    except (OSError, ValueError, KeyError) as error:
        raise DomainError("invalid_skill", "DSH 技能不可用或内容已更改，请重新扫描后确认。", http_status=409) from error
