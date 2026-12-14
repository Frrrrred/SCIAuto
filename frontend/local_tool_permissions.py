"""Desktop permission decisions and the grant bound to a single goal tool call."""
from contextlib import contextmanager
from workbench import tool_permissions as permissions
import local_goal_store as store


PRESET_SCHEMA = permissions.PRESET_SCHEMA


def effective_preset(tools: dict, policies: dict, *, sandbox_only=False) -> str:
    from workbench import agent_tools, interactive_controls

    agent_tools.ensure_registered()
    known_tools = sorted(tools.keys()) if tools else sorted(set(permissions.TOOLS.keys()) | set(agent_tools.LABELS.keys()))
    actual = {t: str((policies.get(t) or {}).get("mode") or "project") for t in known_tools}
    if all(mode == "project" for mode in actual.values()):
        return "inherit"
    for preset_name in interactive_controls.PERMISSION_PRESETS:
        if preset_name == "sandbox_auto" and not sandbox_only:
            continue
        if actual == interactive_controls.preset_tool_modes(preset_name, known_tools):
            return preset_name
    return "custom"


def snapshot(db,who):
    import hashlib,json
    result=permissions.listing(db,who)
    result["sandboxOnly"] = permissions.sandbox_required(db, who)
    if result["sandboxOnly"]:
        from workbench.tool_capabilities import SANDBOX_AUTO
        for name in result["tools"].keys() - SANDBOX_AUTO:
            result["policies"][name] = {"mode": "deny", "revision": result["policies"].get(name, {}).get("revision", 0)}
    elif permissions.recorded_preset(db, who) is None:
        for name in result["policies"]:
            result["policies"][name] = permissions.policy(db, who, name)
    result["preset"]=effective_preset(result.get("tools") or {}, result.get("policies") or {}, sandbox_only=result["sandboxOnly"])
    serial=0
    if permissions.exists(db,"tool_permission_versions"):
        row=db.execute("SELECT revision FROM tool_permission_versions WHERE chat=? AND actor=? AND generation=?",who).fetchone()
        if row: serial=row[0]
    raw=json.dumps([serial,result["preset"],result["sandboxOnly"],result["policies"]],sort_keys=True)
    result["policyVersion"]=hashlib.sha256(raw.encode()).hexdigest()
    return result


def history(db,chat,lease,goals):
    scope=permissions.scope(chat,lease)
    result=snapshot(db,scope)
    calls=result["calls"]
    if not calls:
        return result
    jobs=tuple({row["job"] for row in calls})
    marks=",".join("?" for _ in jobs)
    models={g["id"]:g["model"] for g in goals}
    models.update(db.execute(
        f"SELECT id,model FROM jobs WHERE chat=? AND actor=? AND generation=? AND id IN ({marks})",
        (*scope,*jobs)))
    for row in calls:
        row["model"]=models.get(row["job"])
    return result


def change(library,key,chat,operation,*args):
    with library.selected(key) as (project,lease,jobs),project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        jobs._chat(db,lease,chat)
        who=permissions.scope(chat,lease)
        operation(db,who,*args)
        return snapshot(db,who)


def set_policy(library,key,chat,tool,mode,revision):
    return change(library,key,chat,permissions.set_policy,tool,mode,revision)


def apply_preset(library, key, chat, preset: str, expected=None):
    """Apply macro permission preset (`ask`, `auto_edit`, `sandbox_auto`) across session tools."""
    from workbench import agent_tools, interactive_controls

    agent_tools.ensure_registered()
    known_tools = sorted(set(permissions.TOOLS.keys()) | set(agent_tools.LABELS.keys()))
    mode_map = interactive_controls.preset_tool_modes(preset, known_tools)
    with library.selected(key) as (project, lease, jobs), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        jobs._chat(db, lease, chat)
        who = permissions.scope(chat, lease)
        permissions.schema(db)
        if expected is not None and expected != snapshot(db,who)["policyVersion"]:
            raise permissions.PolicyRevisionConflict("工具策略已由其他窗口更新")
        db.execute("CREATE TABLE IF NOT EXISTS tool_permission_versions(chat TEXT,actor TEXT,generation INTEGER,revision INTEGER,PRIMARY KEY(chat,actor,generation))")
        db.execute("INSERT INTO tool_permission_versions VALUES(?,?,?,1) ON CONFLICT(chat,actor,generation) DO UPDATE SET revision=revision+1",who)
        db.execute(PRESET_SCHEMA)
        db.execute("INSERT OR REPLACE INTO tool_permission_presets VALUES(?,?,?,?)", (*who, preset))
        for tool_name, target_mode in mode_map.items():
            cur = permissions.stored_policy(db, who, tool_name)
            if cur["mode"] != target_mode:
                permissions.set_policy(db, who, tool_name, target_mode, cur["revision"])
        return snapshot(db,who)


def answer(library,key,chat,request_id,decision,revision):
    return change(library,key,chat,permissions.answer,request_id,decision,revision)


def declined(state,step,reason):
    state["pending"]=[]
    state["toolInflight"]=None
    state["status"]="blocked"
    store.event(state,"工具未获准",{"id":step["id"],"tool":step["tool"],"reason":reason})


def action_identity(state, step):
    attempt = state.get("attempts", {}).get(step["id"], 0)
    return f"{step['id']}/{attempt}" if attempt else step["id"]


def proposed(db,run,state,step):
    who=permissions.scope(run.chat,run.lease)
    args=step.get("args", None)
    if args is None: args= {"files":[i["path"] for i in state["inputs"]]}
    return permissions.request(db,who,run.identity,action_identity(state,step),step["tool"],args)


def admit(db,run,state,step,*,defer_start=False):
    who=permissions.scope(run.chat,run.lease)
    args=step.get("args") or {"files":[i["path"] for i in state["inputs"]]}
    pref=permissions.policy(db,who,step["tool"])
    proj_root=getattr(run.project,"path",None)
    proj_db=getattr(run.project,"db",None)
    cascade=permissions.evaluate_permission_cascade(
        workspace_path=proj_root,
        tool_name=step["tool"],
        args=args,
        active_run_ids=permissions.session_run_ids(db,run.chat,run.lease,run.identity),
        static_mode=pref["mode"],
    )
    row=proposed(db,run,state,step)
    if cascade["decision"]=="deny":
        if row["status"]!="denied":
            new_rev=int(row["revision"])+1
            db.execute("UPDATE tool_requests SET status='denied',revision=? WHERE id=?",(new_rev,row["id"]))
            permissions._patch_request_row(proj_db or db,str(row["id"]),status="denied",revision=new_rev)
        declined(state,step,cascade["reason"])
        return "halt",None
    if cascade["decision"]=="ask" and row["status"]=="allowed" and int(row["revision"])==0:
        db.execute("UPDATE tool_requests SET status='pending',revision=1 WHERE id=?",(row["id"],))
        permissions._patch_request_row(proj_db or db,str(row["id"]),status="pending",revision=1)
        row=permissions.get(db,who,row["id"])
    elif cascade["decision"]=="allow" and cascade["tier"]=="OWNERSHIP_ALLOW" and row["status"]=="pending":
        row=permissions.answer(db,who,row["id"],"allow",row["revision"])
    if row["status"]=="pending":
        return "await",None
    if row["status"]!="allowed":
        declined(state,step,"本次工具请求"+{"denied":"已拒绝","expired":"已超时","revoked":"已撤回"}.get(row["status"],"不能重复执行"))
        return "halt",None
    if defer_start:
        return "run",row["id"]
    return "run",permissions.start(db,who,row["id"])


class GuardedCall:
    def __init__(self,run,ticket):
        self.run=run
        self.project=run.project
        self.who=permissions.scope(run.chat,run.lease)
        self.ticket=ticket

    @contextmanager
    def edit(self,*,owned):
        with self.run.transaction(owned=owned) as (db,state):
            permissions.check(db,self.who,self.ticket)
            yield state
            if not state.get("toolInflight"):
                permissions.complete(db,self.who,self.ticket)
