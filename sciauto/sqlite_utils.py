"""Pure L0 SQLite Schema Introspection Helpers (`sciauto/sqlite_utils.py`).

Breaks circular imports between `turns`, `instruction_layers`, and `tool_events`.
"""
from __future__ import annotations


def table_exists(db, table: str):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()


def ensure_tables(db, write: bool, tables) -> None:
    existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = []
    for item in (tables.items() if isinstance(tables, dict) else tables):
        if isinstance(item, tuple):
            name, cols = item
            ddl = f"CREATE TABLE IF NOT EXISTS {name}{cols}"
        else:
            ddl = item
            name = ddl.split("EXISTS ", 1)[-1].split("CREATE TABLE ", 1)[-1].split("(", 1)[0].strip()
        if name not in existing:
            missing.append(ddl)
    if not missing:
        return
    if write:
        for ddl in missing:
            db.execute(ddl)
        return
    was_qo = int((db.execute("PRAGMA query_only").fetchone() or (0,))[0])
    if was_qo:
        db.execute("PRAGMA query_only = OFF")
    try:
        for ddl in missing:
            db.execute(ddl.replace("CREATE TABLE", "CREATE TEMP TABLE", 1))
    finally:
        if was_qo:
            db.execute("PRAGMA query_only = ON")
