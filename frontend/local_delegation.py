"""Manually assigned, independent text conversations in the current project."""
import json
from uuid import UUID, uuid5

import local_subagents as profiles
import local_join
from workbench import memory_policy, turns
from workbench.project import Busy

TABLE = """CREATE TABLE IF NOT EXISTS research_assignments(
    child TEXT PRIMARY KEY REFERENCES chats(id), parent TEXT NOT NULL REFERENCES chats(id),
    profile TEXT NOT NULL, version TEXT NOT NULL, name TEXT NOT NULL, prompt TEXT NOT NULL,
    objective TEXT NOT NULL, generation INTEGER NOT NULL)"""


def create(library,key,parent,intent,profile,version,objective):
    for token in (intent,profile,version):
        profiles.token(token)
    objective=profiles.text(objective,4000).strip()
    with library.selected(key) as (project,lease,jobs), project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        source=jobs._chat(db,lease,parent)
        child=uuid5(UUID(key),"research/"+lease.sid+"/"+intent).hex
        db.execute(TABLE)
        prior=db.execute("SELECT parent,profile,version,objective,generation FROM research_assignments WHERE child=?",(child,)).fetchone()
        if prior:
            if tuple(prior)!=(parent,profile,version,objective,lease.generation):
                raise Busy("委派请求或授权已改变")
        else:
            assign(db,source,lease,child,profile,version,objective,project)
    return {"project":key,"id":child}


def assign(db,parent,lease,child,profile,version,objective,project=None):
    row=db.execute("SELECT * FROM subagent_profiles WHERE filename=? AND version=?",(profile,version)).fetchone() if turns.exists(db,"subagent_profiles") else None
    role=json.loads(row["fields"]) if row else profiles.disk_profile(project,profile,version) if project is not None else None
    if not role:
        raise Busy("子智能体配置已改变，请刷新")
    db.execute("INSERT INTO chats VALUES(?,?,?,?)",(child,lease.sid,parent["model"],parent["label"]))
    db.execute("INSERT INTO research_assignments VALUES(?,?,?,?,?,?,?,?)",
               (child,parent["id"],profile,version,role["name"],role["prompt"],objective,lease.generation))
    turns.save(db,child,parent["model"],turns.settings(db,parent["id"],parent["model"]))


def overview(db,chat):
    if not turns.exists(db,"research_assignments"):
        return {"assignment":None,"delegates":[]}
    own=db.execute("SELECT parent,name,objective,version FROM research_assignments WHERE child=?",(chat,)).fetchone()
    return {"assignment":dict(own) if own else None,"delegates":local_join.children(db,chat)}


def with_role(project,lease,jobs,chat,prompt,*,memory_sources=None):
    with project.transaction() as db:
        project.authorize(db,lease)
        jobs._chat(db,lease,chat)
        joined=local_join.latest(db,chat,lease)
        if (joined and joined["status"]=="done" and memory_policy.collect_replay(
                db,lease,[s["job"] for s in joined["sources"]],memory_sources)):
            prompt=prompt+"\n\n【已汇合的子任务终稿】\n"+joined["summary"]
        if turns.exists(db,"research_assignments"):
            role=db.execute("SELECT name,prompt,objective FROM research_assignments WHERE child=?",(chat,)).fetchone()
            if role:
                return f"【委派角色 {role['name']}】\n{role['prompt']}\n\n【研究任务】\n{role['objective']}\n\n{prompt}"
    return prompt
