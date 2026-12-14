"""Version-pinned physical PDF blocks from the current user's project library."""
import json
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from local_paper_shelf import transaction as shelf_transaction
from local_public_library import dump, identity, one
from local_research import b64, engine
from workbench import research_engine

DRIVER = Path(research_engine.__file__).with_name("pdf_blocks_driver.py")
RECIPE = identity(research_engine.OCR, sha256(DRIVER.read_bytes()).hexdigest())
SCHEMA = {
    "review_pages": "(id TEXT,sha TEXT,page INTEGER,recipe TEXT,blocks TEXT,PRIMARY KEY(id,sha,page,recipe))",
    "review_revisions": "(chat TEXT,rev INTEGER,request TEXT,rows TEXT,action TEXT,at TEXT,PRIMARY KEY(chat,rev))",
}
VISIBLE = """ FROM paper_files f JOIN paper_versions v ON v.id=f.id
    WHERE EXISTS (SELECT 1 FROM paper_members m JOIN chats t ON t.id=m.chat
                  WHERE m.id=f.id AND t.actor=?)"""


@contextmanager
def transaction(desk, write=False):
    from workbench import turns
    with shelf_transaction(desk, write) as db:
        turns.ensure_tables(db, write, SCHEMA)
        yield db


def books(db, sid):
    query = "SELECT f.id,f.sha,f.pages,v.metadata,f.receipt" + VISIBLE + " ORDER BY f.id"
    return [dict(key=key, sha=sha, pages=pages, title=json.loads(meta)["title"],
                 source=json.loads(receipt)["url"]) for key, sha, pages, meta, receipt in db.execute(query, (sid,))]


def original(db, desk, key, page):
    row = one(db, "SELECT f.*" + VISIBLE + " AND f.id=?", (desk.lease.sid, key))
    if type(page) is not int or not 1 <= page <= row["pages"]:
        raise ValueError("PDF 页码超出范围")
    if sha256(row["data"]).hexdigest() != row["sha"]:
        raise ValueError("出版 PDF 摘要不符")
    return row


def cached(db, key, sha, page, recipe):
    row = db.execute("SELECT blocks FROM review_pages WHERE id=? AND sha=? AND page=? AND recipe=?",
                     (key, sha, page, recipe)).fetchone()
    return json.loads(row[0]) if row else None


def numbered(key, sha, page, recipe, blocks):
    return [block | dict(number=n, anchor=identity(key, sha, page, recipe, n, block))
            for n, block in enumerate(blocks, 1)]


def page_blocks(desk, key, page):
    with transaction(desk) as db:
        row = original(db, desk, key, page)
        sha = row["sha"]
        blocks = cached(db, key, sha, page, RECIPE)
    if blocks is None:
        desk.project.check(desk.lease, "write")
        extracted = engine("blocks", dict(data=b64(row["data"]), page=page))["blocks"]
        with transaction(desk, True) as db:
            if original(db, desk, key, page)["sha"] != sha:
                raise ValueError("索引期间出版 PDF 已变化")
            db.execute("INSERT OR IGNORE INTO review_pages VALUES(?,?,?,?,?)", (key, sha, page, RECIPE, dump(extracted)))
            blocks = cached(db, key, sha, page, RECIPE)
    return dict(key=key, sha=sha, page=page, blocks=numbered(key, sha, page, RECIPE, blocks))


def resolve(db, desk, key, page, recipe, anchor):
    row = original(db, desk, key, page)
    blocks = cached(db, key, row["sha"], page, recipe) or []
    for block in numbered(key, row["sha"], page, recipe, blocks):
        if block["anchor"] == anchor:
            return row, block
    raise ValueError("出版版本或文字块与引文不符")
