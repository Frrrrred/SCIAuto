"""Exclusive, process-local ownership of sample comparisons and one paused scan."""
from contextlib import contextmanager
from copy import deepcopy
import re
import sqlite3
from threading import Lock
from time import monotonic
from uuid import uuid4

import local_semantic_compare as compare
from workbench import workflow_recompute as runs


_LOCK = Lock()
_ACTIVE = {}
_PAUSED = {}
LIFETIME = 15 * 60


def _expire():
    # No worker, disk checkpoint or background timer. Reclaim at the next access.
    for key, saved in list(_PAUSED.items()):
        if monotonic() >= saved["expires"]:
            _PAUSED.pop(key)["scan"].close()


def _owner(project, lease, scope, args):
    actor = (project.id, project.key, project.db_key, lease.sid, lease.generation, lease.role)
    return actor, scope, args.get("resultId"), args.get("path")


def release_obsolete(project, lease, scope, args):
    """The caller checked this exact workflow and found the requested revision stale."""
    owner = _owner(project, lease, scope, args)
    with _LOCK:
        for binding in list(_PAUSED):
            if binding[0] == owner:
                _PAUSED.pop(binding)["scan"].close()


def release_previous_grant(project, lease):
    """Only after authenticating the current lease in the same project database."""
    with _LOCK:
        for binding in list(_PAUSED):
            actor = binding[0][0]
            if (actor[:4] == (project.id,project.key,project.db_key,lease.sid)
                    and actor[4:] != (lease.generation,lease.role)):
                _PAUSED.pop(binding)["scan"].close()


def _request_id(args):
    token = args.get("requestId")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        raise runs.conflict("无效的样本核对编号。")
    return token


def _can_pause(task):
    return (sqlite3.threadsafety > 0 and task.stage in ("indexing", "matching") and not _PAUSED
            and not any(t.pausing for t in _ACTIVE.values()))


def control(project, lease, scope, args):
    token = _request_id(args)
    with _LOCK:
        _expire()
        task = _ACTIVE.get(project.path)
        if not task or task.token != token or task.owner != _owner(project, lease, scope, args):
            return None
        task.signal(args)
        status = dict(stage=task.stage, rows=task.rows, cancelId=task.ticket, stopping=task.stopping,
                      pausing=task.pausing, canPause=not task.stopping and _can_pause(task))
        if _PAUSED and task.stage in ("indexing","matching"):
            status["pauseUnavailable"] = "occupied"
        return status


def _resume(saved, args, keys, temporary):
    if not saved or saved["point"]["id"] != args["resumeId"]:
        raise runs.conflict("暂停进度已失效，请重新选择表格。")
    point = saved["point"]
    if (args.get("requestId") in (None, saved["previous"]) or keys != point["keys"]
            or temporary is not point["temporaryIndex"]):
        raise runs.conflict("请求编号、匹配字段或索引方式与暂停进度不符。")


class _Task:
    def __init__(self, owner, args):
        self.owner = owner
        self.token = _request_id(args) if "requestId" in args else None
        self.ticket = uuid4().hex
        self.stage, self.rows = "checking", 0
        self.pausing = self.stopping = False
        self.scan = None

    def signal(self, args):
        pause, stop = "pauseId" in args, "cancelId" in args
        if not (pause or stop):
            return
        if pause == stop or args["pauseId" if pause else "cancelId"] != self.ticket:
            raise runs.conflict("本次核对的操作标识无效。")
        if pause:
            self.request_pause()
        elif self.pausing:
            raise runs.conflict("正在暂停，请等待确认后再放弃进度。")
        else:
            self.stopping = True

    def request_pause(self):
        if self.pausing:
            return
        if self.stopping or not _can_pause(self):
            raise runs.conflict("当前不可暂停，请稍后重试。")
        self.pausing = True

    def check_stop(self):
        if self.stopping:
            raise runs.conflict("已取消样本核对，未返回部分结果。可重新核对。")

    def advance(self, stage, rows):
        with _LOCK:
            self.check_stop()
            self.stage, self.rows = stage, rows
            if self.pausing and rows and stage in ("indexing", "matching"):
                return "pause"

    def claim(self, args):
        with _LOCK:
            _expire()
            saved = _PAUSED.get(self.binding)
            if "discardId" in args and ("resumeId" in args or self.keys is not None):
                raise runs.conflict("请单独确认放弃暂停进度。")
            if "resumeId" in args:
                _resume(saved, args, self.keys, self.temporary)
                self.scan = _PAUSED.pop(self.binding)["scan"]
                self.stage, self.rows = saved["point"]["stage"], saved["point"]["rows"]
            elif saved and self.keys is not None:
                raise runs.conflict("本表有暂停的核对，请先继续或放弃进度。")

    def snapshot(self, point_id):
        with _LOCK:
            _expire()
            saved = _PAUSED.get(self.binding)
            if not saved or saved["point"]["id"]!=point_id or not saved["point"].get("savable"):
                raise runs.conflict("仅能保存本表仍有效的临时索引匹配进度。")
            point,scan = saved["point"],saved["scan"]
        # request() holds exclusive ownership of this project until commit.
        return point["keys"],scan.preview["columns"],scan.positions(point["rows"])

    def paused_headers(self, digest, args):
        # Use only after verification of the entire immutable archive. Never
        # expose the parser, mutable lists or provisional scientific counts.
        if args.get("keys") is not None or args.get("temporaryIndex",False) is not False or "resumeId" in args:
            return None
        self.binding = (self.owner, digest)
        with _LOCK:
            _expire()
            saved = _PAUSED.get(self.binding)
            if saved:
                return dict(deepcopy(saved["scan"].preview), keys=None, status="fields")

    def inspect(self, before, after, digest, args, restart=None):
        self.binding = (self.owner, digest)
        self.keys = compare.canonical(args.get("keys"))
        self.temporary = args.get("temporaryIndex", False)
        self.claim(args)
        if self.scan is not None:
            return self.scan.run(self.advance)
        if self.token and self.keys is not None and sqlite3.threadsafety:
            self.scan = compare.Scan(restart)
        elif restart is not None:
            raise runs.conflict("当前环境不支持恢复核对。")
        return compare.inspect(before, after, args["path"], self.keys, temporary=self.temporary,
                               progress=self.advance if self.token else None, scan=self.scan)

    def finish(self, table, args):
        # Called under the lock only after the final grant, workflow and archive check.
        self.check_stop()
        _expire()
        if table["status"] == "paused":
            point = dict(id=uuid4().hex, stage=self.stage, rows=self.rows, keys=deepcopy(self.keys),
                         temporaryIndex=self.temporary)
            if self.temporary and self.stage=="matching" and self.rows<=compare.MAX_SAVED_ROWS:
                point["savable"] = True
            _PAUSED[self.binding] = dict(point=point, previous=self.token, scan=self.scan,
                                         expires=monotonic()+LIFETIME)
            self.scan = None
        if table["status"] in ("fields", "paused"):
            table["canTrack"] = True
            saved = _PAUSED.get(self.binding)
            if "discardId" in args:
                if not saved or saved["point"]["id"] != args["discardId"]:
                    raise runs.conflict("暂停进度已变化，未放弃其他任务。")
                _PAUSED.pop(self.binding)["scan"].close()
            elif saved:
                table["checkpoint"] = deepcopy(saved["point"])
                table["checkpointRemainingMs"] = max(0, int(1000 * (saved["expires"]-monotonic())))


@contextmanager
def request(project, lease, scope, args):
    task = _Task(_owner(project, lease, scope, args), args)
    with _LOCK:
        _expire()
        if project.path in _ACTIVE:
            raise runs.conflict("本工程正在核对样本，请稍后重试。")
        _ACTIVE[project.path] = task
    try:
        yield task
    finally:
        with _LOCK:
            del _ACTIVE[project.path]
            if task.scan is not None:
                task.scan.close()


def complete(task, table, args):
    with _LOCK:
        task.finish(table, args)
        task.token = None  # Late control requests cannot acknowledge a completed task.
