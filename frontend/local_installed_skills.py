"""Read-only discovery of skills already installed on the user's local machine."""
import base64
import hashlib
import hmac
import os
from pathlib import Path
import re
import tempfile
import tomllib

import local_home_skills as project_skills
import local_host_files
import local_lab_skills as lab
import local_members
from workbench.project import SkillUnavailable

_CACHE = {}
_EXCLUDED_SLUGS = frozenset({"compact", "goal", "swarm-monitor", "swarm-pane"})

_DOMAIN_KEYWORDS = (
    ("literature", ("literature", "arxiv", "europepmc", "pubmed", "biorxiv", "openalex", "zotero", "citation", "ref-verifier", "neighbour")),
    ("writing", ("writing", "polishing", "humanizer", "manuscript", "reviewer", "typst", "latex", "paper-card", "reader", "documents", "presentations", "paper2ppt")),
    ("data", ("statistics", "data", "spreadsheets", "excel", "clinical", "openfda", "questionnaire")),
    ("computing", ("computing", "modeling", "benchmark", "tdd", "debugging", "code-review", "architecture", "4dstem", "reproduction")),
    ("design", ("diagram", "figure", "visualize", "frontend-design", "image2ppt", "generative-ui")),
    ("verification", ("validation", "verification", "challenger", "mve", "diagnosis", "check", "security")),
)


def _slugify(raw_name):
    cleaned = re.sub(r"[^a-z0-9]+", "-", raw_name.strip().lower()).strip("-")
    cleaned = cleaned[:62].rstrip("-")
    return cleaned if project_skills.SLUG.fullmatch(cleaned or "") else ""


def _infer_domain(slug, description):
    haystack = f"{slug} {description}".lower()
    for domain, words in _DOMAIN_KEYWORDS:
        if any(word in haystack for word in words):
            return domain
    return "computing"


BUILTIN_SKILLS_ROOT = Path(__file__).resolve().parents[1] / "sciauto" / "builtin_skills"


def default_roots():
    home = Path.home()
    roots = []
    if BUILTIN_SKILLS_ROOT.is_dir():
        roots.append(BUILTIN_SKILLS_ROOT)
    agents_dir = home / ".agents" / "skills"
    if agents_dir.is_dir():
        roots.append(agents_dir)
    codex = home / ".codex" / "skills"
    if codex.is_dir():
        roots.append(codex)
    cache = home / ".codex" / "plugins" / "cache"
    for pattern in ("*/*/*/skills", "*/*/*/codex-skills"):
        roots.extend(sorted(cache.glob(pattern)))
    plugins_dir = home / ".gemini" / "config" / "plugins"
    if plugins_dir.is_dir():
        for child in sorted(plugins_dir.glob("*/skills")):
            if child.is_dir():
                roots.append(child)
    builtin_dir = home / ".gemini" / "antigravity" / "builtin" / "skills"
    if builtin_dir.is_dir():
        roots.append(builtin_dir)
    claude_skills = home / ".claude" / "skills"
    if claude_skills.is_dir():
        roots.append(claude_skills)
    claude_plugins = home / ".claude" / "plugins"
    if claude_plugins.is_dir():
        for pattern in ("*/skills", "marketplaces/*/*/skills", "marketplaces/*/*/*/skills"):
            for child in sorted(claude_plugins.glob(pattern)):
                if child.is_dir():
                    roots.append(child)
    return roots


def active_roots(library):
    if os.environ.get("SCIAUTO_DISABLE_EXTERNAL_SKILLS") == "1":
        return []
    explicit = getattr(library, "external_skill_roots", None)
    if explicit is not None:
        return [Path(p) for p in explicit if Path(p).is_dir()]
    if os.environ.get("SCIAUTO_ENABLE_EXTERNAL_SKILLS") == "1":
        return default_roots()
    lib_root = getattr(library, "root", None)
    if lib_root is None:
        return []
    try:
        temp_root = Path(tempfile.gettempdir()).resolve()
        resolved_lib = Path(lib_root).resolve()
        if resolved_lib == temp_root or temp_root in resolved_lib.parents:
            return []
    except Exception:
        return []
    return default_roots()


def _is_reparse(path_obj):
    if path_obj.is_symlink() or getattr(path_obj, "is_junction", lambda: False)():
        return True
    try:
        st = os.stat(path_obj, follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def _is_entry_reparse(entry):
    if entry.is_symlink():
        return True
    try:
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return True


def _read_skill_entry(skill_dir, *, pre_stat=None, force_hash=False):
    if pre_stat is None and _is_reparse(skill_dir):
        return None
    manifest = skill_dir / "SKILL.md"
    if pre_stat is not None:
        st = pre_stat
    else:
        if not manifest.is_file() or _is_reparse(manifest):
            return None
        st = manifest.stat()
    if st.st_size == 0 or st.st_size > 256 * 1024:
        return None
    stat_key = (os.path.normcase(str(manifest)), st.st_mtime_ns, st.st_size)
    if not force_hash:
        stat_hit = _CACHE.get(stat_key)
        if stat_hit is not None:
            return stat_hit[1]
    key = str(manifest.resolve())
    raw = manifest.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    cached = _CACHE.get(key)
    if cached and cached[0] == digest:
        _CACHE[stat_key] = cached
        return cached[1]
    body = raw.decode("utf-8-sig", errors="strict")
    fields = project_skills.metadata(body)
    if fields.get("scope") == "team":
        _CACHE[stat_key] = ("", None)
        return None
    slug = _slugify(fields.get("name", "")) if project_skills.SLUG.fullmatch(fields.get("name", "")) else _slugify(skill_dir.name)
    if not slug or slug in _EXCLUDED_SLUGS:
        _CACHE[stat_key] = ("", None)
        return None
    description = fields.get("description", "")[:256]
    domain = fields.get("domain", "") or _infer_domain(slug, description)
    stages = lab.fields_list(fields.get("stages", ""))
    parsed = {
        "slug": slug,
        "label": fields.get("name") or skill_dir.name,
        "description": description,
        "domain": domain,
        "stages": stages,
        "author": fields.get("author") or "本机技能库",
        "icon": fields.get("icon", ""),
        "version": fields.get("version") or "local",
        "license": fields.get("license", ""),
        "example": fields.get("example", ""),
        "digest": digest,
        "body": body,
        "invocable": (fields.get("user-invocable","true").lower() != "false"
                      and "do not invoke it as a standalone user workflow" not in description.casefold()),
        "dir": str(skill_dir.resolve()),
    }
    _CACHE[key] = (digest, parsed)
    _CACHE[stat_key] = (digest, parsed)
    return parsed


_TOML_CACHE: dict[tuple, dict] = {}
_DISCOVER_MEMO: dict[tuple, tuple] = {}


def _load_codex_plugins():
    cfg = Path.home() / ".codex" / "config.toml"
    try:
        st = cfg.stat()
        ckey = (st.st_mtime_ns, st.st_size)
        if ckey in _TOML_CACHE:
            return _TOML_CACHE[ckey], ckey
        with cfg.open("rb") as file:
            plugins = tomllib.load(file).get("plugins", {})
        _TOML_CACHE.clear()
        _TOML_CACHE[ckey] = plugins
        return plugins, ckey
    except (OSError, ValueError):
        return {}, None


def _roots_stamp(scan_roots):
    out = []
    for r in scan_roots:
        try:
            st = r.stat()
            out.append((os.path.normcase(str(r)), st.st_mtime_ns))
        except OSError:
            out.append((os.path.normcase(str(r)), None))
    return tuple(out)


def discover(roots=None):
    import time

    now = time.monotonic()
    default_mode = roots is None
    if default_mode:
        cached_default = _DISCOVER_MEMO.get(("__default__",))
        if cached_default is not None and (now - cached_default[0]) < 8.0:
            saved_roots, saved_cfg_stamp, saved_root_stamps, saved_records = cached_default[1:]
            _, cur_cfg_stamp = _load_codex_plugins()
            if cur_cfg_stamp == saved_cfg_stamp and _roots_stamp(saved_roots) == saved_root_stamps:
                return [dict(r) for r in saved_records]
    scan_roots = default_roots() if default_mode else [Path(r) for r in roots]
    records = []
    visited = set()
    cache = Path.home()/".codex"/"plugins"/"cache"
    plugins, cfg_stamp = _load_codex_plugins()
    plugin_roots = [r.relative_to(cache).parts for r in scan_roots if r.is_relative_to(cache)]
    versions = {}
    for provider, plugin, version, *_ in plugin_roots:
        versions.setdefault((provider, plugin), set()).add(version)
    reparse_checked_parents: dict[str, bool] = {}

    def _chain_has_reparse(root_path: Path) -> bool:
        for p in (root_path, *root_path.parents):
            ps = str(p)
            res = reparse_checked_parents.get(ps)
            if res is None:
                res = _is_reparse(p)
                reparse_checked_parents[ps] = res
            if res:
                return True
        return False

    for root in scan_roots:
        if not root.is_dir() or _chain_has_reparse(root):
            continue
        source_kind = "installed"
        if root.is_relative_to(cache):
            provider, plugin, version, *_ = root.relative_to(cache).parts
            enabled = plugins.get(f"{plugin}@{provider}", {}).get("enabled") is True
            source_kind = "plugin-enabled" if enabled and len(versions[provider,plugin]) == 1 else "plugin-cache"
        stack = [root]
        while stack:
            here = stack.pop()
            norm_here = os.path.normcase(str(here))
            if norm_here in visited:
                continue
            visited.add(norm_here)
            try:
                child_dirs = []
                skill_stat = None
                with os.scandir(here) as it:
                    for dent in it:
                        name = dent.name
                        if dent.is_dir(follow_symlinks=False):
                            if (not name.startswith(".") or name == ".system") and name not in {"node_modules", "__pycache__", "venv"} and not _is_entry_reparse(dent):
                                child_dirs.append(dent.path)
                        elif name == "SKILL.md" and dent.is_file(follow_symlinks=False) and not _is_entry_reparse(dent):
                            skill_stat = dent.stat(follow_symlinks=False)
            except OSError:
                continue
            for sub_path in sorted(child_dirs, reverse=True):
                stack.append(Path(sub_path))
            if skill_stat is not None:
                try:
                    entry = _read_skill_entry(here, pre_stat=skill_stat)
                except (OSError, UnicodeError, ValueError):
                    continue
                if entry:
                    records.append({**entry, "name":entry["slug"], "sourceKind":source_kind,
                                    "invocable":entry["invocable"] and source_kind != "plugin-cache"})
    used = set()
    for row in sorted(records, key=lambda r:not r["invocable"]):
        slug = row["name"]
        if slug in used:
            suffix = hashlib.sha256(os.path.normcase(row["dir"]).encode()).hexdigest()[:12]
            slug = slug[:49].rstrip("-") + "-" + suffix
        row["slug"] = slug
        used.add(slug)
    if default_mode:
        _DISCOVER_MEMO[("__default__",)] = (now, scan_roots, cfg_stamp, _roots_stamp(scan_roots), [dict(r) for r in records])
    return records


def _stamp_for(secret, lease, slug, digest):
    scope_str = f"{lease.project}/{lease.sid}/{lease.generation}" if lease is not None else "host-draft"
    return hmac.digest(secret, f"local-installed/{scope_str}/{slug}/{digest}".encode("utf-8"), "sha256").hex()


def _infer_source_ecosystem(dir_str: str) -> str:
    low = str(dir_str or "").replace("\\", "/").lower()
    if "/.claude/" in low:
        return "claude"
    if "/.codex/" in low:
        return "codex"
    if "/.gemini/" in low:
        return "antigravity"
    if "/.agents/" in low:
        return "agents"
    return "sciauto"


def _public_card(secret, lease, entry):
    stamp = _stamp_for(secret, lease, entry["slug"], entry["dir"]+"\n"+entry["digest"])
    from workbench.skill_sources import skill_projection
    return {
        "name": entry["name"], "sourceKind":entry["sourceKind"], "invocable":entry["invocable"],
        "sourceEcosystem": _infer_source_ecosystem(entry["dir"]),
        "cost":skill_projection(entry["slug"],entry["description"],entry["body"]),
        "slug": entry["slug"],
        "label": entry["label"],
        "description": entry["description"],
        "stamp": stamp,
        "scope": "host",
        "origin": "local-installed",
        "readOnly": True,
        "installed": True,
        "revision": 0,
        "packageDigest": entry["digest"],
        "version": entry["version"],
        "source": entry["digest"],
        "domain": entry["domain"],
        "stages": entry["stages"],
        "author": entry["author"],
        "icon": entry["icon"],
        "localDir": entry["dir"],
    }


def rows(library, lease):
    roots = active_roots(library)
    if not roots:
        return []
    return [card for card in inventory(library,lease) if card["invocable"]]


def references(library, lease):
    return [card for card in inventory(library,lease) if not card["invocable"]]


def inventory(library, lease):
    return [_public_card(library.member_key,lease,item) for item in discover(active_roots(library))]


def lookup(library, lease, slug, *, preview_stamp=None):
    roots = active_roots(library)
    if not roots:
        raise SkillUnavailable("技能已卸载或不可用，请重新选择")
    for item in discover(roots):
        if item["slug"] == slug:
            fresh = _read_skill_entry(Path(item["dir"]), force_hash=True)
            if not fresh:
                break
            live_item = {**item, **fresh, "slug": item["slug"]}
            card = _public_card(library.member_key, lease, live_item)
            allowed = live_item["invocable"] if preview_stamp is None else card["stamp"] == preview_stamp
            if allowed:
                return card, live_item["body"]
    raise SkillUnavailable("技能已卸载或不可用，请重新选择")


def _walk_skill_files(skill_dir, root_prefix, stamp, limit=256):
    entries = {}
    paths_sizes = []
    for file_path in sorted(skill_dir.rglob("*")):
        if _is_reparse(file_path) or not file_path.is_file():
            continue
        rel_parts = file_path.relative_to(skill_dir).parts
        cur = skill_dir
        reparse_parent = False
        for seg in rel_parts[:-1]:
            cur = cur / seg
            if _is_reparse(cur):
                reparse_parent = True
                break
        if reparse_parent:
            continue
        rel = "/".join(rel_parts)
        if any(part.startswith(".") or part == "__pycache__" for part in rel.split("/")):
            continue
        size = file_path.stat().st_size
        paths_sizes.append((rel, size))
        parts = rel.split("/")
        for idx, name in enumerate(parts, 1):
            key = root_prefix + "/" + "/".join(parts[:idx])
            is_folder = idx < len(parts)
            entries[key] = {
                "name": name,
                "path": key,
                "directory": is_folder,
                "size": 0 if is_folder else size,
                "ticket": f"{stamp}:{key}",
            }
        if len(paths_sizes) >= limit:
            break
    return [entries[k] for k in sorted(entries)], paths_sizes


def detail(row, body):
    skill_dir = Path(row["localDir"]).resolve()
    if not skill_dir.is_dir():
        raise SkillUnavailable("本机技能目录已移除")
    root_prefix = "host-skills/" + row["slug"]
    files, raw_files = _walk_skill_files(skill_dir, root_prefix, row["stamp"])
    fields = project_skills.metadata(body)
    return {
        "slug": row["slug"],
        "root": root_prefix,
        "version": row["version"],
        "overview": lab.overview(body),
        "body": lab.skill_markdown(body),
        "example": fields.get("example", ""),
        "license": fields.get("license", ""),
        "fileCount": len(raw_files),
        "sizeBytes": sum(sz for _, sz in raw_files),
        "truncated": len(raw_files) >= 256,
        "files": files,
    }


def file_preview(row, item):
    skill_dir = Path(row["localDir"]).resolve()
    prefix = "host-skills/" + row["slug"] + "/"
    path = item.get("path", "") if isinstance(item, dict) else ""
    if not path.startswith(prefix):
        raise PermissionError("请选择当前技能中的文件")
    rel = path[len(prefix) :]
    if not rel or ".." in rel.split("/") or ":" in rel or "\\" in rel:
        raise PermissionError("技能文件路径无效")
    cur = skill_dir
    for seg in rel.split("/"):
        cur = cur / seg
        if _is_reparse(cur):
            raise PermissionError("技能包重解析点路径受保护")
    target = cur.resolve()
    if (target != skill_dir and skill_dir not in target.parents) or not target.is_file():
        raise FileNotFoundError("技能包内没有此文件")
    data = target.read_bytes()
    mime = local_host_files.image_type(data[: local_members.LIMIT])
    if mime and len(data) <= local_host_files.IMAGE_LIMIT:
        return {
            "kind": "image",
            "mime": mime,
            "base64": base64.b64encode(data).decode("ascii"),
            "size": len(data),
        }
    return local_host_files.text_preview(data[: local_members.LIMIT], len(data))
