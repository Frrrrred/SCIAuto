"""Project-scoped checkpoints for goals, including the last admitted wire write."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json

from workbench import turns
from workbench.identity import current_process, definitely_exited
from workbench.project import Busy

TABLE = """CREATE TABLE IF NOT EXISTS research_goals(
    id TEXT PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id), actor TEXT NOT NULL,
    generation INTEGER NOT NULL, state TEXT NOT NULL)"""


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",",":"))


def event(state, kind, payload):
    state["events"].append({"sequence":len(state["events"])+1, "at":datetime.now(timezone.utc).isoformat(),
                            "kind":kind, "detail":payload})


def make(identity, objective, spec, inputs, model, label):
    return dict(id=identity, objective=objective, spec=spec, inputs=inputs, model=model, label=label,
                tasks={}, done=[], pending=[], events=[], outputs={}, requests=0, owner=None,
                inflight=False, status="ready")


def save(db, state):
    raw = dump(state)
    db.execute("UPDATE research_goals SET state=? WHERE id=?", (raw, state["id"]))
    return raw


from workbench.goal_plan import goal_rows as rows, load_goal_state as _load


def _repeatable_reads(state):
    from local_goal_graph import CONCURRENT_AGENT_TOOLS
    actions = state.get("inflightNodes", {})
    calls = state.get("toolInflight")
    ids = calls if isinstance(calls, list) else [calls]
    return (bool(actions) and not state["inflight"] and not state.get("subInflight")
            and set(ids) == set(actions) and all(s["tool"] in CONCURRENT_AGENT_TOOLS for s in actions.values()))


def outstanding(state):
    return bool(state["inflight"] or state.get("toolInflight") or state.get("subInflight"))


BLOCKING_STATUSES = ("running", "ready", "resume", "unknown")


def public(state):
    from workbench.team_planner import suggestion
    item = {k:state[k] for k in ("id","objective","model","status","requests","events","outputs","tasks","done")}
    item["reviewRequests"] = state.get("reviewRequests", 0)
    if topics := suggestion(state):
        item["teamSuggestion"] = topics
    if state.get("adaptive"):
        item["adaptive"] = dict(state["adaptive"])
    if state.get("teamRoutes"):
        from local_team_performance import members
        item["team"] = {"lead":state["label"], "opinions":state.get("teamOpinions", []),
                        "adaptive":bool(state.get("adaptive")), "complexity":state.get("adaptive",{}).get("complexity",""),
                        "automatic":bool(state.get("teamReason")), "sameModel":state.get("teamSameModel", False),
                        "reason":state.get("teamReason", ""), "members":members(state),
                        "summary":state.get("teamSummary","") if state["status"] == "complete" else ""}
    from local_goal_graph import dag_topology_view
    item["nodeStates"] = dict(state.get("nodeStates", {}))
    item["topology"] = dag_topology_view(state)
    item["retryExport"] = bool(state.get("pendingExport")) and state["status"]=="failed"
    if state["status"]=="running" and state["owner"] and definitely_exited(*state["owner"]):
        item["status"] = "unknown" if outstanding(state) and not _repeatable_reads(state) else "resume"
    st = item["status"]
    item["blockingNewGoal"] = st in BLOCKING_STATUSES
    if st == "running":
        item["availableActions"] = ["stop"]
    elif st == "ready":
        item["availableActions"] = ["resume", "stop"]
    elif st == "resume" or item["retryExport"]:
        item["availableActions"] = ["resume"]
    elif st == "unknown":
        item["availableActions"] = ["inspect"]
    else:
        item["availableActions"] = []
    return item


def validate_lease(lease, row):
    if not row or (row["actor"], row["generation"]) != (lease.sid, lease.generation):
        raise PermissionError("目标不属于当前工程授权")


class Run:
    def __init__(self, project, lease, chat, identity, *, notify=None):
        self.project, self.lease, self.chat, self.identity = project, lease, chat, identity
        self.notify = notify

    @contextmanager
    def edit(self, *, owned=False):
        with self.transaction(owned=owned) as (_,state):
            yield state

    @contextmanager
    def transaction(self, *, owned=False):
        with self.project.transaction(write=True) as db:
            self.project.authorize(db, self.lease, "write")
            row = db.execute("SELECT * FROM research_goals WHERE id=? AND chat=?",
                             (self.identity, self.chat)).fetchone()
            validate_lease(self.lease, row)
            state = _load(row["state"])
            if owned and (state["owner"] != list(current_process()) or state["status"] != "running"):
                raise Busy("目标已停止或执行者已改变")
            yield db,state
            saved = save(db,state)
        # Only invalidate after commit. Never expose task inputs or model output on SSE.
        if self.notify and saved != row["state"]:
            self.notify("goal-progress", project=self.project.id, chat=self.chat, actor=self.lease.sid)

    def claim(self):
        with self.transaction() as (db,state):
            status = public(state)["status"]
            if status not in ("ready","resume") and not (status=="failed" and state.get("pendingExport")):
                return False
            if status == "resume" and _repeatable_reads(state):
                attempts = state.setdefault("attempts", {})
                from workbench import tool_permissions as permits
                from uuid import NAMESPACE_URL, uuid5
                who=permits.scope(self.chat,self.lease)
                for call_id,action in state["inflightNodes"].items():
                    from local_tool_permissions import action_identity
                    token=action_identity(state,action)
                    action_id = uuid5(NAMESPACE_URL,json.dumps([*who,self.identity,token],ensure_ascii=False)).hex
                    if permits.exists(db, permits.REQUEST):
                        retired = db.execute("UPDATE tool_requests SET status='stopped', revision=revision+1 WHERE id=? AND status='running'",(action_id,))
                        if retired.rowcount:
                            rev = permits.get(db,who,action_id)["revision"]
                            permits._patch_request_row(db,action_id,status="stopped",revision=rev)
                    key = action["id"]
                    attempts[key] = attempts.get(key, 0) + 1
                    if key not in state["done"]:
                        state["pending"].insert(0, action)
                state["inflightNodes"] = {}
                state["toolInflight"] = None
            state["owner"] = list(current_process())
            state["status"] = "running"
            event(state, "恢复" if status=="resume" else "开始", {"已提交步骤":len(state["done"])})
        return True
