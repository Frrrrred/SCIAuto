"""Centralized Versioned SQLite Schema Migrations (`workbench/infra/sqlite_migrations.py`).

Replaces scattered inline `CREATE TABLE IF NOT EXISTS` statements across tool & turn handlers
with a deterministic, idempotent migration table (`schema_migrations`).
"""
from __future__ import annotations

import sqlite3
import time

MIGRATIONS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (
        1,
        "core_artifacts_and_manuscripts",
        (
            """CREATE TABLE IF NOT EXISTS research_notebooks(
                job TEXT, name TEXT, content TEXT NOT NULL, PRIMARY KEY(job, name)
            )""",
            """CREATE TABLE IF NOT EXISTS session_file_changes(
                id TEXT PRIMARY KEY, chat TEXT NOT NULL, actor TEXT NOT NULL, generation INTEGER NOT NULL,
                path TEXT NOT NULL, filekey TEXT NOT NULL, before BLOB NOT NULL, after BLOB NOT NULL,
                oldsha TEXT NOT NULL, newsha TEXT NOT NULL, status TEXT NOT NULL
            )""",
            """CREATE TABLE IF NOT EXISTS manuscripts(
                chat TEXT, kind TEXT, rev INTEGER, source TEXT NOT NULL, PRIMARY KEY(chat, kind, rev)
            )""",
            """CREATE TABLE IF NOT EXISTS manuscript_builds(
                chat TEXT, kind TEXT, rev INTEGER, result TEXT NOT NULL, PRIMARY KEY(chat, kind, rev)
            )""",
            """CREATE TABLE IF NOT EXISTS research_assignments(
                child TEXT PRIMARY KEY, parent TEXT NOT NULL, profile TEXT NOT NULL, version TEXT NOT NULL,
                name TEXT NOT NULL, prompt TEXT NOT NULL, objective TEXT NOT NULL, generation INTEGER NOT NULL
            )""",
        ),
    ),
    (
        2,
        "r21_attention_context_timeline_and_side_threads",
        (
            """CREATE TABLE IF NOT EXISTS attention_items(
                id TEXT PRIMARY KEY, chat TEXT NOT NULL, kind TEXT NOT NULL, severity TEXT NOT NULL,
                title TEXT NOT NULL, summary TEXT NOT NULL, target_surface TEXT NOT NULL,
                anchor_selector TEXT NOT NULL, payload_json TEXT NOT NULL, status TEXT NOT NULL,
                created_ms INTEGER NOT NULL, resolved_ms INTEGER
            )""",
            """CREATE INDEX IF NOT EXISTS idx_attention_chat_status ON attention_items(chat, status)""",
            """CREATE TABLE IF NOT EXISTS context_timeline(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, chat TEXT NOT NULL, job TEXT NOT NULL,
                step INTEGER NOT NULL, model TEXT NOT NULL, input_tokens INTEGER NOT NULL,
                cached_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, reasoning_tokens INTEGER NOT NULL,
                utilization_pct REAL NOT NULL, event_kind TEXT NOT NULL, breakdown_json TEXT NOT NULL,
                ts_ms INTEGER NOT NULL
            )""",
            """CREATE INDEX IF NOT EXISTS idx_ctx_timeline_chat ON context_timeline(chat, seq)""",
            """CREATE TABLE IF NOT EXISTS side_threads(
                id TEXT PRIMARY KEY, chat TEXT NOT NULL, anchor_path TEXT NOT NULL, anchor_sha256 TEXT NOT NULL,
                anchor_lines TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
                promoted INTEGER NOT NULL DEFAULT 0, created_ms INTEGER NOT NULL
            )""",
            """CREATE INDEX IF NOT EXISTS idx_side_threads_chat ON side_threads(chat, created_ms)""",
        ),
    ),
)


def ensure_project_schema(db: sqlite3.Connection) -> int:
    """Apply any pending project SQLite migrations idempotently and return the active schema version."""
    was_qo = int((db.execute("PRAGMA query_only").fetchone() or (0,))[0])
    if was_qo:
        return current_schema_version(db)
    db.execute(
        """CREATE TABLE IF NOT EXISTS schema_migrations(
            version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_ms INTEGER NOT NULL
        )"""
    )
    applied = {int(r[0]) for r in db.execute("SELECT version FROM schema_migrations")}
    now_ms = int(time.time() * 1000)
    latest = max(applied) if applied else 0
    for ver, name, statements in MIGRATIONS:
        if ver in applied:
            continue
        for sql in statements:
            db.execute(sql)
        db.execute("INSERT OR IGNORE INTO schema_migrations(version, name, applied_ms) VALUES(?, ?, ?)", (ver, name, now_ms))
        latest = max(latest, ver)
    return latest


def current_schema_version(db: sqlite3.Connection) -> int:
    row = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
    if not row:
        return 0
    ver = db.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()
    return int(ver[0] or 0)
