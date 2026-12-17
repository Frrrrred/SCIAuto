"""Move a selected, quiescent project using one saved, strictly checked SSH profile."""
import base64
from contextlib import ExitStack
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import tempfile
from types import SimpleNamespace

import local_project_migration as migration
import local_ssh
import local_ssh_transport
import remote_verification
from local_subagents import token
from workbench.project import Busy
from workbench.turns import exists

LIMIT=16*1024*1024
SCHEMA="""CREATE TABLE IF NOT EXISTS remote_copies(
    source TEXT NOT NULL, profile TEXT NOT NULL, intent TEXT NOT NULL UNIQUE,
    owner_key TEXT NOT NULL, reader_key TEXT NOT NULL, generation INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(source,profile))"""
RECORDS={"project_memory":"filename,version,modified,fields"}
DOWNLOADS={"read","reader-read"}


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
    # Preserve existing direct bindings. Identical private addresses behind
    # different jump hosts can refer to completely different workstations.
    endpoint = [row["user"], row["hostName"].lower(), row["port"]]
    if row.get("proxyJump"):
        endpoint.append(row["proxyJump"])
    return json.dumps(endpoint, separators=(",", ":"))


def copy_history(db,project,row):
    # Keep interrupted transfers discoverable. Opening an entry always checks the peer.
    from local_remote_blocks import upload_status
    db.execute(SCHEMA)
    has_transfers=exists(db,"remote_transfer")
    endpoint = endpoint_key(row)
    legacy = endpoint if row.get("proxyJump") else local_ssh.execution_version(row)
    rows=db.execute("""SELECT source,intent FROM remote_copies WHERE profile IN (?,?) AND source LIKE ?
                       ORDER BY rowid DESC""",(endpoint,legacy,project+":%"))
    items=[]
    for source,intent in rows:
        pending=[r[0] for r in db.execute("SELECT item FROM remote_transfer WHERE intent=?",(intent,))] if has_transfers else []
        item=dict(snapshot=source.split(":",1)[1],remoteId=intent,**upload_status(db, intent))
        downloads=list(filter(None,pending))
        if downloads:
            item["downloads"]=downloads
        items.append(item)
    return {"items":items}


def binding(db, project, row, operation, *, expected_id=None, protect_existing=False):
    db.execute(SCHEMA)
    endpoint=endpoint_key(row)
    if not row.get("proxyJump"):
        db.execute("UPDATE remote_copies SET profile=? WHERE source=? AND profile=?",
                   (endpoint,project,local_ssh.execution_version(row)))
    args=(project,endpoint)
    row=db.execute("SELECT * FROM remote_copies WHERE source=? AND profile=?",args).fetchone()
    if expected_id and (not row or row["intent"] != expected_id):
        raise Busy("同步副本与已确认的远端身份不符，请刷新记录")
    if row and protect_existing:
        from local_remote_blocks import upload_status
        status = upload_status(db, row["intent"])
        if not status["pending"] and not status.get("invalidated"):
            raise Busy("该副本已登记，请刷新历史核对远端文件")
    if row is None:
        if operation!="migrate":
            raise FileNotFoundError("请先迁移所选工程")
        if ":" in project and db.execute("SELECT 1 FROM remote_copies WHERE source=?", (project,)).fetchone():
            raise Busy("该次同步已绑定其他主机，请新建同步")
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
    role="reader" if op.startswith("reader-") else "owner"
    tag=hashlib.sha256(args["credential"].encode()).hexdigest()[:16]
    if (reply["role"],reply["credentialTag"],reply["generation"])!=(role,tag,args["expected"]):
        raise ValueError("远端工程读取凭证或授权代次不一致")
    raw=base64.b64decode(reply["data"],validate=True)
    if reply["bytes"]!=len(raw) or reply["sha256"]!=hashlib.sha256(raw).hexdigest():
        raise ValueError("远端下载内容摘要不一致")
    if args.get("expectedSha256") and reply["sha256"] != args["expectedSha256"]:
        raise Busy("远程文件与本轮核验的结果版本不一致，未取回。")


def check_scope(profile, lease, config, row, source, source_lease, db, record, op):
    profile.authorize(config,lease,"manage")
    local_ssh.check_execution(config, row)
    source.authorize(db,source_lease,"manage")
    current=binding(config,record["source"],row,op)
    if current!=record:
        raise Busy("工程授权已变化，请刷新")


def _command_key(args):
    # Disjoint from file transfer IDs (32 hex characters), including on older clients.
    return "command:" + args["intent"]


def _command_digest(data):
    return hashlib.sha256(json.dumps([data.get("command"), data.get("timeoutSec")]).encode()).hexdigest()


def _write_command(config, args, state):
    config.execute("INSERT OR REPLACE INTO remote_transfer(intent,item,state) VALUES(?,'',?)",
                   (_command_key(args), json.dumps(state)))


def _reserve_command(config, args):
    from local_remote_blocks import load
    if load(config, "batch:" + args["intent"], ""):
        raise Busy("上次批次计算状态未知，请先刷新断点核对回执。")
    prior = load(config, _command_key(args), "")
    if prior and prior["state"] != "finished":
        raise Busy("上次普通脚本的状态未知，请先刷新文件核对回执。")
    if "batchAttempt" in args:
        config.execute("INSERT INTO remote_transfer(intent,item,state) VALUES(?,'',?)",
                       ("batch:" + args["intent"], json.dumps(remote_verification.contract(args))))
        return
    if "commandAttempt" not in args:
        return
    previous = prior and prior["attempt"]
    attempt = args["commandAttempt"]
    if args.get("priorCommand") != previous or attempt == previous:
        raise Busy("上次操作编号已变化，请刷新文件后重新确认。")
    _write_command(config, args, dict(state="unknown", attempt=attempt, digest=_command_digest(args),
                                      previous=prior, contract=remote_verification.contract(args)))


def _matches(state, receipt):
    if not (isinstance(receipt, dict) and receipt.get("commandAttempt") == state["attempt"]
            and type(receipt.get("exitCode")) is int and _command_digest(receipt) == state["digest"]):
        return False
    if "contract" not in state:
        return True  # Historical attempts predate output declarations.
    proof = receipt.get("verification")
    return (remote_verification.valid(proof, state["contract"], receipt["exitCode"])
            and proof["host"] == receipt.get("host"))


def _prepare_command(config, args):
    if args["op"] == "run-command":
        _reserve_command(config, args)
    elif args["op"] == "list-artifacts":
        from local_remote_blocks import load
        saved = load(config, _command_key(args), "")
        if saved and saved["state"] == "unknown":
            args["checkAttempt"] = saved["attempt"]
        elif batch := load(config, "batch:" + args["intent"], ""):
            args["checkAttempt"] = batch["attempt"]


def _release_rejection(config, args, rejection):
    from local_remote_blocks import load
    key = "batch:" + args["intent"]
    pending = load(config, key, "")
    command = load(config, _command_key(args), "")
    if pending and pending == rejection:
        config.execute("DELETE FROM remote_transfer WHERE intent=? AND item=''", (key,))
    elif command and command["state"] == "unknown" and command.get("contract") == rejection:
        if command.get("previous"):
            _write_command(config, args, command["previous"])
        else:
            config.execute("DELETE FROM remote_transfer WHERE intent=? AND item=''", (_command_key(args),))
    else:
        raise Busy("预检回执与本次操作不符，请刷新核对。")


def _settle_command(config, args, receipt):
    from local_remote_blocks import load
    state = load(config, _command_key(args), "")
    matches = state and _matches(state, receipt)
    if matches and state["state"] == "unknown":
        state.pop("previous", None)
        state.update(state="finished", exitCode=receipt["exitCode"])
        if state.get("contract", {}).get("outputs"):
            state["verification"] = receipt["verification"]
        _write_command(config, args, state)
    if "commandAttempt" in args and (not matches or state.get("exitCode") != receipt["exitCode"]):
        raise Busy("计算回执与本次操作不一致，请刷新文件核对。")
    return state


def _batch_finished(status):
    if status.get("running") is not False or type(status.get("exitCode")) is not int:
        return False
    if status["exitCode"]:
        return status.get("finished") is False
    return _all_batches_complete(status)


def _all_batches_complete(status):
    total = status.get("total")
    return (status.get("finished") is True and type(total) is int and total > 0
            and type(status.get("completed")) is int and status["completed"] == total)


def _same_batch_reply(args, reply, status, proof):
    return (isinstance(proof, dict) and proof == reply.get("verification")
            and reply.get("command") == args["command"] and reply.get("exitCode") == status.get("exitCode")
            and reply.get("host") == proof.get("host") and status.get("mode") == "workstation")


def _terminal_checkpoint(reply, direct):
    status = reply.get("checkpoint", {}) if direct else reply
    if not isinstance(status, dict):
        raise Busy("批次回执无效，请刷新断点。")
    if not direct and not status.get("verification"):
        return None
    if not _batch_finished(status):
        raise Busy("断点与本轮脚本结束状态不一致，请刷新核对。")
    return status


def _batch_acknowledged(args, reply, pending):
    direct = "batchAttempt" in args
    status = _terminal_checkpoint(reply, direct)
    if status is None:
        return False
    proof = status.get("verification")
    matches = pending and (pending["attempt"], pending["script"]) == (status.get("attempt"), args["batchScript"])
    if direct and (not matches or not _same_batch_reply(args, reply, status, proof)):
        raise Busy("批次回执与本次操作不一致，请刷新断点。")
    if not matches:
        # Archived progress may predate this client. Its contract is recovered
        # from the peer's published claim, never from the current UI fields.
        pending = remote_verification.recovered_contract(args, status)
    if not remote_verification.valid(proof, pending, status.get("exitCode")):
        raise Busy("批次核验记录不一致，请核对副本和断点。")
    return bool(matches)


def _reconcile_batch(config, args, reply):
    from local_remote_blocks import load
    key = "batch:" + args["intent"]
    pending = load(config, key, "")
    if args["op"] == "list-artifacts":
        reply.pop("batchStatus", None)
        if pending:
            reply["batchStatus"] = dict(state="unknown", attempt=pending["attempt"], script=pending["script"])
        return
    if _batch_acknowledged(args, reply, pending):
        config.execute("DELETE FROM remote_transfer WHERE intent=? AND item=''", (key,))


def _reconcile_command(config, args, reply):
    if args["op"] in ("list-artifacts", "batch-progress") or "batchAttempt" in args:
        _reconcile_batch(config, args, reply)
    if args["op"] == "list-artifacts":
        reply.pop("commandStatus", None)
        state = _settle_command(config, args, reply.pop("commandReceipt", None))
        if state:
            reply["commandStatus"] = {k:v for k,v in state.items() if k not in ("digest", "contract", "previous")}
    elif "commandAttempt" in args:
        _settle_command(config, args, reply)


def scoped_request(profile,lease,row,source,source_lease,record,op,password,target=None):
    args = request_for(op, record)
    if target:
        args.update(target)
    # Queries and long-running commands must not monopolize either SQLite writer.
    # Recheck both leases, host version and project binding before publishing a result.
    split = op in ("run", "run-command", "batch-progress", "storage-info", "list-artifacts")
    if split:
        with profile.transaction(write=True) as config, source.transaction() as db:
            check_scope(profile, lease, config, row, source, source_lease, db, record, op)
            _prepare_command(config, args)
        reply = local_ssh_transport.project_request(row,password,args)
    with profile.transaction(write=True) as config, source.transaction(write=not split) as db:
        check_scope(profile, lease, config, row, source, source_lease, db, record, op)
        if op == "migrate":
            args.update(snapshot(source, db))
        if not split:
            reply = local_ssh_transport.project_request(row,password,args)
        check_reply(op,args,reply)
        rejection = reply.pop("notStarted", None)
        if rejection and op in ("run-command", "list-artifacts"):
            _release_rejection(config, args, rejection)
            reply["rejectedAttempt"] = rejection["attempt"]
        if not rejection or op != "run-command":
            _reconcile_command(config, args, reply)
        if op in ("grant","revoke"):
            config.execute("UPDATE remote_copies SET generation=?,active=? WHERE intent=?",
                           (reply["generation"],int(reply["reader"]),record["intent"]))
    if rejection and op == "run-command":
        raise ValueError("预检未通过，脚本未启动。请检查同步输入、输出路径和主机身份。")
    return dict(reply,remoteId=record["intent"])


_BATCH_FIELDS = {"batchScript", "batchAttempt", "priorAttempt"}
_SCRIPT_FIELDS = {"commandAttempt", "priorCommand"}
_TARGET_FIELDS = {
    **dict.fromkeys(DOWNLOADS | {"copy-history", "run", "grant", "revoke"}, frozenset()),
    "migrate": {"snapshot", "chunked", "expectedRemoteId"},
    "list-artifacts": {"snapshot"},
    "run-command": {"snapshot", "command", "timeoutSec", "expectedOutputs"} | _BATCH_FIELDS | _SCRIPT_FIELDS,
    "download-artifact": {"snapshot", "artifact", "path", "expectedSha256"},
    "reader-download-artifact": {"artifact", "path", "expectedSha256"},
    "fetch-result": {"snapshot", "artifact", "expectedSha256"},
    "storage-info": {"snapshot"},
    "clear-cache": {"snapshot", "confirmation"},
    "batch-progress": {"snapshot", "batchScript"},
}


def _check_batch(options, is_copy):
    if not is_copy or not options.get("batchScript") or not options.get("batchAttempt"):
        raise ValueError("请从已同步的副本选择批次脚本")
    token(options["batchAttempt"])
    if options.get("priorAttempt") is not None:
        token(options["priorAttempt"])
    options.setdefault("timeoutSec", 120)
    _check_script(options, batch=True)
    if options["command"][1] != "./" + options["batchScript"]:
        raise ValueError("批次脚本与命令不匹配")


def _check_command(options, is_copy):
    if options.keys() & _BATCH_FIELDS:
        if options.keys() & _SCRIPT_FIELDS:
            raise ValueError("普通脚本和分批计算的操作编号不能混用")
        return _check_batch(options, is_copy)
    if not is_copy:
        if options.keys() & _SCRIPT_FIELDS:
            raise ValueError("请选择工程副本")
        return
    token(options.get("commandAttempt"))
    if options.get("priorCommand") is not None:
        token(options["priorCommand"])
    _check_script(options)


def _check_script(options, *, batch=False):
    command = options.get("command")
    if not isinstance(command, list) or len(command) != 2 or not isinstance(command[1], str):
        raise ValueError("请选择工程副本中的脚本")
    from remote_batch import _language
    script = command[1].removeprefix("./")
    runtime = "python3" if _language(script) == "python" else "Rscript"
    timeout = options.get("timeoutSec")
    if command != [runtime, "./"+script] or type(timeout) is not int or timeout not in ((120, 3600) if batch else (120,)):
        if batch:
            raise ValueError("请核对批次脚本的解释器和时限")
        raise ValueError("请核对普通脚本的解释器和两分钟时限")


def _checked_target(project, op, target):
    if not isinstance(op, str) or op not in _TARGET_FIELDS:
        raise ValueError("未知远端工程操作")
    token(project)
    if target is None:
        target = {}
    if not isinstance(target, dict) or not target.keys() <= _TARGET_FIELDS[op]:
        raise ValueError("远端工程操作参数无效")
    options = dict(target)
    if "expectedSha256" in options:
        digest = options["expectedSha256"]
        if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError("无效的预期结果摘要")
    source_key = project
    if "snapshot" in options:
        snapshot = options.pop("snapshot")
        token(snapshot)
        source_key = project + ":" + snapshot
    elif op in ("storage-info", "clear-cache", "batch-progress", "fetch-result"):
        raise ValueError("请选择工程副本")
    if op == "run-command":
        _check_command(options, source_key != project)
        if "expectedOutputs" in options:
            if source_key == project:
                raise ValueError("请从已同步的副本声明预期输出")
            remote_verification.declarations(options["expectedOutputs"], options["command"][1][2:])
    if "path" in options:
        if "artifact" in options and options["path"] != options["artifact"]:
            raise ValueError("远端文件路径不一致")
        options["artifact"] = options.pop("path")
    return source_key, options


def _transfer_item(op, options):
    if op == "migrate" and options.get("chunked") is True:
        return ""
    if op == "fetch-result":
        item = options.get("artifact")
        if not isinstance(item, str) or not item:
            raise ValueError("请选择远程文件")
        return item
    return None


def remote_action(library,alias,version,project,op,password,target=None):
    source_key,target = _checked_target(project,op,target)
    expected_id = target.pop("expectedRemoteId", None)
    if expected_id is not None:
        token(expected_id)
    item = _transfer_item(op,target)
    if item is not None and source_key == project:
        raise ValueError("请选择工程副本")
    with library.profile_scope(None) as (profile,lease), library.remote_source(project) as (source,source_lease):
        with source.transaction() as db:
            source.authorize(db,source_lease,"manage")
        with profile.transaction(write=True) as db:
            profile.authorize(db,lease,"manage")
            row=local_ssh.execution_profile(db,alias,version)
            if op=="copy-history":
                return copy_history(db,source.id,row)
            record=binding(db,source_key,row,op,expected_id=expected_id,
                           protect_existing=op=="migrate" and source_key!=project)
            from local_remote_blocks import require_live_upload
            require_live_upload(db, record["intent"], resume=op=="migrate" and item=="")
            if item is not None:
                from local_remote_blocks import Transfer
                transfer = Transfer(profile,lease,row,source,source_lease,record,password,item,
                                    expected_sha256=target.get("expectedSha256"))
                transfer.reserve(db)
            if op=="clear-cache" and any(r["pending"] for r in copy_history(db,project,row)["items"]):
                raise Busy("还有未完成的同步，请先继续同步后再清理")
        if item is not None:
            return transfer.step()
        return scoped_request(profile,lease,row,source,source_lease,record,op,password,target)
