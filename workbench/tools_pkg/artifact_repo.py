"""Turn Artifact Repository (`workbench/tools_pkg/artifact_repo.py`).

Extracted from `workbench/agent_tools.py` and backed by `workbench/infra/sqlite_migrations.py`.
"""
from __future__ import annotations

import base64
import json
from uuid import NAMESPACE_URL, uuid5

from workbench import figure_store
from workbench.infra import sqlite_migrations


def save_turn_artifacts(
    db,
    chat_id,
    job_id,
    lease,
    *,
    figures=(),
    notebooks=None,
    file_changes=(),
    manuscripts=(),
    delegations=(),
) -> None:
    sqlite_migrations.ensure_project_schema(db)
    for fig in figures:
        figure_store.insert(db, *fig, reuse=True)
    if notebooks:
        db.executemany(
            "INSERT OR REPLACE INTO research_notebooks VALUES(?,?,?)",
            [(job_id, name, content) for name, content in notebooks.items()],
        )
    if file_changes and chat_id and lease is not None:
        for ch in file_changes:
            before_blob = base64.b64decode(ch["before_b64"]) if "before_b64" in ch else ch["before"]
            after_blob = base64.b64decode(ch["after_b64"]) if "after_b64" in ch else ch["after"]
            db.execute(
                "INSERT OR REPLACE INTO session_file_changes VALUES(?,?,?,?,?,?,?,?,?,?,'done')",
                (
                    ch["id"],
                    chat_id,
                    lease.sid,
                    lease.generation,
                    ch["path"],
                    ch["filekey"],
                    before_blob,
                    after_blob,
                    ch["oldsha"],
                    ch["newsha"],
                ),
            )
    if manuscripts and chat_id:
        from workbench.manuscript_snapshot import store
        for ms in manuscripts:
            row = db.execute("SELECT COALESCE(MAX(rev), 0) FROM manuscripts WHERE chat=? AND kind=?", (chat_id, ms["kind"])).fetchone()
            rev = (row[0] if row else 0) + 1
            db.execute("INSERT INTO manuscripts VALUES(?,?,?,?)", (chat_id, ms["kind"], rev, ms["source"]))
            store(db, chat_id, ms["kind"], rev, ms.get("package"))
            db.execute(
                "INSERT OR REPLACE INTO manuscript_builds VALUES(?,?,?,?)",
                (chat_id, ms["kind"], rev, json.dumps(ms["result"], ensure_ascii=False)),
            )
    if delegations and chat_id and lease is not None:
        parent_row = db.execute("SELECT model, label FROM chats WHERE id=?", (chat_id,)).fetchone()
        if parent_row:
            for item in delegations:
                child = item["child"]
                used_model = item.get("model") or parent_row["model"]
                used_label = item.get("modelLabel") or (parent_row["label"] if used_model == parent_row["model"] else used_model)
                db.execute(
                    "INSERT OR IGNORE INTO chats VALUES(?,?,?,?)",
                    (child, lease.sid, used_model, used_label),
                )
                db.execute(
                    "INSERT OR IGNORE INTO research_assignments VALUES(?,?,?,?,?,?,?,?)",
                    (
                        child,
                        chat_id,
                        "agent-auto",
                        child[:16],
                        item["role"],
                        item["prompt"],
                        item["objective"],
                        lease.generation,
                    ),
                )
                child_job = uuid5(NAMESPACE_URL, f"{job_id}/delegate-job/{child}").hex
                db.execute(
                    "INSERT OR IGNORE INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth) "
                    "VALUES(?,?,?,?,?,?,'done',0,0)",
                    (child_job, child, lease.sid, lease.generation, used_model, used_label),
                )
                if not db.execute("SELECT 1 FROM messages WHERE job=?", (child_job,)).fetchone():
                    db.executemany(
                        "INSERT INTO messages(job,role,text) VALUES(?,?,?)",
                        [(child_job, "user", item["objective"]), (child_job, "assistant", item["summary"])],
                    )
