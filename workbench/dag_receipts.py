"""Durable node intents. The JSON graph is a view, a receipt is an execution fact."""
from contextlib import closing, contextmanager
import hashlib
import json
import sqlite3
import time
from uuid import uuid4

from sciauto.contracts import DomainError
from . import agent_tools, goal_plan
from .project import Project
from .identity import current_process, definitely_exited, sha256_file


TABLES = (
    """CREATE TABLE IF NOT EXISTS dag_operations(op TEXT PRIMARY KEY,wf TEXT,node TEXT,
    epoch INTEGER, input_sha TEXT,scope TEXT,state TEXT,owner TEXT,fence INTEGER,pid INTEGER,birth INTEGER,
    until REAL,result TEXT)""",
    """CREATE INDEX IF NOT EXISTS dag_by_node ON dag_operations(wf,node,epoch)""",
    """CREATE TABLE IF NOT EXISTS dag_attempts(seq INTEGER PRIMARY KEY,op TEXT,fence INTEGER,kind TEXT,body TEXT)""",
)


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


class Unsettled(DomainError):
    def __init__(self, message):
        super().__init__("recompute_changed", message, http_status=409)


def version_record(row, scope):
    item = json.loads(row["summary"])
    if item["id"] != row["id"] or digest([*scope, item]) != row["sha"]:
        raise Unsettled("备份清单校验失败。")
    return dict(item, status=row["status"])


def require_settled(db, paths):
    """A staged adoption owns its files across workflows until recovery or commit."""
    from . import turns
    if not paths or not turns.exists(db, "workflow_versions"):
        return
    names = None
    for row in db.execute("SELECT * FROM workflow_versions WHERE status='pending'"):
        if names is None:
            names = goal_plan.access_scope([], (p.strip().replace("\\", "/") for p in paths))["read"]
        item = version_record(row, (row["chat"], row["workflow"], row["revision"]))
        pending = goal_plan.access_scope((f["path"] for f in item["files"]), [])
        if goal_plan.scopes_conflict(names, pending["write"]):
            # Neither filenames nor identifiers from another chat belong in the error.
            raise Unsettled("相关工作文件有未完成的写入，请先在原工作流的成果版本中核对并恢复原件。")


def require_idle(db, paths):
    """Reserve the other direction in the same write transaction as the backup."""
    from . import turns
    if not turns.exists(db, "dag_operations"):
        return
    scope = goal_plan.access_scope(paths, [])
    for row in db.execute("SELECT scope FROM dag_operations WHERE state IN ('dispatched','unknown','accepted')"):
        if goal_plan.access_conflict(scope, json.loads(row[0])):
            raise Unsettled("相关文件仍有执行中或待核对的任务，请完成或核对任务后再预览。")


def input_version(root,step,meta,parents,*,with_hashes=False,read_digest=sha256_file):
    versions={}
    for name in sorted(goal_plan.step_inputs(step, meta)):
        path,rel=agent_tools.resolve_workspace_path(root,name)
        if not path.is_file():
            raise ValueError("DAG 输入缺失："+rel)
        versions[rel] = read_digest(path)
    version = input_digest(step, meta, parents, versions)
    return version, versions if with_hashes else list(versions)


def input_digest(step, meta, parents, versions):
    """Rebuild the recorded identity even when the working files have since changed."""
    return digest([1, step["tool"], step.get("args", {}), versions, parents,
                   step.get("outputs", []), meta.get("writeScope")])


@contextmanager
def transaction(root,ctx):
    ctx.guard()
    if (root/".sciauto/project.sqlite3").is_file():
        project=Project.open(root)
        try:
            with project.transaction(write=True) as db:
                lease=ctx.lease
                if not lease:
                    raise PermissionError("DAG 执行需要本工程的有效授权")
                if lease:
                    row=db.execute("SELECT role,generation FROM grants WHERE sid=?",(lease.sid,)).fetchone()
                    if lease.project!=project.id or not row or tuple(row)!=(lease.role,lease.generation) or lease.role=="reader":
                        raise PermissionError("DAG 工程授权失效")
                for sql in TABLES:
                    db.execute(sql)
                yield db
        finally:
            project.close()
    else:
        with closing(sqlite3.connect(root/".sciauto/workflows/node-receipts.sqlite3",timeout=10)) as db,db:
            db.row_factory=sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            for sql in TABLES:
                db.execute(sql)
            yield db


def async_result(root,op,args):
    from .services import async_jobs
    job_id=hashlib.sha256(op.encode()).hexdigest()
    saved=async_jobs.status(root,job_id)
    result=dict(operationId=op,jobId=job_id,ok=False,effectState="effect_unknown")
    if (saved.get("jobId")!=job_id or saved.get("operation")!=op or saved.get("kind")!=args.get("kind")
            or saved.get("args")!=(args.get("job_args") or {})):
        return result
    if saved.get("status")=="succeeded" and isinstance(saved.get("result"),dict) and saved["result"].get("ok") is True:
        return dict(saved["result"],operationId=op, jobId=job_id)
    if saved.get("status")=="succeeded" and (saved.get("result") or {}).get("ok") is False:
        return dict(saved["result"],operationId=op,jobId=job_id)
    if saved.get("status")=="failed":
        return dict(ok=False,error=saved.get("error") or "异步作业失败",operationId=op,jobId=job_id)
    pid,birth=saved.get("process") or (None,None)
    if saved.get("status") in ("queued","running") and not definitely_exited(pid,birth):
        result.update(effectState="accepted",status="accepted")
    return result


def history(root,wf,node):
    db_path=root/".sciauto/project.sqlite3"
    if not db_path.is_file():
        db_path=root/".sciauto/workflows/node-receipts.sqlite3"
    if not db_path.is_file():
        return []
    with closing(sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        from . import turns
        if not turns.exists(db,"dag_attempts"):
            return []
        rows=db.execute("""SELECT a.seq,a.op,o.epoch,a.fence,a.kind,a.body FROM dag_attempts a
            JOIN dag_operations o ON o.op=a.op WHERE o.wf=? AND o.node=? ORDER BY a.seq DESC LIMIT 100""",(wf,node))
        result=[]
        for seq,op,epoch,fence,kind,body in rows:
            event=json.loads(body)
            result.append(dict(sequence=seq,operationId=op,generation=epoch,attempt=fence,kind=kind,
                               owner=event.get("owner"),externalJob=event.get("jobId"),effect=event.get("effectState"),
                               accepted=event.get("ok"),reason=event.get("error")))
        return result


def _event(db,op,fence,kind,body):
    db.execute("INSERT INTO dag_attempts(op,fence,kind,body) VALUES(?,?,?,?)",
               (op,fence,kind,json.dumps(body,ensure_ascii=False)))


def later_outputs(db, state, op):
    """Account for a committed write awaiting projection or explicit reconciliation."""
    rows = db.execute("""SELECT o.op,o.node,o.epoch,o.result FROM dag_attempts a JOIN dag_operations o ON o.op=a.op
        WHERE a.seq > (SELECT max(seq) FROM dag_attempts WHERE op=? AND kind='receipt')
          AND a.kind='receipt' AND o.wf=? AND o.state='done' AND a.fence=o.fence""", (op, state["id"]))
    pending = set(state["tasks"]) - set(state["done"]) - set(state.get("skippedNodes", ()))
    for row in rows:
        node = row["node"]
        if node not in pending:
            continue
        current = state["nodeEpochs"].get(node, 0) == row["epoch"]
        if current or state.get("explicitReplacements", {}).get(node) == row["op"]:
            yield from json.loads(row["result"]).get("outputDigests", {})


def hold_finished_submission(db, wf, node, epoch, op):
    """Keep the original operation for explicit review after its inputs changed."""
    row = db.execute("""SELECT * FROM dag_operations WHERE op=? AND wf=? AND node=? AND epoch=?
                        AND state IN ('accepted','unknown') AND owner=''""", (op, wf, node, epoch)).fetchone()
    if not row:
        return None
    if row["state"] == "accepted":
        db.execute("UPDATE dag_operations SET state='unknown' WHERE op=?", (op,))
        _event(db, op, row["fence"], "input_changed", {"effectState": "effect_unknown"})
    return dict(operationId=op, jobId=hashlib.sha256(op.encode()).hexdigest(), inputSha=row["input_sha"],
                effectState="effect_unknown", error="任务提交后输入已改变，请核对原任务的结果。")


def interrupted_file_operation(db, wf, node, epoch):
    """Keep a dead file worker's intent visible when a parent invalidated its arguments."""
    row = db.execute("""SELECT * FROM dag_operations WHERE wf=? AND node=? AND epoch=?
                        AND state IN ('unknown','dispatched')""", (wf, node, epoch)).fetchone()
    if not row or not definitely_exited(row["pid"], row["birth"]):
        return None
    db.execute("UPDATE dag_operations SET state='unknown',owner='',until=0 WHERE op=?", (row["op"],))
    return dict(operationId=row["op"], effectState="effect_unknown", inputSha=row["input_sha"])


def _replace_interrupted_read(db, wf, node, epoch, scope, op):
    """Only an explicit resume can replace a dead local reader of the same files."""
    old = db.execute("""SELECT * FROM dag_operations WHERE wf=? AND node=? AND epoch=?
                        AND state='dispatched' AND op<>?""", (wf, node, epoch, op)).fetchone()
    if (not old or scope["write"] or not scope["read"] or json.loads(old["scope"]) != scope
            or not definitely_exited(old["pid"], old["birth"])):
        return
    db.execute("UPDATE dag_operations SET state='superseded',owner='',until=0 WHERE op=?", (old["op"],))
    _event(db, old["op"], old["fence"], "input_changed", {"newOperation": op})


def supersede_reviewed(db, wf, node, epoch, prior, detail):
    updated = db.execute("""UPDATE dag_operations SET state='superseded',owner='',until=0
        WHERE op=? AND wf=? AND node=? AND epoch<? AND state='unknown'""", (prior, wf, node, epoch)).rowcount
    if updated:
        _event(db, prior, 0, "explicit_rerun", detail)


def operation_id(wf, node, epoch, version):
    return digest([wf, node, epoch, version])


def completed_result(db, state, node, receipt):
    """Recover only the exact committed attempt for this checkpoint."""
    row = db.execute("""SELECT result FROM dag_operations WHERE op=? AND wf=? AND node=?
                        AND epoch=? AND input_sha=? AND fence=? AND state='done'""",
                     (receipt.get("operationId"), state["id"], node, state["nodeEpochs"].get(node, 0),
                      receipt.get("inputSha"), receipt.get("attempt"))).fetchone()
    if row and row[0]:
        try:
            return json.loads(row[0])
        except (ValueError, TypeError):
            return None


def claim(db, wf, node, epoch, version, writes, reads, *, safe=False, queryable=False, supersedes=None,
          recover_only=False, local_read=False):
    op = operation_id(wf, node, epoch, version)
    now=time.time()
    def wait(state):
        return dict(op=op,mode="wait",result={"ok":False,"operationId":op,"effectState":state})
    row=db.execute("SELECT * FROM dag_operations WHERE op=?",(op,)).fetchone()
    # Opening a checkpoint cannot create an intent, replace one, or reuse a different input.
    if recover_only and (not row or row["state"] not in {"done", "failed", "dispatched", "unknown", "accepted"}):
        return dict(mode="hold", op=op)
    # Fences count dispatches and polls. A retry starts a new operation only after projection.
    if row and row["state"] in ("done", "failed"):
        return dict(op=op,mode="project",result=json.loads(row["result"]))
    mode="dispatch"
    if row and row["state"] in ("dispatched","unknown","accepted"):
        if row["owner"] and row["until"]>now and not definitely_exited(row["pid"],row["birth"]):
            return wait("running")
        if queryable:
            mode="query"
        elif not safe:
            db.execute("UPDATE dag_operations SET state='unknown',owner='',until=0 WHERE op=?",(op,))
            return wait("effect_unknown")
    scope = goal_plan.access_scope(writes, reads)
    if local_read and safe and not recover_only and not row:
        _replace_interrupted_read(db, wf, node, epoch, scope, op)
    if supersedes:
        supersede_reviewed(db, wf, node, epoch, supersedes, {"newOperation": op})
    for old in db.execute("SELECT wf,node,scope FROM dag_operations WHERE op<>? AND state IN ('dispatched','unknown','accepted')",(op,)):
        if (wf, node) == (old["wf"], old["node"]) or goal_plan.access_conflict(scope, json.loads(old["scope"])):
            return wait("conflict")
    owner=uuid4().hex
    fence=(row["fence"] if row else 0)+1
    pid,birth=current_process()
    db.execute("""INSERT INTO dag_operations VALUES(?,?,?,?,?,?,'dispatched',?,?,?,?,?,NULL)
        ON CONFLICT(op) DO UPDATE SET state='dispatched',owner=excluded.owner,fence=excluded.fence,
        pid=excluded.pid,birth=excluded.birth,until=excluded.until""",
        (op,wf,node,epoch,version,json.dumps(scope),owner,fence,pid,birth,now+120))
    _event(db,op,fence,mode,{"owner":owner})
    return dict(op=op,mode=mode,owner=owner,fence=fence)


def record(db,claim,result,state):
    op=claim["op"]
    body=dict(result,operationId=op,attempt=claim["fence"],owner=claim["owner"])
    matched=db.execute("""UPDATE dag_operations SET state=?,result=?,owner='',until=0
        WHERE op=? AND fence=? AND owner=?""",(state,json.dumps(body),op,claim["fence"],claim["owner"])).rowcount
    _event(db,op,claim["fence"],"receipt" if matched else "late_receipt",body)
    return body if matched else {"ok":False,"effectState":"superseded","operationId":op}
