"""Execute independent, authorized project computations and commit their results."""
from contextlib import ExitStack, contextmanager
import json
import subprocess
import sys

import local_goal_files as files
import local_goal_store as store
import local_tool_permissions as consent
from workbench import goal_compute, goal_plan, tool_permissions as permits, turn_permission
from workbench.project import Busy


def predecessors(state,step):
    return (state.get("tasks") or {}).get(step["id"],{}).get("after",[])


def dependencies(state,step):
    parents=predecessors(state,step)
    if not set(parents).issubset(state["done"]):
        raise Busy("前驱子任务尚未完成")
    return parents


def conflicts(left,right):
    tools={left["tool"],right["tool"]}
    if len(tools)==1:
        return True
    if tools=={"table","chart"}:
        chart=left if left["tool"]=="chart" else right
        return chart.get("source")!="selected"
    return False


from workbench.agent_tools import DAG_READ_TOOLS as CONCURRENT_AGENT_TOOLS


def runnable(state, step):
    excluded = goal_plan.unavailable_nodes(state)
    done = set(state["done"]) - excluded
    return step["id"] not in excluded and step["id"] not in done and done.issuperset(predecessors(state, step))


def wave(state):
    pending = [step for step in state["pending"] if runnable(state, step)]
    if len(pending)<2 or pending[0]["tool"]=="verify":
        return []
    done=set(state["done"])
    dependencies(state,pending[0])
    for i,step in enumerate(pending[1:],1):
        if step["tool"]=="verify":
            break
        if done.issuperset(predecessors(state,step)) and not any(conflicts(s,step) for s in pending[:i]):
            return [pending[0],step]
    return []


def agent_wave(state: dict, max_width: int | None = None) -> list[dict]:
    """Select an unpaused ready wave of >=2 mutually conflict-free (read-only or disjoint writeScope) agent DAG nodes."""
    pending = state.get("pending") or []
    limit = goal_plan.default_dag_concurrency(max_width)
    if len(pending) < 2 or limit < 2:
        return []
    done = set(state.get("done") or ())
    tasks = state.get("tasks") or {}
    # Never bypass a contract-bound step into wave mode so contract receipt invariants run via perform_agent_step
    if (state.get("spec") or {}).get("contract") or (state.get("spec") or {}).get("researchAction"):
        if any(step.get("tool") not in CONCURRENT_AGENT_TOOLS for step in pending):
            return []
    selected: list[dict] = []
    for step in pending:
        sid = step.get("id")
        if not sid or not runnable(state, step):
            continue
        if not done.issuperset(predecessors(state, step)):
            continue
        scope = goal_plan.infer_step_write_scope(step, tasks.get(sid))
        if scope == ["*"]:
            if not selected:
                return []
            continue
        if any(goal_plan.steps_write_conflict(prev, step, tasks) for prev in selected):
            continue
        selected.append(step)
        if len(selected) >= limit:
            break
    return selected if len(selected) >= 2 else []


def dag_topology_view(state: dict, *, project_path=None) -> dict:
    """Compute layered DAG node coordinates, status badges, and directed edges for SVG rendering."""
    tasks = state.get("tasks") or {}
    from workbench.goal_plan import inspect_node_detail

    memo_depth: dict[str, int] = {}

    def _depth(nid: str, visiting: set[str]) -> int:
        if nid in memo_depth:
            return memo_depth[nid]
        if nid in visiting or nid not in tasks:
            return 0
        parents = tasks[nid].get("after") or []
        d = 0 if not parents else 1 + max(_depth(p, visiting | {nid}) for p in parents)
        memo_depth[nid] = d
        return d

    layers: dict[int, list[str]] = {}
    edges: list[dict[str, str]] = []
    for nid, meta in tasks.items():
        lv = _depth(nid, set())
        layers.setdefault(lv, []).append(nid)
        for dep in meta.get("after") or ():
            if dep in tasks:
                edges.append({"from": dep, "to": nid})

    nodes: list[dict] = []
    hist_map = state.get("historicalSnapshots") or {}
    counters = {}
    if project_path is not None:
        from workbench.dag_executor import program_counters
        counters = program_counters(project_path, state)
    for lv in sorted(layers):
        col_ids = layers[lv]
        for row_idx, nid in enumerate(col_ids):
            meta = tasks[nid]
            deps = meta.get("after") or []
            detail = inspect_node_detail(state, nid)
            st = detail["status"]
            raw_scope = meta.get("writeScope")
            scope = list(raw_scope) if isinstance(raw_scope, (list, tuple)) else list(goal_plan.infer_step_write_scope({"id": nid, "tool": meta.get("tool", "")}, meta))
            snaps = list((hist_map.get(nid) or ())[-5:])
            nodes.append(
                {
                    "id": nid,
                    "title": meta.get("title", nid),
                    "tool": detail.get("tool") or meta.get("tool", ""),
                    "args": detail.get("args") or meta.get("args") or {},
                    "after": list(deps),
                    "writeScope": scope,
                    "requiresHumanApproval": bool(meta.get("requiresHumanApproval")),
                    "gateApproval": (state.get("approvedGates") or {}).get(nid),
                    "pilotAssessment": (state.get("pilotAssessments") or {}).get(nid),
                    "historicalCount": len(hist_map.get(nid) or ()),
                    "historicalSnapshots": snaps,
                    **({"programProgress": counters[nid]} if nid in counters else {}),
                    "layer": lv,
                    "row": row_idx,
                    "x": 32 + lv * 220,
                    "y": 36 + row_idx * 84,
                    "status": "running" if counters.get(nid, {}).get("active") else st,
                }
            )
    return {
        "goalId": state.get("id", ""),
        "workflowId": state.get("id", ""),
        "objective": state.get("objective", ""),
        "status": state.get("status", ""),
        "approvedGates": dict(state.get("approvedGates") or {}),
        "layerCount": (max(layers) + 1) if layers else 0,
        "maxConcurrency": goal_plan.default_dag_concurrency(),
        "nodes": nodes,
        "edges": edges,
    }


def prepare_wave(db,run,state,steps):
    who=permits.scope(run.chat,run.lease)
    requests=[consent.proposed(db,run,state,s) for s in steps]
    for step,row in zip(steps,requests):
        if row["status"] not in ("allowed","pending"):
            consent.declined(state,step,"并行分支未获授权")
            turn_permission.settle(db,run.identity,"stopped")
            return "halt"
    if any(r["status"]=="pending" for r in requests):
        return "await"
    jobs=[files.computation(run.project,state,step) for step in steps]
    tickets=[permits.start(db,who,r["id"]) for r in requests]
    state["toolInflight"]=[s["id"] for s in steps]
    state["graphTiming"]=True
    return list(zip(steps,jobs,tickets))


@contextmanager
def worker(job):
    # Windows venv's python.exe forwards work to a different PID. Launch the interpreter itself.
    cmd=[sys._base_executable,"-I","-S","-B",goal_compute.__file__]
    proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        proc.stdin.write(json.dumps(job,ensure_ascii=True).encode("ascii")+b"\n")
        proc.stdin.flush()
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdin.close()
        proc.stdout.close()


def reply(proc):
    data,_=proc.communicate(timeout=30)
    if proc.returncode:
        raise ValueError("科研子进程未正常返回")
    item=json.loads(data)
    if "error" in item:
        raise ValueError(item["error"])
    if item["timing"]["pid"]!=proc.pid:
        raise ValueError("科研子进程的执行回执不匹配")
    return item["result"],item["timing"]


def check_tickets(db,run,jobs):
    who=permits.scope(run.chat,run.lease)
    for _,_,ticket in jobs:
        permits.check(db,who,ticket)


def compute(run,jobs):
    with ExitStack() as stack:
        workers=[stack.enter_context(worker(job)) for _,job,_ in jobs]
        for proc in workers:
            if proc.stdout.readline().strip()!=b"ready":
                raise ValueError("科研子进程准备失败")
        with run.transaction(owned=True) as (db,_):
            check_tickets(db,run,jobs)
            for proc in workers:
                proc.stdin.write(b"run\n")
                proc.stdin.flush()
        return [reply(proc) for proc in workers]


def inputs_used(job):
    return {key:files.artifacts.digest(job[key]) for key in ("source","table","chart") if key in job}


def links(state,step):
    parents=dependencies(state,step)
    by_id={e["detail"]["id"]:e for e in state["events"] if e["kind"]=="工具"}
    result=[]
    for key in parents:
        event=by_id[key]
        prior=event["detail"]
        sha=prior["result"].get("sha")
        if step["tool"]=="verify" and sha and state["outputs"].get(prior["tool"],{}).get("sha")!=sha:
            raise Busy("前驱产物已由另一版本替换")
        result.append({"id":key,"tool":prior["tool"],"sha":sha,"sequence":event["sequence"]})
    return result


def record(state,step,result,extra):
    state["done"].append(step["id"])
    store.event(state,"工具",dict(step,result=result,**extra))
    tool=step["tool"]
    if tool!="inspect":
        state["checked"]=tool=="verify" and result["passed"]
    if tool=="verify":
        state["pending"]=[]


def evaluate(project,state,step):
    parents=links(state,step)
    job=files.computation(project,state,step)
    return parents,job,goal_compute.calculate(job)


def serial(project,state,step):
    (parents,job,result),timing=goal_compute.measured(evaluate,project,state,step)
    result=files.publish_result(project,state,step["tool"],result)
    extra={"timing":timing,"parents":parents,"inputs":inputs_used(job)} if state.get("graphTiming") else {}
    record(state,step,result,extra)


def prepare_file(project, state, step, ticket):
    (parents, job, content), timing = goal_compute.measured(evaluate, project, state, step)
    state["preparedFile"] = {"step": step, "ticket": ticket, "content": content,
                             "parents": parents, "inputs": inputs_used(job), "timing": timing}


def finish_file(run):
    with run.transaction(owned=True) as (db, state):
        prepared = state.pop("preparedFile")
        step, ticket = prepared["step"], prepared["ticket"]
        who = permits.scope(run.chat, run.lease)
        key = step["id"]
        if key in goal_plan.unavailable_nodes(state):
            row = permits.get(db, who, ticket["id"])
            if (row["status"], row["revision"]) == ("running", ticket["revision"]):
                permits.answer(db, who, ticket["id"], "revoke", ticket["revision"])
            state.setdefault("retryActions", {})[key] = step
            if state.get("nodeStates", {}).get(key) == "paused":
                attempts = state.setdefault("attempts", {})
                attempts[key] = attempts.get(key, 0) + 1
                if not any(p["id"] == key for p in state["pending"]):
                    state["pending"].insert(0, step)
            return "tool"
        try:
            permits.check(db, who, ticket)
        except permits.ToolDenied as error:
            consent.declined(state, step, str(error))
            return "halt"
        inputs = inputs_used(files.computation(run.project, state, step))
        if inputs != prepared["inputs"] or links(state, step) != prepared["parents"]:
            raise Busy("恢复时工程输入或前驱版本已改变")
        result = files.publish_result(run.project, state, step["tool"], prepared["content"], prepared=True)
        extra = {key: prepared[key] for key in ("inputs", "parents", "timing")} if state.get("graphTiming") else {}
        record(state, step, result, extra)
        permits.complete(db, who, ticket)
    return "tool"


def commit(run,entry,answer):
    step,job,ticket=entry
    output,timing=answer
    with run.transaction(owned=True) as (db,state):
        who=permits.scope(run.chat,run.lease)
        permits.check(db,who,ticket)
        parents=links(state,step)
        if job!=files.computation(run.project,state,step):
            raise Busy("并行计算的工程输入已改变")
        result=files.publish_result(run.project,state,step["tool"],output)
        record(state,step,result,{"timing":timing,"parents":parents,"inputs":inputs_used(job)})
        permits.complete(db,who,ticket)
        state["pending"].remove(step)
        state["toolInflight"].remove(step["id"])


def abort(run,reason,denied):
    with run.transaction(owned=True) as (db,state):
        state["toolInflight"]=None
        state["pending"]=[]
        state["status"]="blocked" if denied else "failed"
        turn_permission.settle(db,run.identity,"stopped")
        store.event(state,"分支中止",{"reason":str(reason)[:240]})
    return "halt"


def perform(run,jobs):
    try:
        answers=compute(run,jobs)
    except permits.ToolDenied as error:
        return abort(run,error,True)
    except (ValueError,OSError,subprocess.SubprocessError) as error:
        return abort(run,error,False)
    try:
        for entry,answer in zip(jobs,answers):
            commit(run,entry,answer)
    except permits.ToolDenied as error:
        return abort(run,error,True)
    return "tool"
