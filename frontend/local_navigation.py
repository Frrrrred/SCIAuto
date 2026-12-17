"""Read the sidebar and search results from the current actor's project database."""
from types import SimpleNamespace
from workbench import task_state
from workbench.project import AccessDenied
from workbench.turns import history_jobs


def _title_projection(db, first_text):
    meta = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_metadata'").fetchone()
    join = "LEFT JOIN chat_metadata t ON t.chat=c.id" if meta else ""
    name, pin = ("t.title", "t.pinned") if meta else ("NULL", "0")
    title = f"COALESCE(NULLIF({name},''),substr({first_text},1,64),'未命名任务')"
    return title, join, pin


def chat_summary(db, sid, chat):
    title, join, _ = _title_projection(db, f"""(
        SELECT m.text FROM messages m JOIN {history_jobs(db)} j ON j.id=m.job
        WHERE j.chat=c.id AND m.role='user' ORDER BY m.n LIMIT 1)""")
    return db.execute(f"""SELECT c.model,c.label,{title} AS title FROM chats c {join}
                          WHERE c.id=? AND c.actor=?""", (chat, sid)).fetchone()


def tasks(db, sid, query, *, lease=None):
    title, join, pin = _title_projection(db, "first.text")
    seen = "COALESCE((SELECT n FROM chat_seen WHERE chat=c.id),0)" if meta_seen(db) else "0"
    # Aggregate once. An unfiltered sidebar needs only message numbers, not full bodies.
    match = "max(instr(lower(m.text),lower(:query)))" if query else "0"
    statement = f"""WITH summary AS (
        SELECT j.chat, min(CASE WHEN m.role='user' THEN m.n END) AS first_n,
               max(CASE WHEN m.role='assistant' THEN m.n END) AS last_n, {match} AS hit
        FROM messages m JOIN {history_jobs(db)} j ON j.id=m.job
        WHERE j.job_actor=:sid
        GROUP BY j.chat)
        SELECT c.id,c.model,c.label,{title} AS title, COALESCE({pin},0) AS pinned,
               COALESCE(r.last_n>{seen},0) AS unread
        FROM chats c {join}
        LEFT JOIN summary r ON r.chat=c.id
        LEFT JOIN messages first ON first.n=r.first_n
        WHERE c.actor=:sid AND (:query='' OR r.hit OR instr(lower({title}),lower(:query)))
        ORDER BY pinned DESC,c.rowid DESC"""
    rows = db.execute(statement, {"sid": sid, "query": query}).fetchall()
    if lease is None:
        grant = db.execute("SELECT generation FROM grants WHERE sid=?",(sid,)).fetchone()
        lease = SimpleNamespace(sid=sid,generation=grant[0] if grant else 1)
    states = task_state.by_chat(db,lease,[row["id"] for row in rows])
    return [_task_row(row,states[row["id"]]) for row in rows]


def _task_row(row,state):
    raw = state["raw"]
    active = "unknown" if raw=="unknown" else int(raw in ("queued","armed","sent"))
    return dict(row,pinned=bool(row["pinned"]),active=active,taskState=state)


def meta_seen(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chat_seen'").fetchone()


def acknowledge(project,lease,chat,turn):
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        row=db.execute(f"""SELECT m.n FROM messages m JOIN {history_jobs(db)} j ON j.id=m.job
            WHERE j.job_actor=? AND j.chat=? AND j.id=? AND m.role='assistant'""",(lease.sid,chat,turn)).fetchone()
        if row is None:
            raise AccessDenied("没有可标为已读的回复")
        db.execute("CREATE TABLE IF NOT EXISTS chat_seen(chat TEXT PRIMARY KEY REFERENCES chats(id),n INTEGER NOT NULL)")
        db.execute("INSERT INTO chat_seen VALUES(?,?) ON CONFLICT(chat) DO UPDATE SET n=max(chat_seen.n,excluded.n)",(chat,row["n"]))
        return {"seen":True}


def edit(project, lease, chat, title, pinned):
    if type(pinned) is not bool or not isinstance(title,str) or not 1 <= len(title.strip()) <= 160:
        raise ValueError("请输入 1 至 160 字的任务标题")
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        if not db.execute("SELECT 1 FROM chats WHERE actor=? AND id=?",(lease.sid,chat)).fetchone():
            raise AccessDenied("会话不属于当前操作者")
        db.execute("""CREATE TABLE IF NOT EXISTS chat_metadata(chat TEXT PRIMARY KEY REFERENCES chats(id),
                      title TEXT NOT NULL,pinned INTEGER NOT NULL CHECK(pinned IN (0,1)))""")
        db.execute("""INSERT INTO chat_metadata VALUES(?,?,?) ON CONFLICT(chat) DO UPDATE
                      SET title=excluded.title,pinned=excluded.pinned""",(chat,title.strip(),pinned))
    return {"id":chat,"title":title.strip(),"pinned":pinned}


def check_pending_versions(db, chat):
    from workbench.project import Busy
    if db.execute("SELECT 1 FROM workflow_versions WHERE chat=? AND status='pending' LIMIT 1", (chat,)).fetchone():
        raise Busy("存在尚未恢复的科研成果，请先核对并恢复原件。")


def delete_task(project, lease, chat):
    """Permanently remove an idle chat and its owned turn/metadata rows from `project.sqlite3`."""
    from workbench.project import Busy

    with project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        if not db.execute("SELECT 1 FROM chats WHERE actor=? AND id=?", (lease.sid, chat)).fetchone():
            raise AccessDenied("会话不属于当前操作者")
        active = db.execute(
            "SELECT 1 FROM jobs WHERE chat=? AND actor=? AND status IN ('queued','armed','sent','unknown')",
            (chat, lease.sid),
        ).fetchone()
        if active:
            raise Busy("会话正在运行或状态未确认，请先停止后再永久删除")
        existing_tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "workflow_versions" in existing_tables:
            check_pending_versions(db, chat)
        if "research_goals" in existing_tables and db.execute("""SELECT 1 FROM research_goals WHERE chat=?
                AND coalesce(json_extract(state,'$.status'),'unknown') NOT IN ('done','stopped','failed') LIMIT 1""",
                (chat,)).fetchone():
            raise Busy("会话仍有未结束的目标")
        if "chat_forks" in existing_tables and db.execute(
                "SELECT 1 FROM chat_forks WHERE parent=? LIMIT 1", (chat,)).fetchone():
            raise Busy("其他会话仍引用此会话的历史")
        for table in ("send_intents", "turn_skill_sources", "turn_memory_sources", "turn_tool_loads",
                      "instruction_receipts", "conversation_tool_events", "finished_research",
                      "handoff_snapshots", "handoff_publications", "turn_decisions", "research_runs",
                      "conversation_turns", "messages"):
            if table in existing_tables:
                db.execute(f"DELETE FROM {table} WHERE job IN (SELECT id FROM jobs WHERE chat=? AND actor=?)",
                           (chat, lease.sid))
        for tbl, col in (
            ("home_pending", "chat"),
            ("home_submissions", "chat"),
            ("home_goal_intents", "chat"),
            ("research_goals", "chat"),
            ("chat_routing", "chat"),
            ("chat_review_choice", "chat"),
            ("chat_instructions", "chat"),
            ("chat_metadata", "chat"),
            ("chat_seen", "chat"),
            ("fork_boundaries", "branch"),
            ("fork_jobs", "branch"),
            ("chat_forks", "branch"),
            ("chat_forks", "parent"),
            ("goal_runs", "chat"),
            ("session_plans", "chat"),
            ("session_file_changes", "chat"),
            ("tool_permission_presets", "chat"),
            ("jobs", "chat"),
        ):
            if tbl in existing_tables:
                db.execute(f"DELETE FROM {tbl} WHERE {col}=?", (chat,))
        db.execute("DELETE FROM chats WHERE actor=? AND id=?", (lease.sid, chat))
    return {"deleted": True, "id": chat}

