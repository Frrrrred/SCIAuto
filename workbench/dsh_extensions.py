"""Read only literal DSH profile declarations. Never boot Cordis or resolve credentials.

Bounded indentation syntax covers the shipped list of rows and insert patches.
Dynamic values are opaque. This is not an evaluator for arbitrary YAML or bundles.
"""
from collections import deque
from itertools import islice
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from .identity import is_reparse_or_link


_MAX_BYTES = 256 * 1024
_NAME = re.compile(r"[a-zA-Z0-9_-]{1,32}")
_PACKAGE = re.compile(r"(?:@[a-z0-9][a-z0-9._-]{0,63}/)?[a-z0-9][a-z0-9._-]{0,95}(?:/server)?")
_MANAGER = "@deepseek-ai/dsh-mcp-manager"
_CLIENTS = {_MANAGER + "/server", "@deepseek-ai/dsh-mcp-client"}
_SKILLS = "@deepseek-ai/dsh-skill-filesystem"
_IMPLICIT = {"mcp-manager": _MANAGER, "mcp": _MANAGER, "skill-filesystem": _SKILLS}
_PARTIAL = "部分 DSH 配置不符合静态读取条件，已跳过。"
_REVIEW = "部分 DSH MCP 已停用、配置冲突或需要凭据。stdio 服务请另行登记本机可执行文件。"


def _text(path):
    try:
        before = path.lstat()
    except FileNotFoundError:
        return ""
    if (is_reparse_or_link(path) or not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1 or before.st_size > _MAX_BYTES):
        raise ValueError
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise ValueError
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError
    return data.decode("utf-8-sig")


def _line(line):
    text = line.lstrip(" ")
    indent = len(line) - len(text)
    if "\t" in line or indent > 64:
        raise ValueError
    return indent, text.split(" #", 1)[0].rstrip()


def _tokens(raw):
    tokens = deque()
    for line in raw.splitlines():
        indent, text = _line(line)
        if not text or text.startswith("#"):
            continue
        if len(tokens) >= 6144:
            raise ValueError
        if text == "-" or text.startswith("- "):
            tokens.append((indent, "-"))
            indent += len(text) - len(text[1:].lstrip())
            text = text[1:].lstrip()
        if text:
            tokens.append((indent, text))
    return tokens


def _literal(value):
    if value in ("true", "false"):
        return value == "true"
    if value == "{}":
        return {}
    if value.startswith("[") and value.endswith("]"):
        # Only flat sequences are portable. Quoted commas need a full parser.
        body = value[1:-1].strip()
        return [_scalar(v.strip()) for v in body.split(",")] if body else []
    return _scalar(value)


def _scalar(value):
    if value.startswith('"'):
        return json.loads(value)
    if value.startswith("'"):
        if not re.fullmatch("'(?:[^']|'')*'", value):
            raise ValueError
        return value[1:-1].replace("''", "'")
    if value.startswith(("!", "&", "*", "|", ">", "{", "[", "%")):
        return None
    return value


def _child(tokens, indent, sequence, depth):
    if not tokens:
        return None
    level, text = tokens[0]
    if level > indent or (level == indent and not sequence and text == "-"):
        return _block(tokens, depth + 1)
    return None


def _field(tokens, indent, depth, result, line):
    key, sep, value = line.partition(":")
    if not sep or key in result or not re.fullmatch(r"[\w.@/-]{1,128}", key):
        raise ValueError
    value = value.strip()
    if re.fullmatch(r"(?:!!js\s+)?[>|][+-]?", value):
        while tokens and tokens[0][0] > indent:
            tokens.popleft()
        result[key] = None
    else:
        result[key] = _literal(value) if value else _child(tokens, indent, False, depth)


def _block(tokens, depth):
    if depth > 16:
        raise ValueError
    indent, first = tokens[0]
    sequence = first == "-"
    if not sequence and ":" not in first:
        tokens.popleft()
        return _literal(first)
    result = [] if sequence else {}
    while tokens and tokens[0][0] == indent and (tokens[0][1] == "-") == sequence:
        _, line = tokens.popleft()
        if sequence:
            result.append(_child(tokens, indent, True, depth))
        else:
            _field(tokens, indent, depth, result, line)
    return result


def _rows(text):
    tokens = _tokens(text)
    if not tokens:
        return []
    rows = _block(tokens, 0)
    if tokens or not isinstance(rows, list):
        raise ValueError
    out = []
    for row in rows:
        children = row.get("insert", [row]) if isinstance(row, dict) else None
        if not isinstance(children, list) or not all(isinstance(child, dict) for child in children):
            raise ValueError
        out.extend(children)
    return out


def _profiles(root):
    base = root / "profiles"
    if is_reparse_or_link(base) or not base.is_dir():
        return []
    entries = list(islice(base.iterdir(), 33))
    if len(entries) > 32:
        raise ValueError
    return sorted(p for p in entries if re.fullmatch(r"[\w-]{1,64}", p.name)
                  and not is_reparse_or_link(p) and p.is_dir())


def _composed(layers):
    by_id = {}
    for layer in layers:
        for row in layer:
            key = row.get("id")
            if key is None and "name" in row:
                key = len(by_id)
            elif not isinstance(key, str):
                raise ValueError
            before = by_id.setdefault(key, {})
            before.update(row)
    return by_id.values()


def _plugin(name, version):
    if not isinstance(name, str) or not _PACKAGE.fullmatch(name):
        return None
    slug = re.sub("[^a-z0-9]+", "-", name).strip("-")
    if not isinstance(version, str) or not re.fullmatch(r"[~^]?\d+\.\d+\.\d+(?:-[a-z0-9.-]{1,20})?", version):
        version = "local"
    return dict(slug=("dsh-" + slug)[:63].rstrip("-"), name=name, version=version,
                sourceEcosystem="dsh", nativeOnly=True, skillCount=0, description="DSH 原生插件声明")


def _bundles(folder):
    manifest = json.loads(_text(folder/"package.json") or "{}")
    names = manifest.get("dsh", {}).get("profile", {}).get("bundles", [])
    versions = manifest.get("dependencies", {})
    if not isinstance(names, list) or not isinstance(versions, dict):
        raise ValueError
    packages = [key for key in versions if key.split("/")[-1].startswith("dsh-")]
    return {name: versions.get(name) for name in (names + packages)[:128] if isinstance(name, str)}


def _plugins(result, declarations):
    for name, version in declarations.items():
        item = _plugin(name, version)
        if item and len(result) < 128:
            result.setdefault(name, item)


def _http(url):
    if not isinstance(url, str) or not re.fullmatch(r"https?://[\w.-]{1,253}(?::\d{1,5})?/mcp/?", url, re.ASCII):
        return None
    parsed = urlsplit(url)
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1"):
        return None
    try:
        if parsed.port != 0:
            return {"type":"http", "url":url}
    except ValueError:
        pass
    return None


def _portable(config):
    # SCIAuto stdio requires an approved host executable. Do not copy paths,
    # infer a PATH resolution, nor install a package from a DSH launch command.
    if not isinstance(config, dict) or config.get("enabled", True) is not True:
        return None
    fields = config.keys() - {"transport", "enabled", "serverName"}
    if config.get("transport") == "streamable-http" and fields <= {"url"}:
        return _http(config.get("url"))
    return None


def _servers(name, config):
    if name == _MANAGER and isinstance(config.get("servers"), dict):
        return config["servers"].items()
    if name in _CLIENTS:
        return [(config.get("serverName"), config)]
    return ()


def _locations(config):
    paths = config.get("customSkillDirs")
    if not isinstance(paths, list):
        return []
    return [p for p in paths[:32] if isinstance(p, str) and 0 < len(p) <= 512
            and p.isprintable() and not p.startswith("~") and not any(c in p for c in "$%{}")]


class _Inventory:
    def __init__(self):
        self.plugins = {}
        self.locations = {}
        self.servers = {}
        self.notices = set()

    def row(self, row):
        name = row.get("name", _IMPLICIT.get(row.get("id")))
        if not isinstance(name, str):
            return
        _plugins(self.plugins, {name:None})
        config = row.get("config")
        if not isinstance(config, dict):
            return
        active = row.get("disabled", False) is False
        if name == _SKILLS and active:
            self.locations.update(dict.fromkeys(_locations(config)))
        for key, entry in _servers(name, config):
            self.record(key, _portable(entry) if active else None)

    def record(self, key, data):
        if not isinstance(key,str) or not _NAME.fullmatch(key) or (len(self.servers) >= 128 and key not in self.servers):
            self.notices.add(_PARTIAL)
            return
        if self.servers.setdefault(key, data) != data:
            self.servers[key] = None

    def result(self):
        blocked = sorted(name for name, data in self.servers.items() if not data)
        if blocked:
            self.notices.add(_REVIEW)
        return dict(mcpServers={k:v for k,v in self.servers.items() if v}, plugins=list(self.plugins.values()),
                    notices=sorted(self.notices), blockedServers=blocked)


def _local(root):
    if not root.is_absolute() or root.parent == root or ".." in root.parts or root.anchor.startswith(("\\\\", "//")):
        return False
    return not any(is_reparse_or_link(p) for p in (*reversed(root.parents), root)) and root.is_dir()


def _read(root):
    inventory = _Inventory()
    if not _local(root):
        return inventory
    try:
        profiles = _profiles(root)
        home = _rows(_text(root/"cordis.patch.yml"))
    except (ValueError, OSError):
        inventory.notices.add(_PARTIAL)
        return inventory
    for folder in profiles or [root]:
        try:
            _plugins(inventory.plugins, _bundles(folder))
            layers = [_rows(_text(folder/"cordis.yml"))]
            if folder != root:
                layers.append(_rows(_text(folder/"cordis.patch.yml")))
            for row in _composed([*layers, home]):
                inventory.row(row)
        except (ValueError, OSError, AttributeError, RecursionError):
            inventory.notices.add(_PARTIAL)
    return inventory


def discover(root: Path) -> dict:
    return _read(root).result()


def custom_skill_dirs(root: Path) -> tuple[str, ...]:
    """Internal hints only. The skill scanner still authorizes its own paths."""
    return tuple(_read(root).locations)[:32]
