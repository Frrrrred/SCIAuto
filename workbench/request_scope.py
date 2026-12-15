"""Scope local inference sessions and project only counts from the actual wire body."""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
import hmac
import json
import re
import secrets
import time

from . import official_session, toolpack_router

_active=ContextVar("request_scope",default=None)
_registry={}
_lock=Lock()
_official_key=secrets.token_bytes(32)

@contextmanager
def scope(project,lease,chat,job,model,*,child="",rules="",memory="",files=(),routing_stage="locked",
          official_mode="", official_prompt=""):
    token=secrets.token_hex(24)
    identity=(str(project.path),json.dumps([lease.sid,lease.generation,chat,child]))
    scope_order=None
    if not child and model is not None:
        with project.transaction(write=True) as db:
            project.authorize(db,lease,"read")
            db.execute("CREATE TABLE IF NOT EXISTS context_generations(chat TEXT, actor TEXT, generation INTEGER, seq INTEGER NOT NULL, PRIMARY KEY(chat,actor,generation))")
            key=(chat,lease.sid,lease.generation)
            db.execute("INSERT INTO context_generations VALUES(?,?,?,1) ON CONFLICT(chat,actor,generation) DO UPDATE SET seq=seq+1",key)
            scope_order=db.execute("SELECT seq FROM context_generations WHERE chat=? AND actor=? AND generation=?",key).fetchone()[0]
    ctx=dict(token=token,model=model,rules=rules,memory=memory,files=files,project=project,lease=lease,chat=chat,job=job,child=child,sequence=0,scope_order=scope_order)
    ctx["routing_stage"] = routing_stage
    if type(scope_order) is int and scope_order > 0 and official_mode in ("quick", "solo", "research") and not (memory or files):
        ctx["official"] = (official_mode, official_prompt)
    with _lock: _registry[token]=identity
    previous=_active.set(ctx)
    try:
        yield
    finally:
        _active.reset(previous)
        with _lock: _registry.pop(token,None)

def token():
    ctx=_active.get()
    return ctx["token"] if ctx else ""

def provider_failover_allowed():
    ctx = _active.get()
    return bool(ctx and not ctx["child"] and ctx["routing_stage"] == "balanced")


def binding(key):
    with _lock: return _registry.get(key)


def _take_official_admission():
    """Consume at most one main request, even if the active context was copied."""
    ctx = _active.get()
    if not ctx or "official" not in ctx:
        return None
    with _lock:
        admission = ctx.pop("official", None)
        if admission and not ctx["sequence"] and ctx["token"] in _registry:
            return ctx, admission


def official_continuation(body, model):
    """Only an opaque local identifier and the existing order leave Jobs."""
    entry = _take_official_admission()
    if not entry:
        return None
    ctx, (mode, prompt) = entry
    if model != ctx["model"] or model.id != body.get("model") or not model.id.startswith("ccs-via-official--"):
        return None
    if not re.fullmatch("[0-9a-f]{64}", getattr(model, "route_sha256", "") or ""):
        return None
    # Research may add a private plan, micro-skill or peer message after Jobs
    # prepared the user prompt. Such a request must not outlive this turn.
    texts = official_session.plain_dialogue(body.get("messages"))
    if not texts or texts[-1] != prompt:
        return None
    # A fork gets a separate chat ID. Restored or copied projects get a new file identity.
    project, lease = ctx["project"], ctx["lease"]
    identity = [project.id, str(project.path), project.key, project.db_key, lease.sid, lease.generation,
                lease.role, ctx["chat"], mode, ctx["routing_stage"], model.id, model.route_sha256]
    digest = hmac.digest(_official_key, json.dumps(identity).encode(), "sha256")
    return {"scope":digest.hex(), "order":ctx["scope_order"]}


def current_sample(job):
    ctx = _active.get()
    if ctx and not ctx["child"] and ctx["job"] == job:
        return ctx.get("sample")
    return None


def _memory_index(messages, memory):
    """Jobs appends memory to one user prompt. Later tool rounds may add more messages."""
    if not memory:
        return None
    fallback = None
    for index in reversed(range(len(messages))):
        message = messages[index]
        content = message.get("content")
        if isinstance(content, str) and content.endswith(memory):
            if message.get("role") == "user":
                return index
            if fallback is None:
                fallback = index
    return fallback  # Preserve existing suffix attribution for legacy message formats.


def sampled(body, *, wire_bytes: int | None = None):
    ctx=_active.get()
    if not ctx or not body:return
    model=ctx["model"]
    label=getattr(model,"window_label","")
    match=re.fullmatch(r"([0-9]+)([KM]?)",label or "")
    window=int(match[1])*{"":1,"K":1000,"M":1000000}[match[2]] if match else None
    system=body.get("system","")
    system=system if isinstance(system,str) else json.dumps(system,ensure_ascii=False)
    rules=ctx["rules"] if ctx["rules"] and ctx["rules"] in system else ""
    memory=ctx["memory"]
    files = [f for f in ctx["files"] if isinstance(f,dict)]
    attached = [f"【附件 {f['name']}】\n{f['text']}" for f in files if f.get("name") and f.get("text")]
    attachment_bytes = images = 0
    messages = []
    has_calls = False
    source = body.get("messages", [])
    memory_index = _memory_index(source, memory)
    for index, msg in enumerate(source):
        item = dict(msg)
        content = item.get("content")
        if isinstance(content,str):
            if index == memory_index:
                content = content[:-len(memory)]
            for entry in attached:
                if entry in content:
                    content = content.replace(entry,"",1)
                    attachment_bytes += len(entry.encode())
            item["content"] = content
        elif isinstance(content,list):
            kept = []
            for block in content:
                if not has_calls and isinstance(block, dict) and block.get("type") == "tool_use":
                    has_calls = True
                if isinstance(block,dict) and block.get("type")=="image" and block.get("source"):
                    images += 1
                else:
                    kept.append(block)
            item["content"] = kept
        messages.append(item)
    counts=toolpack_router.compute_context_anatomy(model_window=window,system_text=system.replace(rules,"",1) if rules else system,
        instructions_text=rules,memory_text=memory if memory_index is not None else "",tools=body.get("tools",()),messages=messages,
        attachments_bytes=attachment_bytes,image_count=images)
    if has_calls and not ctx["child"]:
        from .context_reuse import measure
        reuse = measure(source)
        if reuse["groups"] or reuse["excluded"]:
            counts["toolReuse"] = reuse
    ctx["sequence"] += 1
    counts.update(project=ctx["project"].id, chat=ctx["chat"], generation=ctx["lease"].generation,
                  sampledAtMs=time.time_ns()//1000000, scopeOrder=ctx["scope_order"], model=body.get("model"),modelWindow=window,windowSource="catalogue" if window else "unknown",
                  source="sent-request",wireBodyBytes=len(json.dumps(body,ensure_ascii=False).encode()) if wire_bytes is None else int(wire_bytes),requestNumber=ctx["sequence"],
                  job=ctx["job"],attachedTextBytes=attachment_bytes,imagesSent=images,
                  imageReferences=sum(str(f.get("name","")).lower().endswith((".png",".jpg",".jpeg",".webp",".gif")) for f in files),
                  tokenMethod="estimated")
    if not window:
        counts.update(utilizationPct=None,shouldAutoCompact=None)
        for seg in counts["segments"].values():seg["windowPct"]=None
    ctx["sample"] = counts
    if not ctx["child"]:
        project,lease = ctx["project"],ctx["lease"]
        with project.transaction(write=True) as db:
            project.authorize(db,lease,"read")
            db.execute("""CREATE TABLE IF NOT EXISTS context_samples(chat TEXT,actor TEXT,generation INTEGER,
                         job TEXT,stats TEXT, PRIMARY KEY(chat,actor,generation))""")
            previous=db.execute("SELECT job,stats FROM context_samples WHERE chat=? AND actor=? AND generation=?",
                                (ctx["chat"],lease.sid,lease.generation)).fetchone()
            if previous:
                old=json.loads(previous[1])
                if old.get("scopeOrder") and ctx["scope_order"] and old["scopeOrder"]>ctx["scope_order"]:return
                if previous[0]==ctx["job"]:
                    counts["requestNumber"]=max(counts["requestNumber"],old.get("requestNumber",0)+1)
            db.execute("INSERT OR REPLACE INTO context_samples VALUES(?,?,?,?,?)",
                       (ctx["chat"],lease.sid,lease.generation,ctx["job"],json.dumps(counts)))
