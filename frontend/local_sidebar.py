"""The signed-in user's sidebar preferences, independent of project contents."""

from contextlib import contextmanager


@contextmanager
def preferences(library, write=False):
    if not library.personal_path.exists():
        if not write:
            yield None
            return
        library.personal_id()
    with library.profile_scope(None) as (profile, lease), profile.transaction(write=write) as db:
        profile.authorize(db, lease, "write" if write else "read")
        if write:
            db.execute("""CREATE TABLE IF NOT EXISTS sidebar_items(
                kind TEXT, item TEXT, position INTEGER, archived INTEGER DEFAULT 0,
                PRIMARY KEY(kind,item))""")
        yield db


def states(db):
    if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE name='sidebar_items' AND type='table'").fetchone():
        return {}
    return {(r["kind"],r["item"]): (r["position"],bool(r["archived"])) for r in db.execute("SELECT * FROM sidebar_items")}


def visible(rows, kind, prefs, archived=False):
    def state(row):
        return prefs.get((kind,row["id"]), (None,False))
    def order(row):
        position=state(row)[0]
        return (position is None,position)
    return sorted((r for r in rows if state(r)[1]==archived), key=order)


def listing(library, data, archived=False, count_visible=False):
    with preferences(library) as db:
        prefs=states(db)
    tasks=[r for r in data["tasks"] if not prefs.get(("projects",r["project"]),(None,False))[1]]
    projects=visible(data["projects"],"projects",prefs,archived)
    visible_tasks=visible(tasks,"tasks",prefs,archived)
    if count_visible:
        from collections import Counter
        counts=Counter(row["project"] for row in visible_tasks)
        projects=[r | {"count":counts[r["id"]]} for r in projects]
    return data | {"projects":projects, "tasks":visible_tasks}


def move(library, kind, item, before):
    if kind not in ("tasks","projects") or item==before:
        raise ValueError("无效的排序")
    rows=library._navigation("")[kind]
    with preferences(library,True) as db:
        ordered=visible(rows,kind,states(db))
        ids=[r["id"] for r in ordered]
        if item not in ids or before not in ids:
            raise KeyError("成员已改变")
        ids.remove(item)
        ids.insert(ids.index(before),item)
        db.executemany("""INSERT INTO sidebar_items(kind,item,position) VALUES(?,?,?)
            ON CONFLICT(kind,item) DO UPDATE SET position=excluded.position""",
            ((kind,key,pos) for pos,key in enumerate(ids)))
    return {"moved":item}


def archive(library, key, chat, archived):
    if type(archived) is not bool:
        raise ValueError("无效的归档状态")
    with library.selected(key) as (project,lease,_),project.transaction() as db:
        project.authorize(db,lease)
        if chat is None and project.path==library.personal_path:
            raise ValueError("个人任务目录不可归档")
        if chat is not None and not db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?", (chat,lease.sid)).fetchone():
            raise KeyError("找不到当前用户的会话")
    with preferences(library,True) as db:
        db.execute("""INSERT INTO sidebar_items(kind,item,archived) VALUES(?,?,?)
            ON CONFLICT(kind,item) DO UPDATE SET archived=excluded.archived""",
            ("projects" if chat is None else "tasks",key if chat is None else chat,archived))
    return {"archived":archived}
