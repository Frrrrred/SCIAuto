"""Explicit, single-use consent for the reviewed branch of a local experiment."""
from contextlib import ExitStack, contextmanager
from os.path import normcase

from workbench import (dag_executor as dag, dag_receipts, experiment_variant as variant,
                       experiment_variant_store as archive, program_review, rule_files,
                       tool_permissions, workflow_recompute as runs)
import local_experiments as history


def _approval(value):
    if not isinstance(value, dict) or set(value) != {"reviewId", "nodes"}:
        return False
    review, nodes = value["reviewId"], value["nodes"]
    if not isinstance(review, str) or not history._ID.fullmatch(review):
        return False
    return isinstance(nodes, list) and 1 <= len(nodes) <= 48 and all(isinstance(k,str) for k in nodes)


def validate(op, args):
    changes = args.get("changes")
    if not isinstance(changes, dict) or len(changes) > 48:
        raise variant.invalid()
    if op == "variant-run" and not _approval(args.get("approval")):
        raise history._invalid()


@contextmanager
def _lock(project, identity, saved):
    keys = (identity["workflowId"], saved["workflowId"])
    if len(set(map(normcase,keys))) != 2:
        raise runs.conflict("请选择独立的未执行副本。")
    with ExitStack() as stack:
        stack.enter_context(rule_files.directory(project.path, [".sciauto","workflows"], project))
        for key in sorted(keys, key=normcase):
            stack.enter_context(dag.workflow_lock(project.path, key))
        yield


def _policy(ctx, db):
    project, lease, _, chat, _ = ctx
    project.authorize(db, lease, "write")
    if tool_permissions.sandbox_required(db, tool_permissions.scope(chat, lease)):
        raise runs.conflict("当前会话仅允许沙箱执行，不能在本机副本重跑。")


def _review(ctx, identity, record, changes):
    with history._access(ctx) as (db, _):
        _policy(ctx, db)
        draft = history._draft(ctx, db, identity)
    status, source, trace = history._assessed(ctx, draft, record)
    if status["status"] != "eligible" and "copyEvidence" not in status:
        raise runs.conflict("原实验或草稿已变化，无法在副本重跑。请重新核对原实验。")
    prepared = variant.prepare(ctx[0], source, trace, changes)
    prepared["measurements"] = status["status"] == "eligible"
    fingerprint = dag_receipts.digest(["experiment-variant-v1", ctx[4], identity, status["reviewId"],
                                       prepared["stopGeneration"], prepared["plan"], prepared["live"]])
    return source, prepared, fingerprint


def _current(ctx, db, identity, record, source, prepared):
    _policy(ctx, db)
    runs.check_stop(prepared)
    runs.check_environment(prepared["plan"])
    history._rebind(ctx, db, identity, record, source, prepared["trace"])


def _preview(ctx, identity, record, changes):
    source, prepared, fingerprint = _review(ctx, identity, record, changes)
    with history._access(ctx) as (db, scope):
        recent = archive.recent(db, scope, identity)
        _current(ctx, db, identity, record, source, prepared)
    return dict(plan=dict(prepared["plan"],reviewId=program_review._issue(fingerprint)),recent=recent)


def _run(ctx, identity, record, args):
    source, prepared, fingerprint = _review(ctx, identity, record, args["changes"])
    approval = args["approval"]
    with history._access(ctx) as (db, _):
        _current(ctx, db, identity, record, source, prepared)
        program_review.consume_once(approval["reviewId"], fingerprint)
        if approval["nodes"] != [n["id"] for n in prepared["plan"]["nodes"]]:
            raise runs.conflict("审批步骤或顺序不一致，请重新预览。")
    before, after = runs.execute(ctx[0],ctx[1],source,prepared)
    result, bundle = variant.complete(ctx[0],identity,prepared,before,after)
    with history._access(ctx, write=True) as (db, scope):
        archive.append(db,scope,identity,result,bundle)
        # Roll back the entire archive, including first-use schema, on late drift.
        _current(ctx,db,identity,record,source,prepared)
    return dict(result=result)


def request(ctx, op, args):
    identity = {k:args[k] for k in ("workflowId","workflowRevision","versionId")}
    with history._access(ctx) as (db,scope):
        record = history.store.get(db,scope,identity["versionId"])
        if op == "variant-result":
            return dict(identity, **archive.download(db,scope,identity,args["resultId"]))
        history._draft(ctx,db,identity)
    if op == "variant-preview":
        return dict(identity, **_preview(ctx,identity,record,args["changes"]))
    with _lock(ctx[0],identity,record["snapshot"]):
        return dict(identity, **_run(ctx,identity,record,args))
