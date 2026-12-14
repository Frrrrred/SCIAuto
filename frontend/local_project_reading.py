"""DOI lookup within the current owner's project, across that owner's conversations."""
import json
from hashlib import sha256

from local_paper_ids import identify
from local_public_library import one, transaction, text_field
from local_research import b64
from local_bibliography import stamp
import local_supplements as attachments
from workbench.turns import exists


def doi_value(value):
    kind, doi = identify(text_field(value, 512))
    if kind not in ("doi", "arxiv-doi"):
        raise ValueError("请输入论文 DOI 或 DOI 链接")
    return doi


def cited(db, sid, doi):
    rows = db.execute("""SELECT c.id,c.chat,c.claim,c.note,c.anchor,c.edition,c.n,e.sha,e.xmlsha
        FROM lit_citations c JOIN chats t ON t.id=c.chat JOIN lit_editions e ON e.id=c.edition AND e.doi=c.doi
        WHERE t.actor=? AND c.doi=? ORDER BY c.rowid""", (sid, doi))
    return [dict(row) for row in rows]


def originals(db, sid, doi):
    rows = db.execute("""SELECT q.chat FROM lit_queries q JOIN lit_screen s ON s.query=q.id
        JOIN chats t ON t.id=q.chat WHERE t.actor=? AND s.doi=?
        UNION SELECT v.chat FROM sup_versions v JOIN chats t ON t.id=v.chat
        WHERE t.actor=? AND v.doi=? ORDER BY 1""", (sid, doi, sid, doi))
    result = []
    for (chat,) in rows:
        for item in attachments.versions(db, (chat, doi)):
            result.append({k:item[k] for k in ("name","rev","sha","url","source","bytes")} |
                          {"chat":chat, "edition":item.get("legacy")})
    return result


def mark_sources(db, sid, doi):
    if not exists(db, "pdf_markup"):
        return []
    sql = """SELECT DISTINCT m.chat,m.sha FROM pdf_markup m JOIN chats t ON t.id=m.chat
             JOIN research_library l ON l.chat=m.chat AND l.sha=m.sha
             JOIN lit_editions e ON e.sha=l.sha WHERE t.actor=? AND e.doi=?"""
    rows = set(db.execute(sql, (sid, doi)))
    if exists(db, "paper_members") and exists(db, "paper_files"):
        rows.update(db.execute("""SELECT DISTINCT m.chat,f.sha FROM paper_members m
            JOIN chats t ON t.id=m.chat JOIN paper_files f ON f.id=m.id
            WHERE t.actor=? AND m.id=?""", (sid, "doi:"+doi)))
    return sorted(tuple(r) for r in rows)


def marks(db, sid, doi):
    if not exists(db,"pdf_markup"):
        return []
    result=[]
    for chat, sha in mark_sources(db,sid,doi):
        rows=db.execute("SELECT rev,digest,mark FROM pdf_markup WHERE chat=? AND sha=? ORDER BY rev",(chat,sha))
        for rev,digest,payload in rows:
            m=json.loads(payload)
            result.append(dict(chat=chat,sha=sha,rev=rev,digest=digest,page=m["page"],note=m["note"],quote=m["quote"]))
    return result


def verified_bytes(raw, expected):
    if sha256(raw).hexdigest()!=expected:
        raise ValueError("工程原件摘要不符")
    return b64(raw)


def history(db,chat):
    if not exists(db,"reading_log"):
        return []
    return [dict(r) for r in db.execute(
        "SELECT seq,doi,at,notes,files FROM reading_log WHERE chat=? ORDER BY seq DESC LIMIT 100",(chat,))]


def memos(db, chat):
    if not exists(db, "reading_memos"):
        return []
    rows = db.execute("""SELECT id, identity, value, at FROM reading_memos
                         WHERE chat=? ORDER BY rowid DESC LIMIT 100""", (chat,))
    return [dict(row) for row in rows]


class ProjectReading:
    def reading_history(self):
        with transaction(self) as db:
            return {"items":history(db,self.chat), "memos":memos(db,self.chat)}

    def reading_memo(self, identifier, value, intent):
        """Record the reader's own text separately from source-backed citations."""
        from local_home import validate_intent

        validate_intent(intent)
        kind, key = identify(text_field(identifier, 512))
        identity = f"{'doi' if kind == 'arxiv-doi' else kind}:{key}"
        note = text_field(value, 8192)
        with self.transaction(True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS reading_memos(
                chat TEXT NOT NULL, id TEXT NOT NULL, identity TEXT NOT NULL,
                value TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(chat,id))""")
            db.execute("""INSERT INTO reading_memos(chat,id,identity,value,at)
                          VALUES(?,?,?,?,?) ON CONFLICT(chat,id) DO NOTHING""",
                       (self.chat, intent, identity, note, stamp()))
            row = one(db, "SELECT id,identity,value,at FROM reading_memos WHERE chat=? AND id=?",
                      (self.chat, intent))
            if (row["identity"], row["value"]) != (identity, note):
                raise ValueError("同一次保存的文献标识或笔记内容已改变")
            return dict(row)

    def reading_lookup(self, value):
        doi=doi_value(value)
        with transaction(self,True) as db:
            attachments.ensure_tables(db,False)
            notes=cited(db,self.lease.sid,doi)
            files=originals(db,self.lease.sid,doi)
            versions=marks(db,self.lease.sid,doi)
            db.execute("""CREATE TABLE IF NOT EXISTS reading_log(seq INTEGER PRIMARY KEY, chat TEXT,
                       doi TEXT, at TEXT, notes INTEGER, files INTEGER)""")
            db.execute("INSERT INTO reading_log(chat,doi,at,notes,files) VALUES(?,?,?,?,?)",
                       (self.chat,doi,stamp(),len(notes),len(files)))
            return dict(doi=doi,notes=notes,files=files,marks=versions,history=history(db,self.chat))

    def reading_note(self, value, origin, identity):
        from local_public_desk import view_note
        doi=doi_value(value)
        with transaction(self) as db:
            self.jobs._chat(db,self.lease,origin)
            item=one(db,"SELECT * FROM lit_citations WHERE chat=? AND doi=? AND id=?",(origin,doi,identity))
            row=one(db,"SELECT * FROM lit_editions WHERE id=? AND doi=?",(item["edition"],doi))
            return self.original(db,row,view_note(db,origin,item),origin)

    def reading_file(self, value, origin, url, sha, edition):
        doi=doi_value(value)
        with transaction(self) as db:
            self.jobs._chat(db,self.lease,origin)
            attachments.ensure_tables(db,False)
            info,raw=attachments.original(db,(origin,doi),url,sha,edition)
            return info|{"data":verified_bytes(raw,sha)}

    def reading_mark(self, value, origin, sha, rev):
        if type(rev) is not int or rev < 1:
            raise ValueError('请选择有效的批注版本')
        doi=doi_value(value)
        with transaction(self) as db:
            self.jobs._chat(db,self.lease,origin)
            if (origin,sha) not in mark_sources(db,self.lease.sid,doi):
                raise ValueError("批注版本不属于所选论文")
            row=one(db,"SELECT digest,pdf FROM pdf_markup WHERE chat=? AND sha=? AND rev=?",(origin,sha,rev))
            return dict(pdf=verified_bytes(row["pdf"],row["digest"]),sha=row["digest"],rev=rev)
