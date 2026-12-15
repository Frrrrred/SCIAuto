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


def _scope(kind, project):
    return f"tasks:{project}" if kind == "tasks" and project else kind


def is_clone(db):
    # Clone receipts are local to a project. Read only the operation tag,
    # never the source path or the rest of the migration proof.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_receipt'").fetchone():
        return False
    return bool(db.execute("""SELECT 1 FROM migration_receipt
        WHERE CASE WHEN json_valid(proof) THEN json_extract(proof,'$[0]') END='clone' LIMIT 1""").fetchone())


def visible(rows, kind, prefs, archived=False, *, project=None, clones=()):
    def state(row):
        owner = project or row.get("project")
        key = (_scope(kind,owner),row["id"])
        if key not in prefs and owner not in clones:
            key = (kind,row["id"])
        return prefs.get(key,(None,False))
    def order(row):
        position=state(row)[0]
        return (position is None,position)
    return sorted((r for r in rows if state(r)[1]==archived), key=order)


def listing(library, data, archived=False, count_visible=False):
    with preferences(library) as db:
        prefs=states(db)
    tasks=[r for r in data["tasks"] if not prefs.get(("projects",r["project"]),(None,False))[1]]
    projects=visible(data["projects"],"projects",prefs,archived)
    visible_tasks=visible(tasks,"tasks",prefs,archived,clones=data.pop("_clones",()))
    if count_visible:
        from collections import Counter
        counts=Counter(row["project"] for row in visible_tasks)
        projects=[r | {"count":counts[r["id"]]} for r in projects]
    return data | {"projects":projects, "tasks":visible_tasks}


def _sort_project(rows, item, before, project, before_project):
    if project is None and before_project is None:
        # An older client supplies only chat IDs. Resolve against all
        # accessible rows, even when one copy happens to be archived.
        owners = [r["project"] for r in rows if r["id"] in (item,before)]
        if len(owners) != 2 or owners[0] != owners[1]:
            raise ValueError("无法确定会话所属工程，请刷新后重试")
        return owners[0]
    if not isinstance(project,str) or not project or project != before_project:
        raise ValueError("只能在同一工程内排序会话")
    return project


def move(library, kind, item, before, project=None, before_project=None):
    if kind not in ("tasks","projects") or item==before:
        raise ValueError("无效的排序")
    navigation=library._navigation("")
    rows=navigation[kind]
    if kind == "tasks":
        project = _sort_project(rows,item,before,project,before_project)
        rows = [row for row in rows if row["project"] == project]
    with preferences(library,True) as db:
        prefs = states(db)
        if kind == "tasks" and prefs.get(("projects",project),(None,False))[1]:
            raise KeyError("工程已归档")
        ordered=visible(rows,kind,prefs,clones=navigation.get("_clones",()))
        ids=[r["id"] for r in ordered]
        if item not in ids or before not in ids:
            raise KeyError("成员已改变")
        ids.remove(item)
        ids.insert(ids.index(before),item)
        db.executemany("""INSERT INTO sidebar_items(kind,item,position) VALUES(?,?,?)
            ON CONFLICT(kind,item) DO UPDATE SET position=excluded.position""",
            ((_scope(kind,project),key,pos) for pos,key in enumerate(ids)))
    return {"moved":item}


def archive(library, key, chat, archived):
    if type(archived) is not bool:
        raise ValueError("无效的归档状态")
    with library.selected(key) as (project,lease,_),project.transaction() as db:
        project.authorize(db,lease)
        owner = project.id
        if chat is None and project.path==library.personal_path:
            raise ValueError("个人任务目录不可归档")
        if chat is not None and not db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?", (chat,lease.sid)).fetchone():
            raise KeyError("找不到当前用户的会话")
        legacy = chat is not None and not is_clone(db)
    with preferences(library,True) as db:
        kind, item = ("projects",owner) if chat is None else ("tasks",chat)
        old = legacy and db.execute("SELECT position FROM sidebar_items WHERE kind='tasks' AND item=?",(item,)).fetchone()
        position = old[0] if old else None
        db.execute("""INSERT INTO sidebar_items(kind,item,position,archived) VALUES(?,?,?,?)
            ON CONFLICT(kind,item) DO UPDATE SET archived=excluded.archived""",
            (_scope(kind,owner),item,position,archived))
    return {"archived":archived}
