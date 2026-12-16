"""Select authorized notes for this send. Only the outgoing body contains their text."""
import re

import local_memory
import local_memory_search
from sciauto.contracts import DomainError
from sciauto.privacy import redact
from workbench import memory_policy as policy
from workbench.event_log import get_workspace_guard_lock
from workbench.services.turn_orchestrator import mask_outbound_secrets


# Unknown credential formats cannot be redacted reliably. Keep the whole query local.
_CREDENTIAL_HINT = re.compile(
    r"""(?:password|passwd|api[_-]?key|access[_-]?key|token|secret|cookie)["']?\s*[:=]"""
    r"""|\bauthorization["']?\s*[:=]\s*["']?basic\b|://[^\s/@]+@""",
    re.I,
)
_REFERENCE = re.compile(r"@\[[^\]\n]*\]?|@(?:file|folder|skill|agent|memory|turn|task):\S+")
_NEGATED = re.compile(r"不要|不用|无需|不使用|不参考|不引用|忽略|排除|禁用|别用|勿用|\b(?:not|never|ignore|exclude|without|don't)\b")
_SKIP_AUTO = re.compile(
    r"(?:不要|不允许|不用|不要再|无需|不|忽略|排除|禁用|别|勿|禁止|避免)\s*"
    r"(?:(?:自动|使用|访问|调用|搜索|检索|读取|参考|引用|加载|召回|用|查阅|项目|历史|长期|任何|本地|已有)\s*){0,5}"
    r"(?:记忆|SCIAutoMemory|Hindsight)"
    r"|\b(?:never|not|ignore|exclude|without|don['’]t|no)\s+"
    r"(?:(?:use|using|query|call|invoke|recall|recalling|read|access|any|the|project|saved|long-term)\s+){0,5}"
    r"(?:memor(?:y|ies)|SCIAutoMemory|Hindsight)\b", re.I)


def candidates(db,settings):
    for name,consent in settings["notes"].items():
        if not consent["enabled"]:
            continue
        row=policy.current(db,name)
        if row and row["version"]==consent["version"]:
            yield local_memory.record(row)


def _title_match(title, plain):
    # A Latin identifier may be adjacent to Chinese prose, but not embedded in another identifier.
    if len(title)==1 and title!=plain:
        return None
    left = r"(?<![a-z0-9_])" if re.match(r"[a-z0-9_]", title) else ""
    right = r"(?![a-z0-9_])" if re.search(r"[a-z0-9_]$", title) else ""
    return re.search(left + re.escape(title) + right, plain)


def _mentions(named, plain, exclude):
    spans = []
    for title in named:
        match = _title_match(title, plain)
        if match:
            spans.append((match.start(), -match.end(), title))
    end = 0
    for start, stop, title in sorted(spans):
        if start < end:
            continue
        end = -stop
        note = named[title]
        if note and note["filename"] not in exclude:
            yield note


def _partition(notes, text, exclude):
    """Separate deliberate title matches from search, without mistaking reference labels for consent."""
    folded = text.casefold()
    plain = _REFERENCE.sub(" ", text).strip().casefold()
    named, other = {}, []
    for note in notes:
        title = note["title"].casefold()
        if title in folded:
            # Count collisions before size filtering or excluding a note already named with @memory.
            named[title] = None if title in named else note
        elif note["filename"] not in exclude:
            other.append(note)
    if _NEGATED.search(plain):
        return [], other
    return list(_mentions(named, plain, exclude)), other


def bounded(hits,settings,room,ranked=()):
    selected=[]
    for note in hits:
        size=len(policy.block(note).encode())
        if size<=room:
            source=policy.claim(note,settings["notes"][note["filename"]],settings["project"])
            if (note["filename"],note["version"]) in ranked:
                source["ranking"]="hindsight"
            selected.append(source)
            room-=size
        if len(selected)==3:
            break
    return selected


def _remote(library, project, lease, draft):
    if not getattr(library, "hindsight_sessions", None) or _CREDENTIAL_HINT.search(draft):
        return []
    import local_hindsight

    # Redact the whole draft first. Clipping could otherwise expose part of a key.
    clean, _ = mask_outbound_secrets(redact(draft))
    query = _REFERENCE.sub("", clean).strip()[:512]
    if not query:
        return []
    try:
        return local_hindsight.auto_rank(library, project, lease, query)
    except (DomainError, OSError):
        return []


def _ordered(notes, ranked, query):
    # Remote results only identify local candidates. No remote text is accepted.
    available = {(r["filename"], r["version"]):r for r in notes}
    for key in ranked:
        if key in available:
            yield available.pop(key)
    if available:
        hits, _ = local_memory_search.matching(query, list(available.values()))
        yield from hits


def _current(project, lease, sources):
    if not sources:
        return []
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db, lease)
        settings = policy.state(db, lease)
        return [s for s in sources if policy.valid(settings, s)
                and (row := policy.current(db, s["filename"])) and row["version"] == s["version"]]


def select(project,lease,text,room,*,library=None,exclude=()):
    room = min(room, 8192)
    if not text.strip() or room <= 0 or _SKIP_AUTO.search(text):
        return []
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db,lease)
        settings=policy.state(db,lease)
        if not settings["project"]["enabled"]:
            return []
        named, notes = _partition(candidates(db,settings), text, exclude)
        notes = [r for r in notes if len(policy.block(r).encode()) <= room]
    if named:
        selected = bounded(named, settings, room)
        for source in selected:
            source["ranking"] = "title"
        return _current(project, lease, selected)
    if not notes:
        return []
    ranked = _remote(library, project, lease, text)
    hits = _ordered(notes, ranked, text.strip()[:512])
    return _current(project, lease, bounded(hits, settings, room, ranked))


def for_turn(project,lease,draft,prompt,explicit,*,library=None):
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db,lease)
        text=policy.context(db,lease,explicit)
    room=65536-len(prompt.encode())-len(text.encode())
    if explicit and room<0:
        raise ValueError("显式引用的科研记忆超出本轮可用空间")
    selected={s["filename"] for s in explicit}
    return explicit+select(project,lease,draft,room,library=library,exclude=selected)
