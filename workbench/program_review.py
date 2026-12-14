"""One-use confirmations for a concrete, resolved batch of desktop workflow steps."""
from collections import OrderedDict
import os
from threading import Lock
import time
from uuid import uuid4

from sciauto.contracts import DomainError
from . import container_rpc, dag_receipts


_reviews = OrderedDict()
_lock = Lock()


class ReviewRequested(Exception):
    def __init__(self, review):
        self.review = review


def _changed():
    return DomainError("program_changed", "脚本、输入或确认信息已变化，请刷新流程后重新核对。", http_status=409)


def reviewable(step):
    return (step.get("tool") in ("sciauto_run_python", "sciauto_run_r")
            and "checkpoint_id" in step.get("args", {}))


def _describe(root, task, step, inputs):
    args = step["args"]
    language = "r" if step["tool"] == "sciauto_run_r" else "python"
    retries = args.get("checkpoint_retries", 0)
    if type(retries) is not int or not 0 <= retries <= 2:
        raise DomainError("invalid_retries", "自动重试次数应为 0、1 或 2。", http_status=422)
    sandbox = language == "r" or args.get("use_docker") is True or (
        args.get("use_docker") is None and container_rpc.can_use_project_sandbox(root, is_typeset=False))
    supported = not sandbox or os.name == "posix" and container_rpc.can_use_project_sandbox(root, is_typeset=False)
    return dict(id=step["id"], title=task.get("title", step["id"]), language=language,
                canRecoverInterrupted=supported and "sci_run_batches" in args["code"],
                code=args["code"], checkpointId=args["checkpoint_id"], inputs=inputs,
                outputs=list(step.get("outputs") or ()), retries=retries,
                environment="sandbox" if sandbox else "local")


def _issue(fingerprint):
    key = uuid4().hex
    with _lock:
        while len(_reviews) >= 128:
            _reviews.popitem(last=False)
        _reviews[key] = (time.monotonic() + 600, fingerprint)
    return key


def _consume(approval, fingerprint, revision, nodes):
    key = approval.get("reviewId") if isinstance(approval, dict) else None
    if not isinstance(key, str):
        raise _changed()
    with _lock:
        expires, expected = _reviews.pop(key, (0, None))
    if expires < time.monotonic() or expected != fingerprint:
        raise _changed()
    if approval.get("workflowRevision") != revision or approval.get("nodes") != [n["id"] for n in nodes]:
        raise _changed()
    requested = approval.get("recoverInterrupted", [])
    eligible = [node["id"] for node in nodes if node["canRecoverInterrupted"]]
    if not isinstance(requested, list) or not all(item in eligible for item in requested):
        raise _changed()
    for node in nodes:
        node["recoverInterrupted"] = node["id"] in requested


class DesktopReview:
    def __init__(self, operation, approval):
        self.operation = operation
        self.approval = approval
        self.grants = {}

    def check(self, root, ctx, state, wave, revision):
        from . import dag_executor as dag

        nodes, versions = [], {}
        for queued in wave:
            if reviewable(queued):
                step = dag._resolved_step(queued, state)
                version, hashes = dag._input_identity(root, step, state, with_hashes=True)
                versions[step["id"]] = version, hashes
                nodes.append(_describe(root, state["tasks"][step["id"]], step, list(hashes)))
        if not nodes:
            if self.approval is not None:
                raise _changed()
            return
        scope = (str(root), ctx.lease.sid, ctx.lease.generation, state["id"], ctx.chat_id, self.operation)
        fingerprint = dag_receipts.digest([scope, revision, versions, nodes])
        if self.approval is None:
            raise ReviewRequested(dict(reviewId=_issue(fingerprint), workflowRevision=revision, nodes=nodes))
        _consume(self.approval, fingerprint, revision, nodes)
        self.approval = None
        self.grants = {n["id"]: (*versions[n["id"]], n) for n in nodes}

    def grant_for(self, step, version):
        if not reviewable(step):
            return None
        expected, hashes, node = self.grants.get(step["id"], (None, None, None))
        if node is None or expected != version:
            raise _changed()
        return hashes, node

    @staticmethod
    def authorize(child, step, grant):
        child.program_input_hashes, node = grant
        child.consent_source = "human_named"
        child.named_targets = (step["tool"],)
        child.program_retry_limit = node["retries"]
        if node.get("recoverInterrupted"):
            child.program_recovery = node["environment"]
        if node["environment"] == "sandbox":
            child.sandbox_only = True
