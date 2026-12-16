"""User-initiated, project-owned goal execution in the original conversation."""
import base64
import hashlib
import json
from pathlib import Path
import re
from threading import Thread
from time import sleep
from uuid import NAMESPACE_URL, uuid4, uuid5

import local_goal_files as files
import local_goal_graph as graph
import local_goal_model as model_runner
import local_goal_store as store
import local_goal_team as team
import local_team_performance as performance
import local_home
import local_joint_research as joint
import local_tool_permissions as consent
from sciauto.messages import Round
from workbench import agent_tools, goal_artifacts, goal_plan, joint_plan, tool_permissions, turn_permission
import local_models
from workbench.project import Busy


def _staged_reader(run, state):
    bindings = state.get("stagedInputs")
    if bindings is None and any(local_home._STAGED_REL_RE.fullmatch(row.get("path", "")) for row in state.get("inputs", [])):
        raise PermissionError("旧目标的暂存附件需要重新选择")
    if not bindings:
        return None

    def read(rel):
        ref = bindings.get(rel)
        if ref is None:
            return None
        changes = state.get("inputChanges", {}).get(rel, ())
        return local_home.staged_bytes(run.project, run.lease, ref, chat=run.chat, changes=changes)
    return read


def _agent_selections(project, lease, secret, selected, *, bound=False, staged_inputs=None):
    if not isinstance(selected, list) or len(selected) > 12:
        raise ValueError("目标附件列表无效")
    refs = []
    for item in selected:
        if not isinstance(item, dict):
            raise ValueError("目标附件项无效")
        staged = None
        has_staged = "stagedPath" in item or "stagedReceipt" in item
        if has_staged and "ticket" in item:
            raise ValueError("目标附件混用了两种文件引用")
        if bound:
            from workbench.researchflow_evidence import inspect_file
            import local_members
            if "ticket" in item:
                with local_members.checked_member(project,lease,secret,item):
                    refs.append(inspect_file(project.path,item["path"]))
            elif set(item) == {"researchPath"}:
                refs.append(inspect_file(project.path,item["researchPath"]))
            elif has_staged or "encoded" in item or "text" in item:
                if "text" in item and not has_staged and "encoded" not in item:
                    name, body = local_home.uploaded(item)
                    item = {"name":name,"encoded":base64.b64encode(body.encode()).decode()}
                from workbench.tool_capabilities import check
                check("sciauto_specialist_review", project.path)
                staged = local_home.attachment(project,lease,secret,item)
                refs.append({"path": staged["stagedPath"], "sha": staged["sha256"], "bytes": staged["size"]})
            else:
                raise ValueError("无法绑定科研输入")
        elif has_staged or "encoded" in item:
            staged = local_home.attachment(project, lease, secret, item)
            refs.append({"path": staged.get("stagedPath", staged["name"]), "sha": staged.get("sha256", ""), "kind": staged.get("kind", "")})
        elif "ticket" in item and isinstance(item.get("path"), str):
            refs.append({"path": item["path"], "sha": item.get("stamp", "")})
        elif "name" in item and "text" in item:
            name, body = local_home.uploaded(item)
            refs.append({"path": name, "sha": goal_artifacts.digest(body)})
        if staged is not None and staged_inputs is not None:
            staged_inputs[staged["stagedPath"]] = {k: staged[k] for k in ("name", "stagedPath", "sha256", "stagedReceipt")}
    return refs, {"workflow": "agent", "maxRequests": 16}


def _extract_contract_tag(prompt, selected):
    for item in selected or []:
        if isinstance(item, dict) and item.get("contract"):
            return str(item["contract"]).strip().lower()
    m = re.match(r"^\s*\[(?:契约|contract)\s*:\s*([a-z_-]+)\]", str(prompt or ""), flags=re.I)
    return m.group(1).lower() if m else None


def _choose_goal_inputs(project, lease, secret, prompt, selected, *, staged_inputs=None):
    from workbench import research_contracts as rf
    if not isinstance(selected,list) or any(not isinstance(i,dict) for i in selected):
        raise ValueError("目标输入格式无效")
    cid = _extract_contract_tag(prompt,selected)
    actions = [i["researchAction"] for i in selected if "researchAction" in i]
    if cid or actions:
        if cid and cid not in rf.RESEARCHFLOW_CONTRACTS or actions not in ([],["idea"],["review"]) or cid and actions:
            raise ValueError("科研契约或工具选择无效")
        refs, spec = _agent_selections(project,lease,secret,[i for i in selected if not set(i)<= {"contract","agentWorkflow","researchAction","design","releaseManifest"}],bound=True,staged_inputs=staged_inputs)
        if cid:
            spec["contract"] = cid
            if cid=="release":
                manifest=next((i["releaseManifest"] for i in selected if i.get("releaseManifest")),None)
                if manifest: spec["releaseManifest"]=manifest
        else:
            spec["researchAction"] = actions[0]
            if actions == ["idea"]:
                spec["design"]=rf.idea_design(next(i for i in selected if "researchAction" in i).get("design",{}))
            if actions == ["review"] and not refs:
                raise ValueError("请选择专家需要审查的工程文件")
        return refs,spec
    explicit_agent = any(isinstance(x, dict) and x.get("agentWorkflow") for x in selected)
    first_word = prompt.split(maxsplit=1)[0] if prompt.strip() else ""
    if not explicit_agent and first_word == "联合科研" and isinstance(selected, list) and len(selected) == 1 and str(selected[0].get("path", "")).lower().endswith(".csv"):
        return joint.selections(project, lease, secret, selected)
    if (
        not explicit_agent
        and isinstance(selected, list)
        and 1 <= len(selected) <= 3
        and all(isinstance(x, dict) and "ticket" in x and str(x.get("path", "")).lower().endswith((".csv", ".svg")) for x in selected)
        and not any(x.get("agentWorkflow") or x.get("contract") for x in selected if isinstance(x, dict))
    ):
        try:
            return files.selections(project, lease, secret, selected)
        except ValueError:
            pass
    cleaned = [x for x in selected if not set(x) <= {"agentWorkflow"}]
    refs, spec = _agent_selections(project, lease, secret, cleaned, staged_inputs=staged_inputs)
    return refs, spec


def _bind_team_files(state, project, lease, secret, selected):
    """Keep file bindings on the host. The initial team receives only the objective."""
    from local_official_inputs import IMAGES
    choices = {item["path"]:item for item in selected if "ticket" in item and "path" in item}
    for ref in state["inputs"]:
        path = ref["path"]
        staged = path in state["stagedInputs"]
        if not staged:
            if path not in choices:
                raise ValueError("请先将附件暂存或选择工程文件，再发起自动协作。")
            binding, _ = files.binding(project,lease,secret,choices[path])
            ref.update(binding)
        if Path(path).suffix.lower() in IMAGES | {".doc"} and not (
                staged and state["model"].startswith("ccs-via-official--")):
            raise ValueError("当前主模型的只读工具无法核查该附件，请改用支持附件的官方渠道或提供可读取的文字版本。")


def _check_goal_pages(prompt):
    from local_official_inputs import page_selection
    if isinstance(prompt, str) and page_selection(prompt) is not None:
        raise ValueError("/goal 暂不支持 PDF 选页，请在 ChatGPT Official 普通会话中选择一份 PDF 并使用 @pages。")


def create(library, scope, chat, identity, prompt, selected, model, version, reviewer=None, *, open_chat=None):
    _check_goal_pages(prompt)
    project, lease, jobs = scope
    supplied=team.selection(reviewer, model)
    request_hash = local_models.submission(chat,identity,model,[prompt,selected]+([supplied] if reviewer is not None else []))[1]
    with project.transaction() as db:
        project.authorize(db, lease, "write")
        previous = None
        if open_chat is None:
            jobs._chat(db, lease, chat)
            previous = next((row for row in store.rows(db, chat, lease) if row["id"] == identity), None)
    if previous:
        if previous.get("requestHash"):
            same = previous["requestHash"] == request_hash
        else:
            refs, spec = _choose_goal_inputs(project, lease, library.member_key, prompt, selected)
            same = (previous["inputs"], previous["spec"], previous["objective"], previous["model"]) == (refs, spec, prompt, model)
        if not same:
            raise Busy("同一意图的输入已改变")
        return
    catalogue = library.manager.catalogue(library.endpoint)
    choice = local_models.published(catalogue, version, model)
    staged_inputs = {}
    refs, spec = _choose_goal_inputs(project, lease, library.member_key, prompt, selected, staged_inputs=staged_inputs)
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        if open_chat is not None and not open_chat(db, choice):
            return False  # Another request already owns this home goal.
        selected_chat = jobs._chat(db,lease,chat)
        db.execute(store.TABLE)
        previous = store.rows(db,chat,lease)
        state = store.make(identity,prompt,spec,refs,choice.id,choice.display_name)
        state["stagedInputs"] = staged_inputs
        from workbench import turns
        history = performance.history(db,lease,catalogue,{choice.id,*supplied["models"]}) if supplied.get("learn") else ()
        policy=team.configure(state, supplied if reviewer is not None else turns.reviewer_choice(db,chat),
                              catalogue, reviewer_explicit=reviewer is not None, history=history)
        if state.get("teamReason") and state["inputs"]:
            _bind_team_files(state,project,lease,library.member_key,selected)
        state["reviewerPolicy"]=policy
        state["requestHash"] = request_hash
        if action := spec.get("researchAction"):
            review = action == "review"
            tool = "sciauto_specialist_review" if review else "sciauto_idea_challenger"
            args = {"specialists":["all"],"target_summary":prompt} if review else {"title":prompt[:120],"claim":prompt,**spec.get("design",{})}
            state["tasks"][action] = {"title":prompt,"after":[]}
            state["pending"] = [{"id":action,"tool":tool,"args":args}]
        for old in previous:
            if old["id"] == identity:
                if (old.get("requestHash",request_hash) != request_hash or
                        any(old[k]!=state[k] for k in ("inputs","objective","model","spec")) or
                        old.get("reviewerPolicy",{"mode":"auto"})!=policy):
                    raise Busy("同一意图的输入已改变")
                return
            if store.public(old)["blockingNewGoal"]:
                raise Busy("请先处理当前会话已存在的目标")
        if selected_chat["model"] is None and selected_chat["label"] is None:
            jobs.bind_for_send(db, selected_chat, catalogue, choice)
        else:
            if (selected_chat["model"], selected_chat["label"]) != (choice.id, choice.display_name):
                raise Busy("会话所选模型已改变")
            from workbench.models import check_routing_choice
            check_routing_choice(catalogue, project.path, choice.id, turns.routing_stage(db, chat, choice.id))
        if reviewer is not None and supplied["mode"] not in ("team","adaptive"):
            db.execute("CREATE TABLE IF NOT EXISTS chat_review_choice (chat TEXT PRIMARY KEY, policy TEXT)")
            db.execute("INSERT OR REPLACE INTO chat_review_choice VALUES (?, ?)", (chat, json.dumps(supplied)))
        db.execute("INSERT INTO research_goals VALUES(?,?,?,?,?)",
                   (identity,chat,lease.sid,lease.generation,store.dump(state)))


def start(library, key, chat, version, model, intent, prompt, selected, reviewer=None):
    if not isinstance(prompt,str) or not 1 <= len(prompt.strip()) <= 2000:
        raise ValueError("请填写目标和完成条件")
    identity,_ = local_models.submission(chat,intent,model,prompt)
    with library.selected(key) as scope:
        create(library,scope,chat,identity,prompt,selected,model,version,reviewer)
    return resume(library,key,chat,identity)


def resume(library, key, chat, identity):
    with library.selected(key) as (project,lease,jobs):
        run = store.Run(project,lease,chat,identity,notify=getattr(library, "_publish_event", None))
        if run.claim():
            Thread(target=worker,args=(library,key,chat,identity),name="SCIAuto project goal").start()
    return {"id":identity,"status":"accepted"}


def open_report(library,key,chat,identity):
    with library.selected(key) as (project,lease,jobs):
        with project.transaction() as db:
            project.authorize(db,lease,"read")
            jobs._chat(db,lease,chat)
            state=next((s for s in store.rows(db,chat,lease) if s["id"]==identity),None)
            if not state or "report" not in state["outputs"]:
                raise ValueError("当前目标没有工程报告")
            if goal_plan.agent_mode(state):
                return {
                    "text": files.artifact(project, state, "report"),
                    "url": state["outputs"]["report"].get("path", ""),
                    "quote": state["outputs"]["report"].get("summary", ""),
                }
            receipt=joint.observations(state,"report")[-1]
            return {"text":files.artifact(project,state,"report"),"url":receipt["url"],"quote":receipt["quote"]}


def stop(library, key, chat, identity):
    with library.selected(key) as (project,lease,_):
        with store.Run(project,lease,chat,identity,notify=getattr(library, "_publish_event", None)).transaction() as (db,state):
            if state["status"] in ("ready","running"):
                state["status"] = "unknown" if store.outstanding(state) else "stopped"
                turn_permission.settle(db,identity,"stopped")
                store.event(state,"用户停止",{"status":state["status"]})
    return {"id":identity}


def node_action(library, key: str, chat: str, identity: str, node_id: str, action: str) -> dict:
    """Apply a DAG control and return the persisted topology."""
    if action == "resume":
        action = "resume_node"
    elif action == "rerun_node":
        action = "rerun"
    with library.selected(key) as (project, lease, jobs):
        if action == "inspect":
            with project.transaction() as db:
                project.authorize(db, lease, "read")
                jobs._chat(db, lease, chat)
                state = next((s for s in store.rows(db, chat, lease) if s["id"] == identity), None)
                if not state:
                    raise ValueError("未找到目标工作流")
                out = goal_plan.apply_node_action(state, node_id, "inspect")
                out["topology"] = graph.dag_topology_view(state)
                return out
        with store.Run(project, lease, chat, identity, notify=getattr(library, "_publish_event", None)).transaction() as (db, state):
            res = goal_plan.apply_node_action(state, node_id, action)
            store.event(state, f"节点控制:{action}", {"id": node_id, "action": action})
            res["topology"] = graph.dag_topology_view(state)
    if action in ("retry", "resume_node", "rerun", "recover_stale") and state["status"] == "ready":
        resume(library, key, chat, identity)
    return res


def _prepare_agent_wave(db, run, state, wave_steps):
    from workbench.tool_capabilities import check

    admitted = []
    for step in wave_steps:
        check(step["tool"], run.project.path)
        outcome, ticket = consent.admit(db, run, state, step, defer_start=True)
        if outcome != "run":
            return outcome
        admitted.append((step, ticket, consent.action_identity(state,step)))
    who = tool_permissions.scope(run.chat, run.lease)
    admitted = [(s, tool_permissions.start(db, who, ticket), cid) for s, ticket, cid in admitted]
    state["inflightNodes"] = {cid: step for step, _, cid in admitted}
    wave_ids = {s["id"] for s, _, _ in admitted}
    state["pending"] = [p for p in state["pending"] if p.get("id") not in wave_ids]
    state["toolInflight"] = [cid for _, _, cid in admitted]
    store.event(state, "并行波次派发", {"ids": [s["id"] for s, _, _ in admitted], "width": len(admitted)})
    return admitted


def _record_step(state, step, call_id, result, **details):
    key = step["id"]
    if not isinstance(result, dict):
        result = {"ok": False, "error": "工具缺少结果对象"}
    failed = result.get("ok") is False or bool(result.get("error"))
    if failed:
        state.setdefault("nodeStates", {})[key] = "failed"
        state.setdefault("retryActions", {})[key] = step
    elif key not in state["done"]:
        state["done"].append(key)
        state.setdefault("nodeStates", {}).pop(key, None)
    state.get("inflightNodes", {}).pop(call_id, None)
    store.event(state, "工具", dict(step, call=call_id, result=result, **details))


def perform_agent_wave(run, admitted_wave, *, library=None, model_id="", read_staged=None):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    who = tool_permissions.scope(run.chat, run.lease)

    def execute_read(entry):
        step, ticket, call_id = entry
        wave_policy = [None]
        def guard():
            with run.project.transaction() as db:
                run.project.authorize(db, run.lease, "read")
                row=db.execute("SELECT * FROM research_goals WHERE id=? AND chat=?", (run.identity,run.chat)).fetchone()
                store.validate_lease(run.lease,row)
                state=json.loads(row["state"])
                from workbench import turns
                wave_policy[0] = state.get("reviewerPolicy") or turns.reviewer_choice(db, run.chat)
                tool_permissions.check(db, who, ticket)
                if state["status"]!="running" or state["owner"]!=list(store.current_process()) or call_id not in state.get("inflightNodes", {}):
                    raise Busy("并行步骤已结束")
        try:
            guard()
            ctx = agent_tools.ToolContext(project_path=run.project.path, root_key=getattr(run.project, "key", ""), chat_id=run.chat,
                job_id=run.identity, project_id=getattr(run.project, "id", ""), model_id=model_id,
                lease=run.lease, guard=guard, call_id=call_id, reviewer_policy=wave_policy[0],
                catalogue=library.manager.catalogue(library.endpoint) if library is not None else None)
            ctx.read_staged = read_staged
            ctx._dag_read_locks = blind_locks
            ctx._dag_disjoint_wave = True
            return json.loads(agent_tools.execute_tool(ctx, step["tool"], step.get("args", {}))), ctx
        except Exception as exc:
            return {"ok": False, "error": str(exc)}, None

    from threading import RLock
    from workbench.event_log import get_workspace_guard_lock,read_wave_member
    from workbench.provenance import ProvenanceLedger
    nested_lock=RLock()
    def guarded_reader(entry):
        with read_wave_member(run.project.path,nested_lock):
            return execute_read(entry)
    from contextlib import ExitStack
    with ExitStack() as stack:
        stack.enter_context(get_workspace_guard_lock(run.project.path))
        serial_hooks = (Path(run.project.path)/".sciauto"/"hooks.json").exists()
        max_w = 1 if serial_hooks else min(goal_plan.default_dag_concurrency(), len(admitted_wave))
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=max_w,thread_name_prefix="sciauto-dag-wave"))
        blind_locks = tuple(ProvenanceLedger(run.project.path).list_blind_locks())
        futures = {pool.submit(guarded_reader, entry): entry for entry in admitted_wave}
        for future in as_completed(futures):
            step, ticket, call_id = futures[future]
            result, wave_ctx = future.result()
            with nested_lock, run.transaction(owned=True) as (db, state):
                try:
                    tool_permissions.complete(db, who, ticket)
                except tool_permissions.ToolDenied as exc:
                    result = {"ok": False, "error": str(exc)}
                if wave_ctx is not None and result.get("ok") is not False:
                    agent_tools.apply_artifacts(
                        db,
                        run.chat,
                        run.identity,
                        run.lease,
                        figures=wave_ctx.figures,
                        notebooks=None,
                        file_changes=wave_ctx.file_changes,
                        manuscripts=wave_ctx.manuscripts,
                        delegations=wave_ctx.delegations,
                    )
                    if wave_ctx.notebooks:
                        db.execute("CREATE TABLE IF NOT EXISTS goal_notebooks(goal TEXT REFERENCES research_goals(id),name TEXT,content TEXT,PRIMARY KEY(goal,name))")
                        db.executemany("INSERT OR REPLACE INTO goal_notebooks VALUES(?,?,?)",[(run.identity,k,v) for k,v in wave_ctx.notebooks.items()])
                _record_step(state, step, call_id, result, parallelWave=True)
                state["toolInflight"] = list(state["inflightNodes"]) or None
    return "tool"


def reserve_step(run):
    with run.transaction(owned=True) as (db, state):
        if "pendingExport" in state:
            try:
                _finish_agent_goal(run,state,state["pendingExport"])
                del state["pendingExport"]
            except (ValueError,OSError,PermissionError) as exc:
                state["status"]="failed"
                store.event(state,"复现包发布失败",{"reason":str(exc),"status":"failed"})
            return "halt",None
        if "preparedFile" in state:
            return "prepared", None
        if not state["pending"]:
            if team.incomplete(state) or "failed" in state.get("nodeStates", {}).values():
                state["status"] = "blocked"
                return "halt", None
            return "model", None
        paused_ids = {k for k, v in (state.get("nodeStates") or {}).items() if v == "paused"}
        if paused_ids and all(p.get("id") in paused_ids for p in state["pending"]):
            state["status"] = "paused"
            return "halt", None
        if goal_plan.agent_mode(state):
            ag_wave = graph.agent_wave(state)
            if ag_wave:
                return "agent_batch", (_prepare_agent_wave(db, run, state, ag_wave), state)
        batch = [] if (joint_plan.joint(state) or goal_plan.agent_mode(state)) else graph.wave(state)
        if batch:
            return "batch", graph.prepare_wave(db, run, state, batch)
        return "single", (reserve_single(db, run, state), state)


def next_step(run, library=None):
    kind, value = reserve_step(run)
    if kind == "halt":
        return kind
    if kind == "agent_batch":
        admitted, state = value
        return admitted if isinstance(admitted, str) else perform_agent_wave(run, admitted, library=library, model_id=state.get("model", ""), read_staged=_staged_reader(run, state))
    if kind == "batch":
        return value if isinstance(value, str) else graph.perform(run, value)
    if kind == "model":
        return kind
    if kind == "prepared":
        return graph.finish_file(run)
    single, state = value
    if single == "prepared":
        return graph.finish_file(run)
    if isinstance(single, str):
        return single
    if goal_plan.agent_mode(state):
        return perform_agent_step(run, single, library=library, model_id=state.get("model", ""))
    return perform_joint(run, state, single)


def perform_agent_step(run, single, *, library=None, model_id=""):
    step, ticket, call_id = single
    guarded = consent.GuardedCall(run, ticket)

    def guard():
        with guarded.edit(owned=True) as current:
            if current.get("toolInflight") != call_id:
                raise ValueError("目标工具调用状态已变更")

    def sub_request(sub_body):
        from workbench.parallel_subagents import current_usage
        if library is None:
            raise RuntimeError("当前目标运行未绑定模型服务")
        payload = dict(sub_body)
        if model_id and not payload.get("model"):
            payload["model"] = model_id
        receipt = Round()
        meter = current_usage.get()
        receipt.usage = meter if meter is not None else {}
        child = uuid4().hex
        child_run = model_runner.DelegatedRun(guarded, call_id)
        with child_run.edit(owned=True) as state:
            child_run.role = team.reserve_child(state,step,payload.get("model"),call_id)
            if child_run.role and payload.get("max_tokens") != state["adaptive"].get("maxOutputTokens",4096):
                raise PermissionError("子模型输出上限与本轮批准的额度不符")
        def settled(answer=None,error=None):
            with run.edit(owned=True) as state:
                if child_run.role and child_run.send_started:
                    performance.settle(state,child_run,child,receipt.usage,answer,error)
                if error is None or receipt.message_complete or not child_run.send_started:
                    state["subInflight"] = [key for key in state.get("subInflight",[]) if key != child]
        try:
            answer = model_runner.infer(library,child_run,payload,receipt,child=child)
        except Exception as error:
            settled(error=error)
            raise
        settled(answer=answer)
        return answer

    try:
        guard()
        from workbench import turns
        with run.project.transaction() as db:
            run.project.authorize(db,run.lease)
            pairing=turns.reviewer_choice(db,run.chat)
        ctx = agent_tools.ToolContext(
            reviewer_policy=pairing,
            project_path=run.project.path, root_key=getattr(run.project, "key", ""),
            chat_id=run.chat,
            job_id=run.identity,
            project_id=getattr(run.project, "id", ""),
            model_id=model_id,
            lease=run.lease,
            guard=guard,
            request_fn=sub_request if library is not None else None,
            call_id=call_id,
            catalogue=library.manager.catalogue(library.endpoint) if library is not None else None,
        )
        from workbench import researchflow_evidence as flow
        with run.edit(owned=True) as state:
            ctx.read_staged = _staged_reader(run, state)
            bound = state["spec"].get("contract") or state["spec"].get("researchAction")
            ctx.reviewer_policy=state.get("reviewerPolicy",pairing)
            if step["id"] == "team" and state.get("teamReason"):
                ctx.approved_team_models = {m["role"]:m["model"] for m in state["teamMembers"]}
                ctx.approved_team_max_output_tokens = state.get("adaptive",{}).get("maxOutputTokens",4096)
            dispatch_error = team.dispatch_error(state, step, ctx.catalogue, model_id)
            if bound and step["tool"] in ("sciauto_idea_challenger","sciauto_specialist_review"):
                ctx.review_versions = flow.versions(state)
        from contextlib import nullcontext
        from workbench.event_log import get_workspace_guard_lock
        declared = step.get("outputs",[]) if bound else []
        observed = {}
        execution_inputs = {}
        compute = step["tool"] in ("sciauto_run_python","sciauto_run_r","sciauto_run_command","sciauto_notebook_cell","sciauto_persistent_notebook_cell")
        with get_workspace_guard_lock(ctx.project_path) if declared or (bound and compute) else nullcontext():
            before = {}
            if bound and compute:
                for item in state["inputs"]:
                    version = flow.inspect_file(ctx.project_path,item["path"],read_staged=ctx.read_staged)["sha"]
                    if version != flow.current_input(state,item):
                        raise ValueError("计算前输入已改变：" + item["path"])
                    execution_inputs[item["path"]] = version
            for name in declared:
                path, rel = agent_tools.resolve_workspace_path(ctx.project_path,name)
                before[rel] = flow.inspect_file(ctx.project_path,rel)["sha"] if path.exists() else None
            parsed = ({"ok":False, "error":dispatch_error} if dispatch_error else
                      json.loads(agent_tools.execute_tool(ctx,step["tool"],step.get("args",{}))))
            if parsed.get("ok") and declared:
                for rel,old in before.items():
                    path,_ = agent_tools.resolve_workspace_path(ctx.project_path,rel)
                    if not path.is_file():
                        continue
                    record = flow.inspect_file(ctx.project_path,rel)
                    if record["bytes"] and record["sha"] != old:
                        observed[rel] = dict(path=rel,sha=record["sha"],step=step["id"],call=call_id,run=run.identity,tool=step["tool"])
                missed = sorted(set(before)-observed.keys())
                if missed:
                    parsed.update(ok=False,error="声明产物未生成新版本："+"、".join(missed))
        with run.transaction(owned=True) as (db, current):
            tool_permissions.check(db, guarded.who, ticket)
            if current.get("toolInflight") != call_id:
                raise tool_permissions.ToolDenied("目标工具调用状态已变更")
            agent_tools.apply_artifacts(
                db,
                run.chat,
                run.identity,
                run.lease,
                figures=ctx.figures,
                notebooks=None,
                file_changes=ctx.file_changes,
                manuscripts=ctx.manuscripts,
                delegations=ctx.delegations,
            )
            if ctx.notebooks:
                db.execute("CREATE TABLE IF NOT EXISTS goal_notebooks(goal TEXT REFERENCES research_goals(id),name TEXT,content TEXT,PRIMARY KEY(goal,name))")
                db.executemany("INSERT OR REPLACE INTO goal_notebooks VALUES(?,?,?)",[(run.identity,k,v) for k,v in ctx.notebooks.items()])
            if bound:
                flow.tool_receipt(current,step,call_id,ctx,parsed)
                if parsed.get("ok") and observed:
                    current.setdefault("contractArtifacts",{}).update(observed)
            team.collect(current, step, parsed)
            performance.admit(current, step, call_id, parsed)
            _record_step(current, step, call_id, parsed, executionInputs=execution_inputs)
            current["toolInflight"] = None
            tool_permissions.complete(db, guarded.who, ticket)
            if current["spec"].get("researchAction"):
                incomplete=parsed.get("designStatus")=="needs_input"
                current["status"]="complete" if parsed.get("ok") and not incomplete else "blocked"
                reason=("待补充实验设计："+", ".join(parsed.get("missingFields",[]))) if incomplete else parsed.get("error","")
                store.event(current,"工具结束",{"status":current["status"],"reason":reason})
                return "halt"
    except tool_permissions.ToolDenied as error:
        with run.edit(owned=True) as current:
            if current.get("toolInflight") == call_id:
                consent.declined(current, step, str(error))
        return "halt"
    return "tool"


def perform_joint(run, state, single):
    step,ticket,call,source=single
    try:
        joint.perform(consent.GuardedCall(run,ticket),step,state,call,source)
    except tool_permissions.ToolDenied as error:
        with run.edit(owned=True) as current:consent.declined(current,step,str(error))
        return "halt"
    return "tool"


def reserve_single(db,run,state):
    paused_ids = {k for k, v in (state.get("nodeStates") or {}).items() if v == "paused"}
    pick_idx = next(
        (
            idx
            for idx, cand in enumerate(state["pending"])
            if graph.runnable(state, cand)
        ),
        None,
    )
    if pick_idx is None:
        if not goal_plan.agent_mode(state) and not goal_plan.unavailable_nodes(state):
            raise Busy("前驱子任务尚未完成")
        state["status"] = "paused" if paused_ids else "blocked"
        return "halt"
    step=state["pending"][pick_idx]
    from workbench.tool_capabilities import check
    check(step["tool"], run.project.path)
    outcome,ticket=consent.admit(db,run,state,step)
    if outcome!="run":return outcome
    state["pending"].pop(pick_idx)
    if goal_plan.agent_mode(state):
        call_id = consent.action_identity(state,step)
        state["inflightNodes"] = {call_id: step}
        state["toolInflight"] = call_id
        store.event(state, "工具派发", {"id": step["id"], "tool": step["tool"], "call": call_id})
        return step, ticket, call_id
    if joint_plan.joint(state):
        source=files.reread(run.project,state["inputs"][0])
        return step,ticket,joint.reserve(state,step),source
    if step["tool"] in ("table","chart"):
        graph.prepare_file(run.project,state,step,ticket)
        return "prepared"
    legacy_step(run.project,state,step)
    tool_permissions.complete(db,tool_permissions.scope(run.chat,run.lease),ticket)
    return "tool"


def legacy_step(project,state,step):
    graph.serial(project,state,step)


def _is_agent_run(run):
    with run.project.transaction() as db:
        row = db.execute("SELECT state FROM research_goals WHERE id=? AND chat=?", (run.identity, run.chat)).fetchone()
        return bool(row and goal_plan.agent_mode(json.loads(row[0])))


class MissingTeamInput(ValueError):
    """The proposed completion lacks current evidence for a selected file."""


def _read_receipts(state, evidence):
    receipts = dict(state.get("leadInputReceipts", {}))
    for event in state["events"]:
        detail = event["detail"]
        if event["kind"] != "工具" or detail.get("tool") != "sciauto_read_file" or detail["id"] not in evidence:
            continue
        result = detail["result"]
        if result.get("ok") and not result.get("error"):
            receipts[result.get("path")] = result.get("sourceSha256")
    return receipts


def _input_hashes(run, ref, read):
    raw = read(ref["path"]) if read else None
    if raw is not None:
        return {hashlib.sha256(raw).hexdigest()}
    if "key" in ref:
        # Selection binds normalized UTF-8 text. The read receipt hashes the bytes, including any BOM.
        text = files.reread(run.project,ref)
        return {ref["sha"], hashlib.sha256(text.encode("utf-8-sig")).hexdigest()}
    return set()


def _require_team_inputs(run, state, evidence):
    if not state.get("teamReason") or not state["inputs"]:
        return
    receipts = _read_receipts(state,evidence)
    read = _staged_reader(run,state)
    for ref in state["inputs"]:
        if receipts.get(ref["path"]) not in _input_hashes(run,ref,read):
            raise MissingTeamInput("缺少与当前附件版本匹配的读取回执。请先让主模型读取附件并引用读取步骤，或改用可读取的文件格式。")


def _team_report(state):
    lines = ["## 协作意见（仅基于目标描述）", "子模型未获附件或工程文件，意见需另行核实。", ""]
    if state.get("teamSameModel"):
        lines.extend(["各路使用同一模型型号，不能视为跨模型复核。", ""])
    for opinion in state["teamOpinions"]:
        lines.extend([f"### {opinion['role']} · {opinion['label']} (`{opinion['model']}`)", opinion["summary"], ""])
    if state.get("leadInputReceipts"):
        lines.extend(["## 主模型附件投递回执", "投递记录仅说明材料已随请求发送，内容仍需核查。"])
        lines.extend(f"- {path} · SHA-256 {sha}" for path,sha in state["leadInputReceipts"].items())
    return lines


def _evidence_lines(state,evidence):
    grouped = bool(state.get("teamOpinions"))
    cited = set(evidence) - ({"team"} if grouped else set())
    if cited:
        yield "## 工具执行回执" if grouped else "## 已验证子任务与证据链"
    for event in state["events"]:
        detail = event["detail"]
        if event["kind"] != "工具" or detail.get("id") not in cited:
            continue
        result = detail["result"]
        if grouped and detail["tool"] == "sciauto_read_file":
            result = {k:result[k] for k in ("ok","path","sourceSha256","startLine","endLine","contentTruncated") if k in result}
        yield f"- **{detail['id']}** (`{detail['tool']}`): `{json.dumps(result,ensure_ascii=False)[:600]}`"


class ContractExportError(OSError):
    """The completed model turn has no publishable, verified bundle."""


def _finish_agent_goal(run, state, item):
    evidence = item.get("evidence")
    if not isinstance(evidence, list) or not evidence or not set(evidence) <= set(state["done"]):
        raise ValueError("终稿缺少有效的已执行子任务依据")
    if team.incomplete(state) or ("teamRoutes" in state and "team" not in evidence):
        raise ValueError("独立分析与审校必须均成功，并在终稿中引用 team")
    _require_team_inputs(run,state,evidence)
    summary = str(item.get("summary") or "").strip()[:2000]
    if not summary:
        raise ValueError("请提供目标完成总结")
    contract_id = (state.get("spec") or {}).get("contract")
    required = set(state["tasks"]) - (set() if contract_id else set(state.get("skippedNodes", ())))
    if required != set(state["done"]):
        raise ValueError("仍有未成功执行的子任务")
    latest = {e["detail"]["id"]:e["detail"].get("result", {}) for e in state["events"] if e["kind"]=="工具"}
    if any(key not in latest or latest[key].get("ok") is False or latest[key].get("error") for key in required):
        raise ValueError("未收到全部成功工具回执")
    if contract_id:
        from workbench import research_contracts
        from workbench import researchflow_evidence as flow
        if set(state["tasks"]) != set(state["done"]):
            raise ValueError("仍有未执行子任务")
        success = {e["detail"]["id"] for e in state["events"] if e["kind"]=="工具"
                   and e["detail"]["result"].get("ok") is not False and not e["detail"]["result"].get("error")}
        if not set(evidence) <= success:
            raise ValueError("结项引用了失败或未执行的工具")
        read_staged = _staged_reader(run, state)
        from workbench import manuscript_io, metric_evidence
        import hashlib
        checked_state=state
        if contract_id=="release":
            refs=flow.versions(state)
            def admitted(path):
                if not isinstance(path,str) or path not in refs:
                    raise ValueError("投稿清单与正文须在本轮输入或已产生的回执中")
                data=read_staged(path) if read_staged else None
                if data is None: data=manuscript_io.preview(run.project.path,path,"release")[2]
                if hashlib.sha256(data).hexdigest()!=refs[path]: raise ValueError("投稿来源已换版："+path)
                return data
            name=item.get("releaseManifest") or state.get("spec",{}).get("releaseManifest")
            raw_manifest=admitted(name)
            from workbench import manuscript_scope
            manifest=manuscript_scope.parse_manifest(raw_manifest)
            integrity_inputs,manifest_sha=manuscript_scope.supplemental_inputs(run.project.path,manifest,hashlib.sha256(raw_manifest).hexdigest(),admitted)
            checked_state={**state,**{k:manifest.get(k) for k in ("claimInventory","figuresManifest","contributions","protocol")},
                           "manuscriptPath":manifest.get("manuscriptPath"), "manifestSha":manifest_sha,
                           "manuscriptText":admitted(manifest.get("manuscriptPath")).decode("utf-8-sig")}
        lease = getattr(run, "lease", None)
        chat_id = getattr(run, "chat", "")
        ctx = agent_tools.ToolContext(
            project_path=run.project.path,
            lease=lease,
            chat_id=chat_id,
            job_id="",
            guard=(lambda: run.project.check(lease)) if lease is not None else (lambda: None),
        )
        ctx.host_project=run.project
        check = research_contracts.validate_contract_completion(run.project.path,contract_id,checked_state,read_staged=read_staged, review_ctx=ctx, document_reader=admitted if contract_id=="release" else None, integrity_inputs=integrity_inputs if contract_id=="release" else None,
                                      evidence_resolver=lambda ref:metric_evidence.assessment(ctx,ref,"reproduction"),
                                      protocol_resolver=lambda ref:metric_evidence.frozen_protocol(ctx,ref))
        if not check["ok"]:
            raise ValueError("科研契约完成条件尚未满足：" + "；".join(check["missing"]))
        if not all(r["step"] in evidence for r in state["contractArtifacts"].values()):
            raise ValueError("结项缺少产物创建步骤")
        review = flow.review_record(state,research_contracts.RESEARCHFLOW_CONTRACTS[contract_id],evidence)
    lines = [
        f"# 目标执行报告：{state['objective']}",
        "",
        "## 核心结论",
        summary,
        "",
    ]
    if state.get("teamOpinions"):
        lines.extend(_team_report(state))
    lines.extend(_evidence_lines(state,evidence))
    if contract_id:
        lines.extend(["","## 独立评审意见（模型输出）"])
        for opinion in review["reviews"]:
            lines.extend([f"### {opinion['specialistId']}",opinion["summary"],""])
        if review["idea"]:
            lines.append("MVE 设计卡状态：" + review["idea"]["mve"]["resultStatus"])
    report_body = "\n".join(lines) + "\n"
    report_name = f"goal-{state['id'][:12]}-{goal_artifacts.digest(report_body)[:8]}.md"
    saved = files.publish(run.project, report_name, report_body)
    saved["summary"] = summary[:300]
    if contract_id:
        record = flow.run_record(run.project.path,state,evidence,saved,review,read_staged=read_staged)
        try:
            bundle = research_contracts.export_evidence_bundle(run.project.path,
                f"releases/goal-{state['id']}-evidence-v2.zip",contract=contract_id,run_record=record,read_staged=read_staged)
            if not bundle.get("selfVerified") or not bundle.get("ok"):
                raise ValueError("包清单或摘要复核失败")
        except Exception as exc:
            raise ContractExportError("复现包发布失败："+str(exc)) from exc
        state["outputs"]["evidenceBundle"] = bundle
    state["outputs"]["report"] = saved
    if state.get("teamOpinions"):
        state["teamSummary"] = summary
    state["checked"] = True
    unused = [k for k in state["tasks"] if k not in state["done"]]
    state["status"] = "complete"
    store.event(state, "完成", {"summary": summary[:500], "evidence": evidence, "report": saved, "unexecuted": unused})


def _planner_inputs(body, state, read_staged, root):
    """Only the selected lead may receive staged attachments. Delegates remain objective-only."""
    from local_official_inputs import official_blocks
    _check_goal_pages(state.get("objective"))
    remaining = set(state["stagedInputs"])
    delivered = {}

    def checked(path):
        data = read_staged(path)
        delivered[path] = hashlib.sha256(data).hexdigest()
        remaining.discard(path)
        return data

    blocks = official_blocks(list(state["stagedInputs"].values()), checked, root=root)
    if blocks:
        message = body["messages"][-1]
        message["content"] = [{"type":"text", "text":message["content"]}, *blocks]
    # Keep receipt checks for every attachment, including formats consumed only by tools.
    for path in remaining:
        read_staged(path)
    return delivered if blocks else {}


def _reserve_decision(state, body):
    state["requests"] += 1
    store.event(state, "请求", {"number": state["requests"], "maxOutputTokens": body["max_tokens"]})


def _prepare_decision(run):
    delivered = {}
    with run.edit(owned=True) as state:
        limit = int(state["spec"].get("maxRequests", 16))
        if state["requests"] >= limit:
            state["status"] = "budget"
            store.event(state, "额度耗尽", {"requests": state["requests"]})
            return None
        read_staged = _staged_reader(run, state)
        body = model_runner.planning_body(state)
        extract = read_staged and body.get("sciautoFinalOnly")
        if not extract:
            if read_staged:
                for rel in state["stagedInputs"]:
                    read_staged(rel)
            _reserve_decision(state, body)
    if extract:
        # Do not hold a SQLite write lock while parsing papers. Re-check before dispatch.
        delivered = _planner_inputs(body, state, read_staged, run.project.path)
        with run.edit(owned=True) as current:
            if current != state:
                raise Busy("附件解析期间目标已变更，请核对后重试")
            _reserve_decision(current, body)
    return body, delivered


def decide_agent(library, run):
    prepared = _prepare_decision(run)
    if prepared is None:
        return "budget"
    body, delivered = prepared
    receipt = Round()
    receipt.usage = {}
    try:
        answer = model_runner.infer(library, run, body, receipt)
    except Exception:
        if receipt.message_complete:
            with run.edit(owned=True) as state:
                state["inflight"] = False
        raise
    reason, blocks = answer
    text = "".join(block["text"] for block in blocks if block["type"] == "text")
    with run.edit(owned=True) as state:
        state["inflight"] = False
        store.event(state, "模型返回", {"stop": reason, "usage": receipt.usage})
        if reason != "end_turn" or any(b["type"]=="tool_use" for b in blocks):
            state["status"] = "blocked"
            store.event(state, "无法继续", {"reason":"主模型未返回完整决策，请缩小目标或调整输出上限后重试。"})
            return "blocked"
        if state.get("teamOpinions"):
            state["leadInputReceipts"] = delivered
        try:
            item = goal_plan.response_object(text)
            if item.get("complete") is True:
                _finish_agent_goal(run, state, item)
            elif isinstance(item.get("blocked"), str) and item["blocked"].strip():
                state["status"] = "blocked"
                store.event(state, "无法继续", {"reason": item["blocked"][:320]})
            else:
                tasks, actions = goal_plan.decode(item, state)
                state["tasks"], state["pending"] = tasks, actions
                store.event(state, "计划", {"tasks": tasks, "run": actions})
        except MissingTeamInput as err:
            state["status"] = "blocked"
            store.event(state,"无法继续",{"reason":str(err)})
        except ContractExportError as err:
            state["pendingExport"] = {"summary":item["summary"],"evidence":item["evidence"]}
            state["status"] = "failed"
            store.event(state,"复现包发布失败",{"reason":str(err),"status":"failed"})
        except (ValueError, KeyError, TypeError) as err:
            return model_runner.rejected(state, err)
        return state["status"]


def execute(library, run):
    agent = _is_agent_run(run)
    while True:
        library.live.check()
        action = next_step(run, library=library)
        if action=="halt":return
        if action=="await":sleep(.15)
        if action == "model":
            outcome = decide_agent(library, run) if agent else model_runner.decide(library, run)
            if outcome in ("complete","blocked","budget","failed"):
                return


def failure(run, error):
    try:
        with run.transaction(owned=True) as (db,state):
            state["status"] = "unknown" if store.outstanding(state) else "failed"
            turn_permission.settle(db,run.identity,"stopped")
            store.event(state,"中止",{"status":state["status"],"reason":str(error)[:240]})
    except (PermissionError,Busy):
        pass


def worker(library, key, chat, identity):
    with library.selected(key) as (project,lease,_):
        run = store.Run(project,lease,chat,identity,notify=getattr(library, "_publish_event", None))
        try:
            execute(library,run)
        except Exception as error:
            failure(run,error)
