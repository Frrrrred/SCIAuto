"""Local writing preferences and B2 Hierarchical `SCIAuto.md` + `.sciauto/rules/*.md` progressive rules."""
from fnmatch import fnmatch
import hashlib
import json
from pathlib import Path
import re
from .event_log import host_control_write_scope, is_reparse_or_link, record_host_file_digest
from . import rule_files, turns
from .project import Busy

LABELS = {"host":"主机", "project":"工程", "chat":"会话"}
PRIORITY = "以下是用户当前保存的写作与输出偏好。格式冲突时，会话优先于工程，工程优先于主机。继续采用各层中互不冲突的要求。"

def fingerprint(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _rule_access(root):
    from . import agent_tools, hooks
    locks = hooks._list_blind_locks_readonly(Path(root), strict=True)
    return lambda relative: not agent_tools._is_blind_locked_nfc_nfd(relative, locks)


def source_paths(hits):
    """Canonical files behind the outbound rules, including merged aliases."""
    return frozenset(source["path"] for hit in hits for source in (hit, *hit.get("duplicates", ()))
                     if source["path"] not in {"host", "chat", "user"})

def current(db, lease, chat):
    if turns.exists(db, "chat_instructions"):
        row = db.execute("SELECT content FROM chat_instructions WHERE chat=? AND actor=? AND generation=?",
                         (chat, lease.sid, lease.generation)).fetchone()
        if row:
            return row[0]
    return ""

def snapshot(lease, chat, content):
    version = fingerprint(json.dumps([lease.sid, lease.generation, chat, content], ensure_ascii=False))
    return {"exists":bool(content), "content":content, "version":version}

def save(db, lease, chat, expected, content):
    previous = snapshot(lease, chat, current(db, lease, chat))
    if content == previous["content"]:
        return previous
    if previous["version"] != expected:
        raise Busy("会话指令已更改，请先载入最新版本")
    db.execute("""CREATE TABLE IF NOT EXISTS chat_instructions(
        chat TEXT REFERENCES chats(id), actor TEXT, generation INTEGER, content TEXT NOT NULL,
        PRIMARY KEY(chat,actor,generation))""")
    db.execute("INSERT OR REPLACE INTO chat_instructions VALUES(?,?,?,?)",
               (chat, lease.sid, lease.generation, content))
    return snapshot(lease, chat, content)

def active(db, lease, chat, defaults):
    values = dict(defaults, chat=current(db, lease, chat))
    return {scope:values[scope] for scope in LABELS if values.get(scope,"").strip()}

def render(layers):
    if len(layers) <= 1:
        return next(iter(layers.values()), "")
    return PRIORITY + "\n\n" + "\n\n".join(f"【{LABELS[scope]}偏好】\n{content}" for scope,content in layers.items())

def record(db, job, layers, hits=()):
    if not layers and not hits:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS instruction_receipts(
        job TEXT PRIMARY KEY REFERENCES jobs(id), sources TEXT NOT NULL)""")
    sources = [{"scope":scope, "sha256":fingerprint(content)} for scope,content in layers.items()] + list(hits)
    db.execute("INSERT INTO instruction_receipts VALUES(?,?)", (job,json.dumps(sources)))

def decorate(db, chat, messages):
    if not turns.exists(db,"instruction_receipts"):
        return
    rows = db.execute(f"""SELECT r.job,r.sources FROM instruction_receipts r
                         JOIN {turns.history_jobs(db)} j ON j.id=r.job WHERE j.chat=?""",(chat,))
    sources = dict(rows)
    for message in messages:
        if message.get("turn") in sources:
            message["instructionSources"] = json.loads(sources[message["turn"]])


def _parse_rule_frontmatter(raw_text: str) -> tuple[dict, str]:
    text = raw_text.lstrip("\ufeff")
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return {}, text.strip()
    lines = text.splitlines()
    end_idx = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end_idx is None:
        return {}, text.strip()
    meta: dict = {}
    for ln in lines[1:end_idx]:
        s = ln.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        k, v = s.split(":", 1)
        val = v.strip()
        if val.startswith("[") and val.endswith("]"):
            meta[k.strip()] = [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]
        else:
            meta[k.strip()] = val.strip("'\"")
    return meta, "\n".join(lines[end_idx + 1 :]).strip()


def _compile_glob_regex(norm_pat: str) -> re.Pattern[str]:
    out: list[str] = ["^"]
    i = 0
    n = len(norm_pat)
    while i < n:
        if norm_pat[i : i + 3] == "**/":
            out.append("(?:.+/)?")
            i += 3
        elif norm_pat[i : i + 3] == "/**" and i + 3 == n:
            out.append("(?:/.*)?")
            i += 3
        elif norm_pat[i : i + 2] == "**":
            out.append(".*")
            i += 2
        elif norm_pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif norm_pat[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(norm_pat[i]))
            i += 1
    out.append("$")
    return re.compile("".join(out))


def _glob_matches_any(globs: list[str], target_paths: list[str]) -> str | None:
    for pat in globs:
        norm_pat = pat.replace("\\", "/").lstrip("/")
        if not norm_pat:
            continue
        rx = _compile_glob_regex(norm_pat)
        for tgt in target_paths:
            norm_tgt = str(tgt or "").replace("\\", "/").lstrip("/")
            if norm_tgt and (rx.match(norm_tgt) or fnmatch(norm_tgt, norm_pat)):
                return f"glob:{norm_pat} -> {norm_tgt}"
    return None


def resolve_hierarchical_instructions(
    *,
    workspace_path: str | Path | None,
    target_paths: list[str] | tuple[str, ...] = (),
    prompt_text: str = "",
    host_text: str = "",
    project_text: str | None = None,
    user_text: str = "",
    chat_text: str = "",
    project=None,
) -> dict:
    """Resolve `host -> user -> root SCIAuto.md -> subdir SCIAuto.md -> .sciauto/rules/*.md -> chat`
    with `trigger: always | glob | model_decision` progressive disclosure and SHA-256 receipts.
    """
    # One record determines both the outbound text and its receipt. Later (more specific)
    # rules win when identical bodies occur at different scopes. Retain all source paths.
    unique: dict[str, tuple[dict, str]] = {}
    seen_files: set[Path] = set()

    def _add_hit(scope_label: str, path_label: str, trigger: str, reason: str, body: str):
        clean = str(body or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not clean:
            return
        digest = fingerprint(clean)
        hit = {"scope": scope_label, "path": path_label, "trigger": trigger,
               "triggerReason": reason, "sha256": digest}
        if digest in unique:
            previous, _ = unique.pop(digest)
            copies = previous.pop("duplicates", [])
            copies.append(previous)
            hit["duplicates"] = copies
        unique[digest] = hit, clean

    if host_text.strip():
        _add_hit("主机指令", "host", "always", "host_default", host_text)
    if user_text.strip():
        _add_hit("用户指令", "user", "always", "user_profile", user_text)

    if workspace_path is not None:
        root = Path(workspace_path)
        allowed = _rule_access(root)
        def rule_text(relative):
            if not allowed(relative):
                return None
            _, data = rule_files.read(root, relative, project)
            if data is not None:
                return data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
            return None
        for rel_candidate in ("AGENTS.md", "SCIAuto.md", ".sciauto/AGENTS.md"):
            if not allowed(rel_candidate):
                continue
            cand_path = root / rel_candidate
            # The editor's authorized snapshot can include a recoverable pre-publish version.
            raw_txt = (project_text if rel_candidate == ".sciauto/AGENTS.md" and project_text is not None
                       else rule_text(rel_candidate))
            if raw_txt is not None:
                seen_files.add(cand_path)
                _add_hit("工程根契约", rel_candidate, "always", "workspace_root", raw_txt)

        # Walk ancestor directories of active target_paths for directory-scoped AGENTS.md / SCIAuto.md
        for raw_tgt in target_paths or ():
            clean_rel = str(raw_tgt or "").replace("\\", "/").strip("/")
            if not clean_rel:
                continue
            parts = clean_rel.split("/")[:-1]
            cur_dir = root
            for seg in parts:
                if not rule_files.valid_component(seg) or seg.casefold() == ".sciauto":
                    break
                cur_dir = cur_dir / seg
                for sub_name in ("AGENTS.md", "SCIAuto.md"):
                    sub_md = cur_dir / sub_name
                    if sub_md in seen_files:
                        continue
                    rel_md = sub_md.relative_to(root).as_posix()
                    text = rule_text(rel_md)
                    if text is not None:
                        seen_files.add(sub_md)
                        _add_hit("子目录契约", rel_md, "directory", f"ancestor_of:{clean_rel}", text)

        # Evaluate progressive rules through the same held-directory reader.
        prompt_low = str(prompt_text or "").casefold()
        norm_targets = [str(p).replace("\\", "/").lstrip("/") for p in (target_paths or ())]
        for name in rule_files.markdown_names(root, project):
            rel_rule = f".sciauto/rules/{name}"
            raw_rule = rule_text(rel_rule)
            if raw_rule is None:
                continue
            meta, body = _parse_rule_frontmatter(raw_rule)
            trig = str(meta.get("trigger") or "always").strip().lower()
            if trig == "always":
                _add_hit("工程规则", rel_rule, "always", "always_on", body)
            elif trig == "glob":
                globs = meta.get("globs") if isinstance(meta.get("globs"), list) else []
                reason = _glob_matches_any([str(g) for g in globs], norm_targets)
                if reason:
                    _add_hit("渐进路径规则", rel_rule, "glob", reason, body)
            elif trig == "model_decision":
                kws = meta.get("keywords") if isinstance(meta.get("keywords"), list) else []
                desc_str = str(meta.get("description") or "")
                matched_kw = next((k for k in [*kws, desc_str] if str(k).strip() and str(k).casefold() in prompt_low), None)
                if not matched_kw and desc_str and prompt_low:
                    stop_w = {"the", "and", "for", "with", "protocol", "rule", "rules", "always", "when", "use"}
                    desc_toks = {w for w in re.findall(r"[a-z0-9_.-]{3,}|[\u4e00-\u9fff]{2,}", desc_str.casefold()) if w not in stop_w}
                    prompt_toks = set(re.findall(r"[a-z0-9_.-]{3,}|[\u4e00-\u9fff]{2,}", prompt_low))
                    shared = sorted(desc_toks & prompt_toks)
                    if len(shared) >= 2 or (len(desc_toks) == 1 and len(shared) == 1):
                        matched_kw = "+".join(shared[:3])
                if matched_kw:
                    _add_hit("按需语义规则", rel_rule, "model_decision", f"semantic:{matched_kw}", body)

    if chat_text.strip():
        _add_hit("会话指令", "chat", "always", "active_chat", chat_text)

    hits = [hit for hit, _ in unique.values()]
    sections = [f"【{hit['scope']} ({hit['path']})】\n{body}" for hit, body in unique.values()]
    if len(hits) == 1 and hits[0]["path"] in ("host", "chat"):
        rendered = next(iter(unique.values()))[1]
    else:
        rendered = (PRIORITY + "\n\n" if len(sections) > 1 else "") + "\n\n".join(sections)
    return {"rendered": rendered, "hits": hits}


def read_project_instructions(workspace_path: str | Path | None, project=None) -> dict:
    """Unified reader checking root `AGENTS.md`, `SCIAuto.md`, and `.sciauto/AGENTS.md`."""
    if workspace_path is None:
        return {"exists": False, "content": "", "version": "absent", "path": "AGENTS.md"}
    allowed = _rule_access(workspace_path)
    for rel in ("AGENTS.md", "SCIAuto.md", ".sciauto/AGENTS.md"):
        if not allowed(rel):
            continue
        _, raw = rule_files.read(workspace_path, rel, project)
        if raw is not None:
            text = raw.decode("utf-8-sig", errors="replace")
            if text.strip():
                return {
                    "exists": True,
                    "content": text,
                    "version": hashlib.sha256(raw).hexdigest(),
                    "path": rel,
                }
    return {"exists": False, "content": "", "version": "absent", "path": "AGENTS.md"}


def write_project_instructions(workspace_path: str | Path, content: str) -> dict:
    """Atomically synchronize root `AGENTS.md` and `.sciauto/AGENTS.md` (plus `SCIAuto.md` if present)."""
    if not isinstance(content, str) or "\x00" in content:
        raise ValueError("工程指令需要有效的 UTF-8 文本")
    data = content.encode("utf-8")
    if len(data) > 65536:
        raise ValueError("工程指令超过 64 KiB")
    root = Path(workspace_path).resolve()
    root_agents = root / "AGENTS.md"
    if root_agents.exists() and is_reparse_or_link(root_agents):
        raise PermissionError("AGENTS.md 不能是符号链接或重解析点")
    root_agents.write_bytes(data)

    sciauto_md = root / "SCIAuto.md"
    if sciauto_md.is_file() and not is_reparse_or_link(sciauto_md):
        sciauto_md.write_bytes(data)

    ctrl_dir = root / ".sciauto"
    if ctrl_dir.is_dir():
        ctrl_agents = ctrl_dir / "AGENTS.md"
        with host_control_write_scope(ctrl_agents):
            ctrl_agents.write_bytes(data)
            record_host_file_digest(ctrl_agents, hashlib.sha256(data).hexdigest(), data)
    return {
        "exists": bool(content.strip()),
        "content": content,
        "version": hashlib.sha256(data).hexdigest(),
        "path": "AGENTS.md",
    }


def preview_external_agent_rules(workspace_path: str | Path | None, project=None) -> list[dict]:
    """Read-only discovery of CLAUDE.md, AGENTS.md, and GEMINI.md for previewed cross-agent import."""
    if workspace_path is None:
        return []
    candidates = (
        ("CLAUDE.md", "claude-code"),
        ("AGENTS.md", "codex"),
        ("GEMINI.md", "antigravity"),
    )
    out = []
    allowed = _rule_access(workspace_path)
    for fname, eco in candidates:
        if not allowed(fname):
            continue
        status, raw = rule_files.read(workspace_path, fname, project)
        if status == "missing":
            continue
        item = {"filename": fname, "ecosystem": eco, "status": status}
        if raw is not None:
            item.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                        preview=raw.decode("utf-8", "replace")[:600])
        out.append(item)
    return out


def inspect_rules(project, lease, **options):
    from .event_log import get_workspace_guard_lock
    project.check(lease)
    with get_workspace_guard_lock(project.path):
        result = resolve_hierarchical_instructions(workspace_path=project.path, project=project, **options)
        result["externalCandidates"] = preview_external_agent_rules(project.path, project)
    project.check(lease)
    return result
