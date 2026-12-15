"""Move a selected, quiescent project using one saved, strictly checked SSH profile."""
import base64
from contextlib import ExitStack
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import re
import os
import tempfile
from types import SimpleNamespace

import local_project_migration as migration
import local_ssh
import local_ssh_transport
import slurm_policy
from local_subagents import token
from workbench.project import Busy
from workbench.turns import exists
from workbench import slurm_observations

LIMIT=16*1024*1024
SCHEMA="""CREATE TABLE IF NOT EXISTS remote_copies(
    source TEXT NOT NULL, profile TEXT NOT NULL, intent TEXT NOT NULL UNIQUE,
    owner_key TEXT NOT NULL, reader_key TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(source,profile))"""
RECORDS={"project_memory":"filename,version,modified,fields"}
DOWNLOADS={"read":"result.json","reader-read":"result.json","gpu-read":"gpu-result.json","reader-gpu-read":"gpu-result.json"}


def records(db):
    result={}
    for table,fields in RECORDS.items():
        result["memory" if table=="project_memory" else table]=(
            [dict(r) for r in db.execute("SELECT "+fields+" FROM "+table+" ORDER BY 1")] if exists(db,table) else [])
    return result


def snapshot(source, db):
    migration.check_quiet(db)
    with migration.migration_guard(source), tempfile.TemporaryDirectory() as tmp, ExitStack() as handles:
        root=Path(tmp)
        data=root/"files"
        data.mkdir()
        _,inventory=migration.copy_tree(source,data)
        migration.copy_instructions(source,SimpleNamespace(control=root),handles)
        migration.verify_copy(source,data,inventory)
        return pack(source,db,data,root/"AGENTS.md")


def pack(source, db, root, instructions):
    members=sorted(root.rglob("*"))
    if sum(p.stat().st_size for p in members if p.is_file())>LIMIT:
        raise ValueError("单次 SSH 工程文件限 16 MiB")
    files={p.relative_to(root).as_posix():base64.b64encode(p.read_bytes()).decode() for p in members if p.is_file()}
    manifest=dict(records(db),source=source.id,title=source.path.name,
                  directories=[p.relative_to(root).as_posix() for p in members if p.is_dir()])
    if instructions.exists():
        manifest["instructions"]=base64.b64encode(instructions.read_bytes()).decode()
    bundle={"files":files,"manifest":manifest}
    if len(json.dumps(bundle))>2*LIMIT-4096:
        raise ValueError("工程记录超过单次传输上限")
    return bundle


def endpoint_key(row):
    return json.dumps([row["user"],row["hostName"].lower(),row["port"]],separators=(",",":"))


def copy_history(db,project,row):
    # Keep interrupted transfers discoverable. Opening an entry always checks the peer.
    db.execute(SCHEMA)
    has_transfers=exists(db,"remote_transfer")
    rows=db.execute("""SELECT source,intent FROM remote_copies WHERE profile=? AND source LIKE ?
                       ORDER BY rowid DESC""",(endpoint_key(row),project+":%"))
    items=[]
    for source,intent in rows:
        pending=[r[0] for r in db.execute("SELECT item FROM remote_transfer WHERE intent=?",(intent,))] if has_transfers else []
        item=dict(snapshot=source.split(":",1)[1],remoteId=intent,pending="" in pending)
        downloads=list(filter(None,pending))
        if downloads:
            item["downloads"]=downloads
        items.append(item)
    return {"items":items}


def binding(db, project, row, operation):
    db.execute(SCHEMA)
    endpoint=endpoint_key(row)
    db.execute("UPDATE remote_copies SET profile=? WHERE source=? AND profile=?", (endpoint,project,row["version"]))
    args=(project,endpoint)
    row=db.execute("SELECT * FROM remote_copies WHERE source=? AND profile=?",args).fetchone()
    if row is None:
        if operation!="migrate":
            raise FileNotFoundError("请先迁移所选工程")
        db.execute("INSERT INTO remote_copies VALUES(?,?,?,?,?,0,0)",(*args,secrets.token_hex(16),secrets.token_hex(32),secrets.token_hex(32)))
        row=db.execute("SELECT * FROM remote_copies WHERE source=? AND profile=?",args).fetchone()
    return dict(row)


def reader_key(record,grant):
    generation=record["generation"]
    if not record["active"]:
        generation=generation+1 if grant else max(1,generation-1)
    return hmac.new(record["reader_key"].encode(),str(generation).encode(),hashlib.sha256).hexdigest()


def request_for(op, record):
    key=reader_key(record,False) if op.startswith("reader-") else record["owner_key"]
    args={"op":op.removeprefix("reader-"),"credential":key,"intent":record["intent"],"expected":record["generation"]}
    if op=="grant":
        args["reader"]=hashlib.sha256(reader_key(record,True).encode()).hexdigest()
    return args


def check_reply(op,args,reply):
    if op=="migrate":
        manifest=json.dumps(args["manifest"],sort_keys=True,separators=(",",":")).encode("ascii")
        hashes={n:hashlib.sha256(base64.b64decode(data)).hexdigest() for n,data in args["files"].items()}
        if reply["files"]!=hashes or reply["recordsSha256"]!=hashlib.sha256(manifest).hexdigest():
            raise ValueError("远端文件或工程记录摘要不一致")
    if op in DOWNLOADS or op in ("download-artifact", "reader-download-artifact"):
        check_download(op,args,reply)


def check_download(op,args,reply):
    if op.endswith("download-artifact"):
        path=args.get("artifact")
        if not path or reply.get("path")!=path or reply.get("name")!=path.split("/")[-1]:
            raise ValueError("远端返回的文件路径与所选结果不一致")
    if op.endswith("gpu-read") and reply.get("name")!=DOWNLOADS[op]:
        raise ValueError("远端返回的 GPU 产物名称不符")
    role="reader" if op.startswith("reader-") else "owner"
    tag=hashlib.sha256(args["credential"].encode()).hexdigest()[:16]
    if (reply["role"],reply["credentialTag"],reply["generation"])!=(role,tag,args["expected"]):
        raise ValueError("远端工程读取凭证或授权代次不一致")
    raw=base64.b64decode(reply["data"],validate=True)
    if reply["bytes"]!=len(raw) or reply["sha256"]!=hashlib.sha256(raw).hexdigest():
        raise ValueError("远端下载内容摘要不一致")


def check_scope(profile, lease, config, row, source, source_lease, db, record, op):
    profile.authorize(config,lease,"manage")
    local_ssh.selected(config,row["alias"],row["version"])
    source.authorize(db,source_lease,"manage")
    current=binding(config,record["source"],row,op)
    if current!=record:
        raise Busy("工程授权已变化，请刷新")


def _request_args(source, lease, record, op, target, chat):
    args = request_for(op, record)
    if target:
        args.update(target)
    if op.startswith("gpu-") and os.environ.get("SCIAUTO_SLURM_WORKSPACE"):
        args["workspacePrefix"] = os.environ["SCIAUTO_SLURM_WORKSPACE"]
    if chat:
        scope = json.dumps([source.id, lease.sid, lease.generation, chat, record["profile"], record["intent"]],
                           separators=(",", ":"))
        args["sessionScope"] = hmac.new(record["owner_key"].encode(), scope.encode(), hashlib.sha256).hexdigest()
    return args


def _node_proof(args, reply):
    if reply.get("schedulerVerified") is not True:
        return {}
    proof = reply.get("idleCheck") or {}
    if (proof.get("node"),proof.get("partition")) != (args["node"],args["partition"]):
        raise ValueError("现场预检与所选节点不一致")
    idle = proof.get("state") == "IDLE" and proof.get("queueEmpty") is True
    shared = args.get("allowMixed") and proof.get("state") in ("IDLE","MIXED")
    if not (idle or shared) or not reply.get("directory"):
        raise ValueError("未取得完整的节点预检证据")
    return dict(directory=reply["directory"], idleCheck=proof)


def _job_observation(op, args, reply):
    job = str(reply.get("jobId") or "")
    if args.get("jobId") and job != args["jobId"]:
        raise ValueError("回执与所选作业号不一致")
    if reply.get("sessionOwned") is not True or not job:
        return {}
    if not re.fullmatch("[1-9][0-9]*", job):
        raise ValueError("作业号无效")
    state = reply.get("state") or reply.get("status") or "registered"
    if op == "gpu-status" and reply.get("schedulerVerified") is not True:
        state = "unknown"
    return dict(jobId=job, state=str(state))


def _ensure_current(db, lease, chat, attempt):
    if not chat:
        return
    if not db.execute("SELECT 1 FROM slurm_observations WHERE chat=? AND actor=? AND generation=? AND attempt=?",
                      (chat,lease.sid,lease.generation,attempt)).fetchone():
        raise Busy("已有更新的作业操作，请重新查询状态")


def _already_observed(db, lease, row, chat, job):
    return exists(db,"monitored_slurm_jobs") and db.execute(
        """SELECT 1 FROM monitored_slurm_jobs WHERE chat=? AND actor=? AND generation=?
           AND host=? AND version=? AND job=?""",
        (chat,lease.sid,lease.generation,row["alias"],row["version"],job)).fetchone()


def _observe(db, lease, row, op, args, reply, chat, attempt):
    info = dict(host=row["alias"], profileVersion=row["version"])
    if op == "gpu-preflight":
        info.update(_node_proof(args, reply))
    else:
        info.update(_job_observation(op, args, reply))
        if "jobId" in info:
            # A replay recovers a lost first delivery, but is not a new live observation.
            if reply.get("replayed") and _already_observed(db,lease,row,chat,info["jobId"]):
                return reply
            slurm_observations.remember_job(db,chat,lease,row,info["jobId"])
    expiry = slurm_observations.finish(db,chat,lease,attempt,info)
    if op == "gpu-preflight":
        return dict(reply,expiresAt=expiry,schedulerVerified=bool(expiry and info.get("idleCheck")))
    return reply


def scoped_request(profile,lease,row,source,source_lease,record,op,password,target=None,chat=None,attempt=None):
    args = _request_args(source,source_lease,record,op,target,chat)
    # Queries and long-running commands must not monopolize either SQLite writer.
    # Recheck both leases, host version and project binding before publishing a result.
    split = op in ("run", "run-command", "gpu-status", "gpu-preflight", "batch-progress", "storage-info")
    if split:
        with profile.transaction(write=True) as config, source.transaction() as db:
            check_scope(profile, lease, config, row, source, source_lease, db, record, op)
        reply = local_ssh_transport.project_request(row,password,args)
    with profile.transaction(write=True) as config, source.transaction(write=not split or bool(chat)) as db:
        check_scope(profile, lease, config, row, source, source_lease, db, record, op)
        _ensure_current(db,source_lease,chat,attempt)
        if op == "migrate":
            args.update(snapshot(source, db))
        if not split:
            reply = local_ssh_transport.project_request(row,password,args)
        check_reply(op,args,reply)
        if chat:
            reply = _observe(db,source_lease,row,op,args,reply,chat,attempt)
            if reply.get("jobId") and reply.get("sessionOwned") is True and ":" in record["source"]:
                config.execute("""CREATE TABLE IF NOT EXISTS remote_job_copies(
                    project TEXT, chat TEXT, version TEXT, job TEXT, source TEXT,
                    PRIMARY KEY(project,chat,version,job))""")
                config.execute("INSERT OR REPLACE INTO remote_job_copies VALUES(?,?,?,?,?)",
                               (source.id,chat,row["version"],str(reply["jobId"]),record["source"]))
        if op in ("grant","revoke"):
            config.execute("UPDATE remote_copies SET generation=?,active=? WHERE intent=?",
                           (reply["generation"],int(reply["reader"]),record["intent"]))
        return dict(reply,remoteId=record["intent"])


def submit_gpu(library,alias,version,project,node,partition,password,extra=None):
    payload = {"node":node,"partition":partition}
    if isinstance(extra, dict):
        payload.update(extra)
    return remote_action(library,alias,version,project,"gpu-submit",password,payload)


def _job_history(library, project, chat, alias, version, snapshot=None):
    """Only this session's last observations. A live status requires a separate query."""
    with library.profile_scope(None) as (profile, lease), library.remote_source(project) as (source, access):
        with profile.transaction() as config, source.transaction() as db:
            profile.authorize(config,lease,"manage")
            source.authorize(db,access,"manage")
            row = local_ssh.selected(config, alias, version)
            if not db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?", (chat,access.sid)).fetchone():
                raise ValueError("所选任务不属于当前工程与用户")
            jobs = []
            if exists(db, "monitored_slurm_jobs"):
                rows = db.execute("""SELECT job,state,observed FROM monitored_slurm_jobs
                    WHERE chat=? AND actor=? AND generation=? AND host=? AND version=?
                    ORDER BY observed DESC, job""", (chat,access.sid,access.generation,row["alias"],version))
                linked=None
                if snapshot is not None:
                    linked=set()
                    if exists(config,"remote_job_copies"):
                        linked={r[0] for r in config.execute("""SELECT job FROM remote_job_copies
                            WHERE project=? AND chat=? AND version=? AND source=?""",
                            (project,chat,version,project+":"+snapshot))}
                jobs = [dict(jobId=job,state=state,observedAt=int(at*1000)) for job,state,at in rows
                        if linked is None or str(job) in linked]
            return dict(jobs=jobs, source="session-history", schedulerVerified=False)


_RESOURCES = {"script", "gpus", "cpus", "mem", "walltime", "allowMixed", "allowMultiple",
              "batchScript", "batchAttempt", "resumeJob"}


def _job_target(op, job, node, partition, extra):
    if extra is not None and (not isinstance(extra,dict) or not extra.keys() <= _RESOURCES):
        raise ValueError("Slurm 资源选项无效")
    if op in ("preflight","submit"):
        return dict(node=node,partition=partition, **(extra or {}))
    if op == "status" and job == "":
        return {}
    if not isinstance(job,str) or not re.fullmatch("[1-9][0-9]*",job):
        raise local_ssh_transport.InvalidProfile("请指定一个明确的作业号")
    return {"jobId":job}


def slurm_action(library,alias,version,project,chat,op,node,partition,job,password,extra=None):
    token(chat)
    if op == "queue":
        token(project)
        snapshot=extra.get("snapshot") if isinstance(extra,dict) else None
        if snapshot is not None:
            token(snapshot)
        return _job_history(library,project,chat,alias,version,snapshot)
    if op not in ("preflight","submit","status","cancel"):
        raise ValueError("未知 Slurm 操作")
    options=dict(extra) if isinstance(extra,dict) else extra
    snapshot=options.pop("snapshot",None) if isinstance(options,dict) else None
    target = _job_target(op,job,node,partition,options)
    if snapshot is not None:
        target["snapshot"]=snapshot
    return remote_action(library,alias,version,project,"gpu-"+op,password,target,chat)


def snapshot_target(project,op,target,chat=None):
    if not isinstance(target,dict) or "snapshot" not in target:
        return project,target
    if op not in ("migrate","list-artifacts","run-command","download-artifact","fetch-result","storage-info","clear-cache","batch-progress") and not (chat and op.startswith("gpu-")):
        raise ValueError("该操作不支持工程快照")
    options=dict(target)
    snapshot=options.pop("snapshot")
    token(snapshot)
    return project+":"+snapshot,options


def remote_action(library,alias,version,project,op,password,target=None,chat=None):
    permitted=(
        op in DOWNLOADS or op in ("storage-info","clear-cache","batch-progress")
        or op in ("copy-history","migrate","run","run-command","list-artifacts","download-artifact","reader-download-artifact","grant","revoke","gpu-status","fetch-result")
    )
    if not (permitted or (op=="gpu-submit" and target) or (chat and op in ("gpu-preflight","gpu-cancel"))):
        raise ValueError("未知远端工程操作")
    token(project)
    source_key,target=snapshot_target(project,op,target,chat)
    if op in ("storage-info","clear-cache","batch-progress") and source_key==project:
        raise ValueError("请选择工程副本")
    if target is not None:
        allowed={
            "migrate":{"chunked"},"fetch-result":{"artifact"},"clear-cache":{"confirmation"},"batch-progress":{"batchScript"},
            "run-command":{"command","timeoutSec","batchScript","batchAttempt","priorAttempt"}, "download-artifact":{"artifact","path"}, "reader-download-artifact":{"artifact","path"},
            "gpu-preflight":{"node","partition","gpus","cpus","mem","walltime","script","allowMixed","allowMultiple"},
            "gpu-submit":{"node","partition",*_RESOURCES},
            "gpu-status":{"jobId"}, "gpu-cancel":{"jobId"}}
        if not isinstance(target,dict) or not target.keys()<=allowed.get(op,set()):
            raise ValueError("远端工程操作参数无效")
        target=dict(target)
        if op in ("run-command","gpu-submit") and target.keys() & {"batchScript","batchAttempt","priorAttempt","resumeJob"}:
            if source_key==project or not target.get("batchScript") or not target.get("batchAttempt"):
                raise ValueError("请从已同步的副本选择批次脚本")
            token(target["batchAttempt"])
            if target.get("priorAttempt") is not None:
                token(target["priorAttempt"])
            if op=="gpu-submit" and (not chat or {"script","allowMultiple"} & target.keys()):
                raise ValueError("请使用原会话中的批次作业入口")
        if "path" in target:
            target["artifact"]=target.pop("path")
        for key in ("allowMixed","allowMultiple"):
            if key in target and type(target[key]) is not bool:
                raise ValueError("共享与多作业选项需要布尔值")
    if op in ("gpu-preflight","gpu-submit"):
        slurm_policy.compute_node(target["node"])
        slurm_policy.token(target["partition"])
    with library.profile_scope(None) as (profile,lease), library.remote_source(project) as (source,source_lease):
        with source.transaction() as db:
            source.authorize(db,source_lease,"manage")
        with profile.transaction(write=True) as db:
            profile.authorize(db,lease,"manage")
            row=local_ssh.selected(db,alias,version)
            if op=="copy-history":
                return copy_history(db,source.id,row)
            if chat and source_key==project and (target or {}).get("jobId") and exists(db,"remote_job_copies"):
                linked=db.execute("""SELECT source FROM remote_job_copies WHERE project=? AND chat=?
                    AND version=? AND job=?""",(project,chat,version,target["jobId"])).fetchone()
                if linked and linked[0].startswith(project+":"):
                    token(linked[0].split(":",1)[1])
                    source_key=linked[0]
            record=binding(db,source_key,row,op)
            if op=="clear-cache" and any(r["pending"] for r in copy_history(db,project,row)["items"]):
                raise Busy("还有未完成的同步，请先继续同步后再清理")
        if op=="fetch-result" or (op=="migrate" and target and target.get("chunked") is True):
            from local_remote_blocks import Transfer
            if source_key==source.id:
                raise ValueError("请选择工程副本")
            item=target.get("artifact") if op=="fetch-result" and target else ""
            if op=="fetch-result" and (not isinstance(item,str) or not item):
                raise ValueError("请选择远程文件")
            return Transfer(profile,lease,row,source,source_lease,record,password,item).step()
        attempt=None
        legacy=op=="gpu-submit" and chat is None
        if legacy:
            # Older clients carry no chat ID. Give that desktop session its own visible project chat.
            raw=json.dumps([source.id,source_lease.sid,source_lease.generation,record["intent"]]).encode()
            chat=hmac.new(library.member_key,raw,hashlib.sha256).hexdigest()[:32]
            target=dict(target,legacyClient=True)
        if chat:
            attempt=secrets.token_hex(16)
            with source.transaction(write=True) as db:
                source.authorize(db,source_lease,"manage")
                if legacy:
                    db.execute("INSERT OR IGNORE INTO chats(id,actor) VALUES(?,?)",(chat,source_lease.sid))
                slurm_observations.begin(db,chat,source_lease,attempt)
        reply=scoped_request(profile,lease,row,source,source_lease,record,op,password,target,chat,attempt)
        return dict(reply,chatId=chat) if legacy else reply
