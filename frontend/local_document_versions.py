"""Versioned edit receipts on the same SQLite transaction as the manuscript."""
import hashlib
import json
from uuid import UUID

from local_manuscript_package import check_source, source_limit
from workbench.turns import exists


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def record_author(db, chat, kind, rev, actor, device, operation):
    db.execute("""CREATE TABLE IF NOT EXISTS document_authors(
        chat TEXT,kind TEXT,rev INTEGER,actor TEXT,device TEXT,operation TEXT,
        PRIMARY KEY(chat,kind,rev))""")
    db.execute("INSERT INTO document_authors VALUES(?,?,?,?,?,?)",
               (chat, kind, rev, actor, device, operation))


def version(db, chat, kind, rev):
    from local_research import document
    source = document(db, chat, kind, rev)
    return {"rev": rev, "source": source, "sha256": digest(source)}


def journal(db, chat, kind, cursor):
    rows = db.execute("SELECT rev,source FROM manuscripts WHERE chat=? AND kind=? AND rev>? ORDER BY rev LIMIT 100",
                      (chat, kind, cursor))
    authors = {}
    if exists(db,"document_authors"):
        authors = {r["rev"]: r for r in db.execute("""SELECT * FROM document_authors WHERE chat=? AND kind=?
            AND rev>? ORDER BY rev LIMIT 100""", (chat,kind,cursor))}
    return [event(row, authors.get(row["rev"])) for row in rows]


def event(row, author):
    identity = {k:author[k] for k in ("actor","device","operation")} if author else {"actor":"unknown"}
    return {"sequence":row["rev"], "rev":row["rev"], "sha256":digest(row["source"]), **identity}


def intent(args, kind):
    operation = args.get("operation")
    if not isinstance(operation, str):
        raise ValueError("缺少文稿操作标识")
    base, source = args.get("base"), args.get("source")
    if type(base) is not int or base < 0:
        raise ValueError("文稿基版无效")
    check_source(source, max_bytes=source_limit(kind))
    return str(UUID(operation)), base, source


def previous(db, key, fingerprint):
    db.execute("""CREATE TABLE IF NOT EXISTS document_edits(
        chat TEXT,kind TEXT,principal TEXT,operation TEXT,fingerprint TEXT,result TEXT,
        PRIMARY KEY(chat,kind,principal,operation))""")
    row = db.execute("SELECT fingerprint,result FROM document_edits WHERE chat=? AND kind=? AND principal=? AND operation=?",key).fetchone()
    if row and row["fingerprint"] != fingerprint:
        raise ValueError("该操作标识已绑定其他基版或正文")
    return json.loads(row["result"]) if row else None


def apply(desk, db, kind, base, source, author, queue, workspace=None):
    from local_research import latest
    now = latest(db, desk.chat, kind)
    if now["rev"] != base:
        return {"accepted":False, "rev":now["rev"]}
    payload={"source":source,"workspace":workspace} if workspace else source
    result = desk.save_in(db, kind, base, payload, queue, author)
    return {"accepted":True, **result}


def commit(desk, db, kind, principal, actor, device, args, queue=False):
    operation, base, source = intent(args, kind)
    key = (desk.chat, kind, desk.project.id+":"+principal, operation)
    intent_fields=[base,source,queue]
    if args.get("workspace"): intent_fields.append(args["workspace"])
    fingerprint = digest(json.dumps(intent_fields, ensure_ascii=False,sort_keys=True))
    result = previous(db, key, fingerprint)
    if result is None:
        result = apply(desk, db, kind, base, source, (actor,device,operation), queue,args.get("workspace"))
        db.execute("INSERT INTO document_edits VALUES(?,?,?,?,?,?)", (*key, fingerprint, json.dumps(result)))
    elif result.get("accepted") and result.get("workspace"):
        from local_research import latest
        from local_manuscript_workspace import verify_saved
        current = latest(db, desk.chat, kind)
        if current["rev"] == result["rev"]:
            verify_saved(db, desk, kind, current)
    reply = dict(result, operation=operation, base=base)
    if not result["accepted"]:
        from local_research import DEFAULTS
        rev = result["rev"]
        current = version(db, desk.chat, kind, rev) if rev else {"rev":0,"source":DEFAULTS[kind],"sha256":digest(DEFAULTS[kind])}
        reply.update(current=current, proposed=source)
    return reply
