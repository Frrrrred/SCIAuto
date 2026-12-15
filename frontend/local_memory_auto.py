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


def candidates(db,settings,text):
    for name,consent in settings["notes"].items():
        if not consent["enabled"]:
            continue
        row=policy.current(db,name)
        if row and row["version"]==consent["version"]:
            note=local_memory.record(row)
            if note["title"].casefold() not in text.casefold():
                yield note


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
    if not text.strip() or room <= 0:
        return []
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db,lease)
        settings=policy.state(db,lease)
        if not settings["project"]["enabled"]:
            return []
        notes=[r for r in candidates(db,settings,text)
               if r["filename"] not in exclude and len(policy.block(r).encode()) <= room]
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
