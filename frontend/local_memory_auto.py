"""Select authorized notes for this send. Only the outgoing body contains their text."""
import local_memory
import local_memory_search
from workbench import memory_policy as policy
from workbench.event_log import get_workspace_guard_lock


def candidates(db,settings,text):
    for name,consent in settings["notes"].items():
        if not consent["enabled"]:
            continue
        row=policy.current(db,name)
        if row and row["version"]==consent["version"]:
            note=local_memory.record(row)
            if note["title"].casefold() not in text.casefold():
                yield note


def bounded(hits,settings,room):
    selected=[]
    for note in hits:
        size=len(policy.block(note).encode())
        if size<=room:
            selected.append(policy.claim(note,settings["notes"][note["filename"]],settings["project"]))
            room-=size
        if len(selected)==3:
            break
    return selected


def select(project,lease,text,room):
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db,lease)
        settings=policy.state(db,lease)
        if not settings["project"]["enabled"]:
            return []
        notes=list(candidates(db,settings,text))
    if not notes or not text.strip():
        return []
    hits,_=local_memory_search.matching(text.strip()[:512],notes)
    return bounded(hits,settings,min(room,8192))


def for_turn(project,lease,draft,prompt,explicit):
    with get_workspace_guard_lock(project.path), project.transaction() as db:
        project.authorize(db,lease)
        text=policy.context(db,lease,explicit)
    room=65536-len(prompt.encode())-len(text.encode())
    if explicit and room<0:
        raise ValueError("显式引用的科研记忆超出本轮可用空间")
    selected={s["filename"] for s in explicit}
    return explicit+[s for s in select(project,lease,draft,room) if s["filename"] not in selected]
