"""Portable plain question/answer pairs, without source capabilities or job identifiers."""
from uuid import uuid4

from . import project_recovery_checks as checks, project_transfer_turns as turns
from .project import SCHEMA
from .project_recovery_checks import require
from .project_transfer_files import public_text

_UNSUPPORTED = "仅支持已完成的普通问答，不能交接复杂会话或执行状态。"


def validate(chats):
    require(isinstance(chats,list),_UNSUPPORTED)
    for row in chats:
        require(isinstance(row,dict) and row.keys()=={"title","pinned","seen","turns"},_UNSUPPORTED)
        _metadata(row)
        for turn in row["turns"]:
            require(isinstance(turn,list) and len(turn)==2,_UNSUPPORTED)
            for text in turn:
                public_text(text)
                require(text.strip(),_UNSUPPORTED)


def _metadata(row):
    title, pinned = row["title"], row["pinned"]
    require(type(pinned) is bool and (title is not None or not pinned),_UNSUPPORTED)
    if title is not None:
        public_text(title)
        require(title==title.strip() and 1<=len(title)<=160,_UNSUPPORTED)
    require(isinstance(row["turns"],list) and type(row["seen"]) is int
            and 0<=row["seen"]<=len(row["turns"]),_UNSUPPORTED)


def source_schema(db):
    # A known name with extra fields can also carry unportable state.
    allowed = {checks._ddl(s) for s in SCHEMA.split(";") if s.strip().startswith("CREATE TABLE")}
    tables = checks._tables(db,checks.CORE | checks._SIDEBAR.keys() | turns.TABLES.keys())
    for name, sql in db.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"):
        if name in checks.CORE:
            require(checks._ddl(sql) in allowed,_UNSUPPORTED)
    turns.validate(db,tables)
    return tables


def _turns(db):
    rows = db.execute("""SELECT j.chat,j.status,m.role,m.text,m.n,j.id
                         FROM jobs j LEFT JOIN messages m ON m.job=j.id ORDER BY m.n""")
    jobs = set()
    for chat,status,role,text,n,job in rows:
        require(status=="done" and role=="user" and n>0 and job not in jobs,_UNSUPPORTED)
        reply = next(rows,None)
        require(reply and reply["id"]==job and reply["role"]=="assistant",_UNSUPPORTED)
        jobs.add(job)
        yield chat,reply["n"],[text,reply["text"]]


def extract(db):
    tables = source_schema(db)
    chats = {cid:dict(title=None,pinned=False,seen=0,turns=[])
             for cid, in db.execute("SELECT id FROM chats ORDER BY rowid")}
    if "chat_metadata" in tables:
        for chat,title,pinned in db.execute("SELECT chat,title,pinned FROM chat_metadata"):
            chats[chat].update(title=title,pinned=bool(pinned))
    seen = dict(db.execute("SELECT chat,n FROM chat_seen")) if "chat_seen" in tables else {}
    for chat,n,pair in _turns(db):
        row = chats[chat]
        row["turns"].append(pair)
        if n==seen.get(chat):
            row["seen"] = len(row["turns"])
    result = list(chats.values())
    validate(result)
    return result


def _insert_chat(db, lease, row):
    chat = uuid4().hex
    db.execute("INSERT INTO chats(id,actor) VALUES(?,?)",(chat,lease.sid))
    if row["title"] is not None:
        db.execute("INSERT INTO chat_metadata VALUES(?,?,?)",(chat,row["title"],row["pinned"]))
    for index,(question,answer) in enumerate(row["turns"],1):
        job = uuid4().hex
        db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status)
                      VALUES(?,?,?,?,'imported-text','交接的历史问答','done')""",
                   (job,chat,lease.sid,lease.generation))
        db.execute("INSERT INTO messages(job,role,text) VALUES(?,'user',?)",(job,question))
        n = db.execute("INSERT INTO messages(job,role,text) VALUES(?,'assistant',?)",(job,answer)).lastrowid
        if index==row["seen"]:
            db.execute("INSERT INTO chat_seen VALUES(?,?)",(chat,n))


def rebuild(project, chats, source_id):
    """Only a newly created, unpublished project. No live workspace or profile locks."""
    lease = project.enter()
    with checks.database(project.db,lock=True) as db:
        project._bound()
        project.authorize(db,lease,"write")
        require(lease.generation==1 and not db.execute("SELECT 1 FROM chats").fetchone(),
                "只能向新建空白工程交接。")
        for name,columns in checks._SIDEBAR.items():
            db.execute(f"CREATE TABLE {name}({columns})")
        for row in chats:
            _insert_chat(db,lease,row)
        db.execute("INSERT INTO changes(event,actor,subject) VALUES('offline-transfer',?,?)",(lease.sid,source_id))
        project._bound()
        db.commit()
