"""Storage shared by the vector editor and figures produced in a conversation."""
from uuid import uuid4

TABLE = """CREATE TABLE IF NOT EXISTS vector_images(
 id TEXT PRIMARY KEY, prompt TEXT NOT NULL, version TEXT NOT NULL, svg TEXT NOT NULL)"""


def insert(db, key, caption, svg, *, reuse=False):
    db.execute(TABLE)
    if db.execute("SELECT 1 FROM vector_images WHERE id=?", (key,)).fetchone():
        if reuse:
            return
        raise ValueError("图件标识已被占用")
    db.execute("INSERT INTO vector_images VALUES(?,?,?,?)", (key, caption, uuid4().hex, svg))
