"""Strict projection boundary for acknowledged desktop text turns. No execution state leaves."""
import re

from sciauto.json_codec import strict_loads
from sciauto.catalog import EFFORT_LEVELS
from . import project_recovery_checks as checks
from .project_recovery_checks import require

_UNSUPPORTED = "仅可转交已确认的普通问答，附件、工具操作或复杂会话不可移交。"
_SOURCES = "job TEXT PRIMARY KEY REFERENCES jobs(id), sources TEXT NOT NULL"
_EMPTY = {
    "turn_pending": "job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, intent TEXT NOT NULL",
    "turn_memory_sources": _SOURCES,
    "turn_skill_sources": _SOURCES,
    "instruction_receipts": _SOURCES,
    "conversation_tool_events": (
        "seq INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id), callId TEXT NOT NULL,"
        "tool TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,"
        "terminal INTEGER NOT NULL, UNIQUE(job,callId,terminal)"),
    "tool_timings": "job TEXT, callId TEXT, started REAL, finished REAL, PRIMARY KEY(job,callId)",
}
TABLES = {
    **_EMPTY,
    "chat_routing": "chat TEXT PRIMARY KEY REFERENCES chats(id),stage TEXT NOT NULL",
    "chat_options": "chat TEXT PRIMARY KEY,model TEXT,options TEXT",
    "context_generations": "chat TEXT,actor TEXT,generation INTEGER,seq INTEGER NOT NULL,PRIMARY KEY(chat,actor,generation)",
    "chat_review_choice": "chat TEXT PRIMARY KEY REFERENCES chats(id),policy TEXT NOT NULL",
    "send_intents": "key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, job TEXT UNIQUE NOT NULL REFERENCES jobs(id)",
    "conversation_turns": ("job TEXT PRIMARY KEY REFERENCES jobs(id), draft TEXT, files TEXT, started INTEGER,"
                           "finished INTEGER, blocks TEXT, result TEXT"),
    "turn_tool_loads": "job TEXT PRIMARY KEY REFERENCES jobs(id),schemas TEXT NOT NULL",
}


def _decode(value):
    require(isinstance(value,str),_UNSUPPORTED)
    try:
        return strict_loads(value)
    except ValueError:
        raise ValueError(_UNSUPPORTED) from None


def _plain(row):
    require(type(row["started"]) is int and type(row["finished"]) is int
            and 0<row["started"]<=row["finished"],_UNSUPPORTED)
    require(_decode(row["files"])==[] and _decode(row["result"]) is None,_UNSUPPORTED)
    # Only publish the visible question. Never substitute a prompt expanded with hidden context.
    require(row["draft"]==row["question"],_UNSUPPORTED)
    blocks = _decode(row["blocks"])
    require(isinstance(blocks,list) and blocks,_UNSUPPORTED)
    require("\n\n".join(_text(block) for block in blocks)==row["answer"],_UNSUPPORTED)


def _text(block):
    require(isinstance(block,dict) and block.keys()=={"type","text"} and block["type"]=="text"
            and isinstance(block["text"],str),_UNSUPPORTED)
    return block["text"]


def _offers(value):
    # Tools offered to the model are not calls. Any actual tool event or tool block is refused.
    data = _decode(value)
    require(isinstance(data,dict) and data.keys()=={"names","schemaTokens"},_UNSUPPORTED)
    require(type(data["schemaTokens"]) is int and data["schemaTokens"]>=0,_UNSUPPORTED)
    require(isinstance(data["names"],list) and all(isinstance(n,str) for n in data["names"]),_UNSUPPORTED)


def _turns(db):
    rows = db.execute("""SELECT t.*,u.text AS question,a.text AS answer FROM conversation_turns t
                         LEFT JOIN messages u ON u.job=t.job AND u.role='user'
                         LEFT JOIN messages a ON a.job=t.job AND a.role='assistant'""")
    for row in rows:
        _plain(row)


def _submission(db, tables):
    if "send_intents" in tables:
        for key,fingerprint in db.execute("SELECT key,fingerprint FROM send_intents"):
            require(isinstance(key,str) and re.fullmatch("[0-9a-f]{32}",key),_UNSUPPORTED)
            require(isinstance(fingerprint,str) and re.fullmatch("[0-9a-f]{64}",fingerprint),_UNSUPPORTED)
    for table in ("send_intents","turn_tool_loads"):
        if table not in tables or not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            continue
        require("conversation_turns" in tables,_UNSUPPORTED)
        orphan = db.execute(f"SELECT job FROM {table} EXCEPT SELECT job FROM conversation_turns LIMIT 1")
        require(orphan.fetchone() is None,_UNSUPPORTED)


def _scope(db, tables):
    if "context_generations" in tables:
        invalid = db.execute("""SELECT 1 FROM context_generations x
            LEFT JOIN chats c ON c.id=x.chat AND c.actor=x.actor
            LEFT JOIN grants g ON g.sid=x.actor AND g.generation=x.generation
            WHERE c.id IS NULL OR g.sid IS NULL OR typeof(x.seq)!='integer' OR x.seq<1 LIMIT 1""")
        require(invalid.fetchone() is None,_UNSUPPORTED)
    if "chat_options" in tables:
        rows = db.execute("""SELECT o.options,c.id FROM chat_options o
                             LEFT JOIN chats c ON c.id=o.chat AND c.model=o.model""")
        for options,chat in rows:
            data = _decode(options)
            require(chat and isinstance(data,dict) and data.keys()=={"mode","effort"},_UNSUPPORTED)
            require(data["mode"] in ("quick","solo") and data["effort"] in ("default",*EFFORT_LEVELS),_UNSUPPORTED)


def _local_settings(db, tables):
    if "chat_routing" in tables:
        for stage, in db.execute("SELECT stage FROM chat_routing"):
            require(stage in ("locked","balanced"),_UNSUPPORTED)
    if "chat_review_choice" in tables:
        for policy, in db.execute("SELECT policy FROM chat_review_choice"):
            require(_decode(policy)=={"mode":"auto"},_UNSUPPORTED)
    if "turn_tool_loads" in tables:
        for schemas, in db.execute("SELECT schemas FROM turn_tool_loads"):
            _offers(schemas)


def validate(db, tables):
    for table in tables & TABLES.keys():
        sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()[0]
        require(checks._ddl(sql)==checks._ddl(f"CREATE TABLE {table}({TABLES[table]})"),_UNSUPPORTED)
        if table in _EMPTY:
            require(not db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone(),_UNSUPPORTED)
    _submission(db,tables)
    _scope(db,tables)
    _local_settings(db,tables)
    if "conversation_turns" in tables:
        _turns(db)
