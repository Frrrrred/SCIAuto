"""Owner-reviewed SCIAutoMemory proposals. Only a confirmed local revision survives restart."""
from dataclasses import dataclass
import secrets
import time

from sciauto.contracts import DomainError
from sciauto.privacy import redact
from workbench import hindsight_transport
from workbench.services.turn_orchestrator import mask_outbound_secrets


LOCAL = {"knowledge": set(), "history":{"filename"},
         "archive":{"filename","version","confirmed"},
         "restore":{"filename","version","target","confirmed"}}
FIELDS = LOCAL | {
    "reflect_preview":{"query"}, "reflect":{"approval","confirmed"},
    "adopt":{"approval","confirmed","filename","version","title","body"},
}


def _reject(message):
    raise DomainError("reflection_changed", message, http_status=409)


@dataclass
class Review:
    query: str
    approval: str
    deadline: float
    sources: tuple = ()
    used: bool = False

    def consume(self, args):
        if self.used or time.monotonic() > self.deadline or self.approval != args["approval"] or args["confirmed"] is not True:
            _reject("请刷新并单独确认本次操作")
        self.used = True


def _safe(text):
    from local_memory_auto import _CREDENTIAL_HINT
    masked, _ = mask_outbound_secrets(redact(text))
    if _CREDENTIAL_HINT.search(text) or masked != text or "\0" in text:
        _reject("检测到可能的凭证或敏感字段，请去除后重试")
    return text


def preview(session, bank, query):
    content = hindsight_transport.reflection_prompt(query)
    nonce = secrets.token_urlsafe(24)
    session.reflection = Review(_safe(query.strip()), nonce, time.monotonic()+120)
    return dict(approval=nonce, content=content, bank=bank)


def claim(session, args, *, adopt=False):
    ticket = session.reflection
    if not ticket or bool(ticket.sources) != adopt:
        _reject("请先预览问题或完成有来源的深度反思")
    ticket.consume(args)
    return ticket


def check(session, ticket, *, sending=True):
    if session.reflection is not ticket or (sending and time.monotonic() > ticket.deadline):
        _reject("本次反思已过期或已被新的问题取代")


def result(session, ticket, data, references):
    # Expiry bounds dispatch. A slow service must not turn an authorized answer into a paid retry.
    check(session, ticket, sending=False)
    session.reflection = None
    sources = {}
    unmatched = data["unmatched"]
    for ref in data["results"]:
        key = ref["document_id"]
        known = references.get(key)
        if not known or known[0] != ref["metadata"]:
            unmatched += 1
        else:
            sources[key] = known[1]
    can_save = 0 < len(sources) <= 32 and not unmatched
    token = secrets.token_urlsafe(24) if can_save else None
    text = _safe(data["text"])
    if can_save:
        session.reflection = Review(ticket.query, token, time.monotonic()+900, tuple(sources.values()))
    return dict(text=text, usage=data["usage"], sources=list(sources.values()),
                unmatched=unmatched, canAdopt=can_save, approval=token)


def adopt(project, lease, session, args):
    from workbench import knowledge_history
    ticket = claim(session, args, adopt=True)
    fields = {k:args[k] for k in ("filename","version","title","body")}
    for key in ("title","body"):
        if not isinstance(fields[key], str):
            _reject("请填写知识标题与正文")
        _safe(fields[key])
    with project.transaction(write=True) as db:
        project.authorize(db, lease, "manage")
        card = knowledge_history.adopt(db, **fields, query=ticket.query, sources=list(ticket.sources))
    return {"card":card}


def local(project, lease, action, args):
    from workbench import knowledge_history
    write = action in ("archive","restore")
    if write and args["confirmed"] is not True:
        _reject("请先确认本次知识变更")
    with project.transaction(write=write) as db:
        project.authorize(db, lease, "manage")
        if action == "knowledge":
            return {"cards":knowledge_history.listing(db)}
        name = args["filename"]
        if action == "history":
            return {"cards":knowledge_history.history(db,name)}
        if action == "archive":
            return {"card":knowledge_history.archive(db,name,args["version"])}
        return {"card":knowledge_history.restore(db,name,args["version"],args["target"])}
