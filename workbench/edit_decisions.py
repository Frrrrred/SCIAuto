"""Actor-scoped snapshots of the evidence actually visible when an edit was requested."""
import hashlib
import json

DDL = """CREATE TABLE IF NOT EXISTS edit_decisions(
    job TEXT, call TEXT, actor TEXT, generation INTEGER, chat TEXT, request TEXT,
    status TEXT, preimage TEXT, postimage TEXT, permission TEXT, PRIMARY KEY(job,call))"""


def digest(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def read_inputs(messages):
    tools, visible = {}, {}
    for message in messages:
        blocks = message.get("content",[])
        if not isinstance(blocks,list):
            continue
        for block in blocks:
            if block.get("type")=="tool_use":
                tools[block.get("id")] = (block.get("name"),block.get("input",{}).get("path"))
            elif block.get("type")=="tool_result" and not block.get("is_error"):
                name,path = tools.get(block.get("tool_use_id"),(None,None))
                if name!="sciauto_read_file" or not path:
                    continue
                try:
                    raw=block["content"]
                    if isinstance(raw,list): raw="".join(x["text"] for x in raw if x.get("type")=="text")
                    result=json.loads(raw)
                    content=result.get("text",result.get("content"))
                    if not isinstance(content,str):continue
                    if result.get("sourceSha256") and result.get("startLine")==1 and result.get("endLine")==result.get("totalLines"):
                        lines=content.split("\n")
                        if not all(line.startswith(f"{i}: ") for i,line in enumerate(lines,1)):continue
                        lines=[line.partition(": ")[2] for line in lines]
                        for sep in ("\n","\r\n"):
                            for suffix in ("",sep):
                                candidate=sep.join(lines)+suffix
                                if digest(candidate)==result["sourceSha256"]:
                                    visible[path]=candidate
                    elif not result.get("sourceSha256"):
                        visible[path]=content
                except (ValueError,KeyError,TypeError,AttributeError):
                    continue
    return visible


def record_request(db,task,model,body,blocks):
    for block in blocks:
        if block.get("type")!="tool_use" or block.get("name")!="sciauto_edit_file":
            continue
        request=dict(model=model,schemas=body.get("tools",[]),files=read_inputs(body.get("messages",[])),
                     args=block.get("input",{}),prompt=task.user_draft or task.prompt,
                     messageDigest=digest(json.dumps(body.get("messages",[]),sort_keys=True,ensure_ascii=False)))
        db.execute(DDL)
        db.execute("INSERT OR IGNORE INTO edit_decisions(job,call,actor,generation,chat,request,status) VALUES(?,?,?,?,?,?,'requested')",
                   (task.id,block["id"],task.lease.sid,task.lease.generation,task.chat,json.dumps(request,ensure_ascii=False)))


def edit_outcome(ctx,status,before,after=None):
    project=getattr(ctx,"host_project",None)
    if project is None or not getattr(ctx,"call_id",None) or not getattr(ctx,"lease",None):
        return
    from contextlib import nullcontext
    bound=getattr(ctx,"bound_db",None)
    with (nullcontext(bound) if bound is not None else project.transaction(write=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='edit_decisions'").fetchone():
            return
        args=(ctx.job_id,ctx.call_id,ctx.lease.sid,ctx.lease.generation,ctx.chat_id)
        row=db.execute("SELECT request FROM edit_decisions WHERE job=? AND call=? AND actor=? AND generation=? AND chat=?",args).fetchone()
        if not row:return
        request=json.loads(row[0])
        path=request["args"].get("path")
        visible=request["files"].get(path)
        # Keep only bytes the caller had already read. A truncated preview cannot authorize a full-file benchmark.
        if not isinstance(visible,str) or before.decode("utf-8-sig")!=visible:
            status="incomplete_visibility"
        from . import tool_permissions
        who=tool_permissions.scope(ctx.chat_id,ctx.lease)
        policy=tool_permissions.policy(db,who,"sciauto_edit_file")
        permission=dict(role=ctx.lease.role,actorScope=digest(str(ctx.lease.sid)),generation=ctx.lease.generation,
                        preset=tool_permissions.recorded_preset(db,who),policy=policy,
                        mode=getattr(ctx,"_last_eff_static_mode",None),ticket=getattr(ctx,"_last_has_approved_ticket",None))
        db.execute("""UPDATE edit_decisions SET status=?,preimage=?,postimage=?,permission=?
                      WHERE job=? AND call=? AND actor=? AND generation=? AND chat=? AND status='requested'""",
                   (status,digest(before.decode("utf-8-sig")),after.decode("utf8") if after and status=="fixed" else None,
                    json.dumps(permission),*args))


def episodes(ctx):
    project=getattr(ctx,"host_project",None)
    if not project or not ctx.lease or not ctx.chat_id:return []
    from contextlib import nullcontext
    bound=getattr(ctx,"bound_db",None)
    with (nullcontext(bound) if bound is not None else project.transaction()) as db:
        project.authorize(db,ctx.lease,"read")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='edit_decisions'").fetchone():return []
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='conversation_tool_events'").fetchone():return []
        rows=db.execute("""SELECT d.job,d.call,d.request,d.status,d.preimage,d.postimage,d.permission
            FROM edit_decisions d JOIN jobs j ON j.id=d.job AND j.chat=d.chat AND j.actor=d.actor AND j.generation=d.generation
            JOIN conversation_tool_events e ON e.job=d.job AND e.callId=d.call AND e.terminal=1 AND e.tool='sciauto_edit_file'
            WHERE d.actor=? AND d.generation=? AND d.chat=? AND
                ((d.status='failed' AND e.kind='error') OR (d.status='fixed' AND e.kind='result'))
            ORDER BY d.rowid""",(ctx.lease.sid,ctx.lease.generation,ctx.chat_id)).fetchall()
    failures,found={},[]
    for job,call,raw,status,preimage,postimage,permission in rows:
        doc=json.loads(raw)
        path=doc["args"].get("path")
        key=(job,path,preimage)
        if status=="failed":failures.setdefault(key,[]).append((call,doc,permission))
        elif status=="fixed" and postimage is not None:
            for original,request,rights in failures.pop(key,[]):
                from . import manuscript_io
                try:
                    for name in request["files"]: manuscript_io.check_path(ctx.project_path,name,write=False)
                except (OSError,ValueError,PermissionError):continue
                stable=digest(json.dumps([job,original,call]))
                evidence=dict(episode=stable,job=job,failedCall=original,fixedCall=call,model=request["model"],
                              messageDigest=request["messageDigest"],schemas=request["schemas"],permission=json.loads(rights),path=path,
                              fileVersions={k:digest(v) for k,v in request["files"].items()})
                found.append(dict(episode=stable,prompt=request["prompt"],decision=evidence,
                                  initial_files=request["files"],oracle_files={path:postimage}))
    return found
