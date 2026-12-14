"""Session-scoped subagent snapshots, revision polling and control."""
import hashlib
import json


def _lane_access(request, act, cursor):
    import local_tool_permissions
    from workbench import parallel_subagents

    project, lease, jobs = request.selected
    args, chat_id, ws = request.args, request.chat_id, request.ws
    revision = None
    if act == "list" and args.get("chat"):
        with project.transaction() as db:
            jobs._chat(db, lease, chat_id)
            project.authorize(db, lease, "read")
        revision = parallel_subagents.lane_revision(ws, chat_id, cursor.partition(":")[0] or None)
    with project.transaction() as db:
        project.authorize(db, lease, "read" if act in ("list", "matrix") else "write")
        runs = set()
        if args.get("chat"):
            jobs._chat(db, lease, chat_id)
            runs = local_tool_permissions.permissions.session_run_ids(db, chat_id, lease, "") - {""}
    return revision, runs

def _active_lane(request, act, lanes):
    from workbench import parallel_subagents

    args, job_id = request.args, lanes["jobId"]
    target = str(args.get("target") or "")
    if not any(lane["childId"] == target and lane["status"] in ("running", "queued") for lane in lanes["lanes"]):
        raise ValueError("该子任务已结束或不属于当前作业")
    if act == "stop":
        return parallel_subagents.stop_subagent(job_id, target=target, require_active=True)
    return parallel_subagents.steer_subagent(
        job_id, target=target, instruction=str(args.get("instruction") or ""), require_active=True,
    )

def _lane_snapshot(request, act, runs, profiles, revision, job_id):
    from workbench import parallel_subagents

    ws = request.ws
    lanes = parallel_subagents.get_swimlane_snapshot(job_id, ws) if job_id else parallel_subagents.latest_lane_snapshot(ws, runs)
    matrix = parallel_subagents.build_consensus_matrix([lane for lane in lanes["lanes"] if lane["status"] == "completed"])
    if act in ("stop", "steer"):
        return _active_lane(request, act, lanes)
    if act == "matrix":
        return matrix
    public = [{
        "name": p.name, "model": p.model, "maxRounds": p.max_rounds, "maxTokens": p.max_tokens,
        "writeScope": p.write_scope, "evidencePolicy": p.evidence_policy, "sha256": p.profile_sha256,
    } for p in profiles.values()]
    return {"profiles": public, "swimlanes": lanes, "matrix": matrix, "revision": revision}

def handle_subagents(request):
    from workbench import subagent_profiles

    args, lease, ws = request.args, request.selected[1], request.ws
    act, cursor = str(args.get("action") or "list"), str(args.get("afterRevision") or "")
    revision, runs = _lane_access(request, act, cursor)
    job_id = str(args.get("jobId") or "")
    if job_id and job_id not in runs:
        raise ValueError("该作业不属于当前会话")
    profiles = subagent_profiles.load_profiles(ws) if act == "list" else {}
    if revision is not None:
        grant = [request.target_key, request.chat_id, job_id, lease.sid, lease.generation,
                 sorted(runs), sorted(p.profile_sha256 for p in profiles.values())]
        revision += ":" + hashlib.sha256(json.dumps(grant).encode()).hexdigest()
        if revision == cursor:
            return {"unchanged": True, "revision": revision}
    return _lane_snapshot(request, act, runs, profiles, revision, job_id)
