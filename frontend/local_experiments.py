"""Session-scoped DAG observations and explicit, revalidated result references."""
from contextlib import contextmanager
import re
import sqlite3

from sciauto.contracts import DomainError
from workbench import (dag_executor as dag, experiment_comparison, experiment_lineage, experiment_snapshot,
                       process_monitor, rule_files)
import local_experiment_fork as drafts
import local_experiment_reuse as reuse
import local_experiment_store as store


_HASH = re.compile("[0-9a-f]{64}")
_ID = re.compile("[0-9a-f]{32}")
_reference = reuse.reference
_FLOW = {"workflowId": dag.WF_ID_RE, "workflowRevision": _HASH}
_FIELDS = {
    "list": {},
    "record": _FLOW,
    "candidates": _FLOW,
    "assess": dict(_FLOW, versionId=_HASH),
    "variant-preview": dict(_FLOW, versionId=_HASH),
    "variant-run": dict(_FLOW, versionId=_HASH),
    "variant-result": dict(_FLOW, versionId=_HASH, resultId=_ID),
    "cite": dict(_FLOW, versionId=_HASH, reviewId=_HASH, purpose=re.compile("reference")),
    "check": {"versionId": _HASH},
    "compare": {"leftId": _HASH, "rightId": _HASH},
    "reuse": {"versionId": _HASH},
    "fork": {"versionId": _HASH, "intent": _ID},
}
_OPTIONAL = {"list": {"offset"}, "candidates": {"offset"}, "record": {"label"}, "check": {"includeLinks"}}
_OPTIONAL.update({"variant-preview": {"changes"}, "variant-run": {"changes", "approval"}})


def _invalid():
    return DomainError("experiment_request", "实验版本请求格式不符，请重新选择流程或版本。", http_status=422)


def _validate_options(args):
    if type(args.get("includeLinks", False)) is not bool:
        raise _invalid()
    offset = args.get("offset", 0)
    if type(offset) is not int or not 0 <= offset <= 2**31-1:
        raise _invalid()
    label = args.get("label", "")
    if not isinstance(label, str) or len(label) > 80 or not label.isprintable():
        raise _invalid()
    if experiment_comparison.sensitive_name(label) or experiment_comparison.sensitive_name(args.get("workflowId", "")):
        raise _invalid()


def _validate(key, args, op):
    fields = dict(_FIELDS[op], chat=_ID)
    if args.keys() - fields.keys() - _OPTIONAL.get(op, set()) - {"action"}:
        raise _invalid()
    for name, pattern in dict(fields, project=_ID).items():
        value = key if name == "project" else args.get(name)
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise _invalid()
    _validate_options(args)
    if op in ("variant-preview", "variant-run"):
        import local_experiment_variant as variants
        variants.validate(op, args)
    if op == "compare" and args["leftId"] == args["rightId"]:
        raise _invalid()


@contextmanager
def _access(ctx, *, write=False):
    project, lease, jobs, chat, scope = ctx
    with project.transaction(write=write) as db:
        project.authorize(db, lease, "write" if write else "read")
        jobs._chat(db, lease, chat)
        experiment_snapshot.require_access(project)
        yield db, scope


def _source(ctx, spec):
    project, lease, _, chat, _ = ctx
    try:
        state = drafts.checkpoint(project, spec["workflowId"])
    except (DomainError, ValueError):
        return None
    if not state or state.get("chatId") != chat or state.get("actor") != lease.sid:
        return None
    if dag.workflow_revision(state) == spec["workflowRevision"]:
        dag.check_workflow_scope(project.path, state, lease, chat)
        return state


def _require_source(ctx, spec):
    state = _source(ctx, spec)
    if not state:
        raise DomainError("experiment_stale", "原流程不存在或版本已变化，请刷新流程。", http_status=409)
    return state


def _record(ctx, args):
    project = ctx[0]
    _require_source(ctx, args)
    with rule_files.directory(project.path, [".sciauto", "workflows"], project), \
            dag.workflow_lock(project.path, args["workflowId"]):
        state = _require_source(ctx, args)
        trace = {}
        observation = experiment_snapshot.capture(project, state, args["workflowRevision"], trace=trace)
        with _access(ctx, write=True) as (db, scope):
            _require_source(ctx, args)
            if observation["reusable"]:
                experiment_snapshot.check_publication(db, state, trace)
            return store.append(db, scope, args.get("label", "").strip(), observation)


def _unavailable(reason):
    return dict(status="unverified", reason=reason, reusable=False, changedNodes=[], changes=[])


def _current(ctx, saved, trace=None):
    state = _source(ctx, saved)
    if not state:
        return _unavailable("原流程已更新或不可读，仅展示记录时的证据。"), None
    options = {} if trace is None else {"trace": trace}
    live = experiment_snapshot.capture(ctx[0], state, saved["workflowRevision"], **options)
    if not _source(ctx, saved):
        return _unavailable("核对期间流程已变化，请刷新。"), None
    if (live["reusable"] and live != saved) or (live["status"] == "changed" and live["nodes"] != saved["nodes"]):
        return _unavailable("当前证据与历史记录不一致，请重新记录。"), None
    return live, state


def _status(live):
    return {k: live[k] for k in ("status", "reason", "reusable", "changedNodes", "changes")}


def _recheck(ctx, saved, state, trace):
    # A linked scan or another version's full file check may have taken time.
    with _access(ctx) as (db, _):
        _require_source(ctx, saved)
        experiment_snapshot.check_publication(db, state, trace)


def _check(ctx, record, include_links):
    saved = record["snapshot"]
    trace = {}
    live, state = _current(ctx, saved, trace)
    graph = experiment_lineage.project(record, live, trace)
    if include_links and graph["status"] != "unverified":
        import local_experiment_links
        graph["links"] = local_experiment_links.links(ctx, saved, live, trace)
        _recheck(ctx, saved, state, trace)
    return dict(item=store.summary(record), current=_status(live), nodes=saved["nodes"],
                metrics=saved["metrics"], lineage=graph)


def _one(ctx, op, args, record):
    if op == "check":
        return _check(ctx, record, args.get("includeLinks", False))
    snap = record["snapshot"]
    current, state = _current(ctx, snap)
    if not current["reusable"] or not snap["reusable"]:
        raise DomainError("experiment_unverified", current["reason"], http_status=409)
    if op == "reuse":
        return _reference(record)
    draft = drafts.create(ctx[0], ctx[1], state, snap["workflowRevision"], args["intent"], snapshot=snap)
    return dict(draft, versionId=record["id"], intent=args["intent"])


@contextmanager
def _comparison_side(ctx, saved):
    trace = {}
    live, state = _current(ctx, saved, trace)
    checked = live["status"] in ("verified", "changed")
    yield _status(live), trace["incoming"] if checked else None
    if checked:
        _recheck(ctx, saved, state, trace)


def _compare(ctx, args, left, right):
    with _comparison_side(ctx, left) as (a, before), _comparison_side(ctx, right) as (b, after):
        result = experiment_lineage.compare(left, right, before, after)
        return dict(result, leftId=args["leftId"], rightId=args["rightId"], left=a, right=b)


def has_history(project, lease, jobs, chat):
    """Optional topology hint only. Failure must not interfere with ordinary work."""
    try:
        with _access((project, lease, jobs, chat, store.scope_key(lease, chat))) as (db, scope):
            return store.has_history(db, scope)
    except (DomainError, PermissionError, OSError, sqlite3.Error, ValueError):
        return False


def _draft(ctx, db, args):
    state = _require_source(ctx, args)
    reuse.require_unused(db, ctx[0], state)
    return state


def _assessed(ctx, draft, record):
    trace = {}
    live, source = _current(ctx, record["snapshot"], trace)
    reply = reuse.assess(draft, record, live, source, trace)
    # A verified non-measurement file can be compared byte-for-byte in a fresh copy.
    # It never receives a citation review or an inferred data/sampling identity.
    if reply["reasons"] == ["coverage"] and not live["metrics"]:
        outputs = reuse.reference(record, details=True)["outputs"]
        if all(item["role"] == "compute" for item in outputs):
            reply["copyEvidence"] = dict(outputs=outputs, sourceWorkflowRevision=live["workflowRevision"])
    return reply, source, trace


def _rebind(ctx, db, args, record, source, trace):
    if store.get(db, ctx[4], record["id"]) != record:
        raise DomainError("experiment_stale", "历史记录已变化，请重新核对。", http_status=409)
    if source:
        experiment_snapshot.check_publication(db, source, trace)
        _require_source(ctx, record["snapshot"])
    return _draft(ctx, db, args)


def _review_draft(ctx, op, args):
    with _access(ctx) as (db, scope):
        draft = _draft(ctx, db, args)
        if op == "candidates":
            return reuse.candidates(db, scope, draft, args)
        record = store.get(db, scope, args["versionId"])
    reply, source, trace = _assessed(ctx, draft, record)
    # No cached authorization. Rebind both endpoints after potentially lengthy file checks.
    with _access(ctx) as (db, _):
        checked = reply["status"] == "eligible" or "copyEvidence" in reply
        _rebind(ctx, db, args, record, source if checked else None, trace)
        if op == "cite":
            return reuse.cite(reply, args, record)
        return reply


def _dispatch(ctx, op, args):
    if op.startswith("variant-"):
        import local_experiment_variant as variants
        return variants.request(ctx, op, args)
    if op in ("candidates", "assess", "cite"):
        return _review_draft(ctx, op, args)
    with _access(ctx) as (db, scope):
        if op == "list":
            return store.page(db, scope, args.get("offset", 0))
        if op == "compare":
            left, right = (store.get(db, scope, args[k])["snapshot"] for k in ("leftId", "rightId"))
        elif "versionId" in args:
            record = store.get(db, scope, args["versionId"])
    if op == "record":
        return _record(ctx, args)
    if op == "compare":
        return _compare(ctx, args, left, right)
    return _one(ctx, op, args, record)


def handle(lib, key, args):
    op = args["action"].strip().removeprefix("workflow-experiment-")
    _validate(key, args, op)
    with lib.lane_reader(key) as (project, lease, jobs):
        if op in ("record", "fork", "variant-preview", "variant-run"):
            project.check(lease, "write")
            if getattr(lib, "safe_mode", False) or process_monitor.project_safe_mode(project.path):
                raise PermissionError("安全模式下不能记录实验、创建草稿或重跑副本。")
        ctx = project, lease, jobs, args["chat"], store.scope_key(lease, args["chat"])
        try:
            reply = _dispatch(ctx, op, args)
            with _access(ctx):
                return dict(reply, ok=True)
        except (DomainError, PermissionError):
            raise
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            raise DomainError("experiment_inconsistent", "实验版本或文件无法核对，请检查项目存储并刷新。",
                              http_status=409) from exc
