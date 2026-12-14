"""Durable collection of immutable child conversation results in one parent project."""
import json
from workbench import turns
from workbench.project import AccessDenied, Busy

TABLE="""CREATE TABLE IF NOT EXISTS research_joins(
    parent TEXT REFERENCES chats(id), intent TEXT, actor TEXT, generation INTEGER, targets TEXT,
    completed INTEGER NOT NULL DEFAULT 0, parts TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL,
    PRIMARY KEY(parent,intent))"""
LIMIT=48000


def children(db,parent):
    if not turns.exists(db,"research_assignments"):return []
    rows=db.execute("""SELECT a.child AS id,a.name,a.objective,a.version,a.generation,j.id AS job,j.status
        FROM research_assignments a LEFT JOIN jobs j ON j.id=(
            SELECT id FROM jobs WHERE chat=a.child ORDER BY rowid DESC LIMIT 1)
        WHERE a.parent=? ORDER BY a.rowid""",(parent,))
    return [dict(row) for row in rows]


def view(row):
    parts=json.loads(row["parts"])
    targets=json.loads(row["targets"])
    return {"intent":row["intent"],"completed":row["completed"],"total":len(targets),"sources":targets,
            "status":row["status"],"summary":"\n\n".join(parts) if row["status"]=="done" else ""}


def latest(db,parent,lease):
    if turns.exists(db,"research_joins"):
        row=db.execute("""SELECT * FROM research_joins WHERE parent=? AND actor=? AND generation=?
                          ORDER BY rowid DESC LIMIT 1""",(parent,lease.sid,lease.generation)).fetchone()
        if row:return view(row)


def row_for(db,parent,intent,lease):
    row=db.execute("SELECT * FROM research_joins WHERE parent=? AND intent=?",(parent,intent)).fetchone()
    if row and (row["actor"],row["generation"])!=(lease.sid,lease.generation):
        raise AccessDenied("汇合授权代次已改变")
    return row


def validate_targets(db,parent,lease,targets):
    rows=children(db,parent)
    if not 1<=len(rows)<=32 or len(rows)!=len(targets):raise Busy("请核对全部子任务")
    if any(row["status"]!="done" or row["generation"]!=lease.generation for row in rows):
        raise Busy("所有子任务都须在当前授权下完成")
    if targets!=[{"child":r["id"],"job":r["job"]} for r in rows]:
        raise Busy("子任务或结果已更新，请刷新")


def start(project,lease,jobs,parent,intent,targets):
    if not isinstance(targets,list):raise ValueError("汇合需要子任务清单")
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        jobs._chat(db,lease,parent)
        db.execute(TABLE)
        row=row_for(db,parent,intent,lease)
        if row:
            if json.loads(row["targets"])!=targets:raise Busy("同一汇合意图的子任务不同")
            return view(row)
        active=latest(db,parent,lease)
        if active and active["status"]=="pending":raise Busy("请先继续或取消当前汇合")
        validate_targets(db,parent,lease,targets)
        db.execute("INSERT INTO research_joins(parent,intent,actor,generation,targets,status) VALUES(?,?,?,?,?,'pending')",
                   (parent,intent,lease.sid,lease.generation,json.dumps(targets)))
        return view(row_for(db,parent,intent,lease))


def child_result(db,parent,target,actor):
    result=db.execute("""SELECT a.name,m.text FROM research_assignments a
        JOIN jobs j ON j.chat=a.child AND j.actor=? AND j.status='done'
        JOIN messages m ON m.job=j.id AND m.role='assistant'
        WHERE a.parent=? AND a.child=? AND j.id=?""",(actor,parent,target["child"],target["job"])).fetchone()
    if not result:raise Busy("指定子任务的终稿不可读")
    text=result["text"] or tool_text(db,target["job"])
    if not text:raise Busy("子任务未交付终稿")
    return f"【{result['name']} · {target['job']}】\n{text}"


def tool_text(db,job):
    if turns.exists(db,"conversation_turns"):
        entry=db.execute("SELECT result FROM conversation_turns WHERE job=?",(job,)).fetchone()
        if entry:
            tool=json.loads(entry[0] or "null")
            if isinstance(tool,dict):return tool["content"]


def advance(project,lease,jobs,parent,intent,offset,cancel=False):
    if type(offset) is not int or offset<0:raise ValueError("汇合位置无效")
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        jobs._chat(db,lease,parent)
        if not turns.exists(db,"research_joins"):raise KeyError(intent)
        row=row_for(db,parent,intent,lease)
        if not row:raise KeyError(intent)
        if row["status"]!="pending" or offset<row["completed"]:return view(row)
        if offset!=row["completed"]:raise Busy("汇合位置不同，请刷新")
        if cancel:
            db.execute("UPDATE research_joins SET status='cancelled' WHERE parent=? AND intent=?",(parent,intent))
        else:
            step(db,row,lease,parent,intent,offset)
        return view(row_for(db,parent,intent,lease))


def step(db,row,lease,parent,intent,offset):
    targets=json.loads(row["targets"])
    parts=json.loads(row["parts"])+[child_result(db,parent,targets[offset],lease.sid)]
    if sum(len(part.encode()) for part in parts)>LIMIT:raise ValueError("子任务终稿超过汇合容量")
    status="done" if len(parts)==len(targets) else "pending"
    db.execute("UPDATE research_joins SET parts=?,completed=?,status=? WHERE parent=? AND intent=?",
               (json.dumps(parts,ensure_ascii=False),len(parts),status,parent,intent))
