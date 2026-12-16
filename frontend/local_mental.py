"""Bounded, session-only maintenance of three native SCIAutoMemory Mental Models."""
from dataclasses import dataclass, field
import secrets
import time

from sciauto.contracts import DomainError
from workbench.event_log import get_workspace_guard_lock
import local_reflection


FIELDS = {name: {"topic"} for name in ("mm_status", "mm_history", "mm_stop", "mm_review", "mm_tick")}
FIELDS.update(mm_preview={"topic", "mode", "limit"}, mm_confirm={"topic", "approval", "confirmed"},
              mm_reconcile={"topic", "confirmed"})
PENDING = ("pending", "running")
FAILED = ("failed", "cancelled", "uncertain")


def _reject(message):
    raise DomainError("mental_model_changed", message, http_status=409)


@dataclass
class Grant:
    topic: str
    remaining: int
    revisions: dict = field(default_factory=dict)
    dirty: bool = False
    refreshed: str | None = None


@dataclass
class Task:
    operation: str = ""
    status: str = ""
    busy: bool = False
    notice: str = ""


@dataclass
class State:
    preview: tuple | None = None
    active: Grant | None = None
    tasks: dict = field(default_factory=dict)
    review: object = None


def _preview(state, bank, spec, args):
    mode, limit = args["mode"], args["limit"]
    if mode not in ("auto", "create", "refresh") or type(limit) is not int:
        _reject("请选择操作及维护次数")
    if limit not in (range(1, 4) if mode == "auto" else (0,)):
        _reject("自动维护最多三次，单次操作请关闭自动维护")
    nonce = secrets.token_urlsafe(24)
    state.preview = (nonce, time.monotonic()+120, args["topic"], mode, limit)
    action = {"refresh":"仅刷新一次", "create":"仅创建并生成一次",
              "auto":f"替换已有自动主题。本次启用期间最多 {limit} 次，创建与刷新合计。"
                     "确认时按需生成，之后仅在确认写入或手动推进时检查。不会定时运行。"}[mode]
    content = (f"{spec['name']} · {action}\n{spec['source_query']}\n"
               f"增量更新，每次输出上限 {spec['max_tokens']} tokens。使用本工程 Bank 中的记忆，"
               "可能包含旧版本。服务可能调用外部模型并计费。停止维护不会取消已提交任务或删除历史。")
    return dict(approval=nonce, bank=bank, content=content)


def _consume(state, args):
    preview, state.preview = state.preview, None
    if (not preview or args["confirmed"] is not True or preview[0] != args["approval"]
            or preview[2] != args["topic"] or time.monotonic() > preview[1]):
        _reject("请重新预览并确认当前主题")
    return preview[3:]


def _public(model):
    if model is None:
        return None
    return {k:model.get(k) for k in ("content", "stale", "updated", "failed", "usage")}


class Models:
    def __init__(self, lib, project, lease, session):
        import local_hindsight as hs
        self.hs = hs
        self.args = lib, project, lease, session
        self.session = session
        self.state = session.mental
        self.bank = hs._bank(project, lease)
        self.lock = get_workspace_guard_lock(project.path)
        self.grant = None

    def _check(self):
        self.hs._current(*self.args[:3], self.bank, self.session)

    def _request(self, op, before_send=None, **extra):
        return self.hs._request(*self.args, op, lambda: dict(topic=self.topic, **extra), before_send=before_send)

    def _select(self, topic):
        from workbench.mental_transport import template
        if topic not in ("overview", "methods", "evidence"):
            _reject("请选择内置主题")
        self.topic = topic
        self.spec = template(topic)
        self.task = self.state.tasks.setdefault(topic, Task())

    def _active(self):
        grant = self.state.active
        return grant if grant and grant.topic == self.topic else None

    def _view(self, model=None, status=None):
        grant = self._active()
        return dict(topic=self.topic, name=self.spec["name"], model=_public(model),
                    activeTopic=self.state.active.topic if self.state.active else None,
                    status=status or self.task.status or ("ready" if model else "missing"),
                    remaining=grant.remaining if grant else 0, queued=bool(grant and grant.dirty),
                    notice=self.task.notice)

    def _stop(self):
        if self._active():
            self.state.active = None

    def _authorize(self, action, args):
        if action != "mm_confirm":
            return "auto" if action == "mm_tick" else "read"
        mode, limit = _consume(self.state, args)
        if self.task.busy or self.task.status in PENDING + ("uncertain",):
            _reject("已有任务，请先核实上一操作")
        if mode == "auto":
            self.state.active = Grant(self.topic, limit)
        elif self._active():
            _reject("请先停止自动维护")
        self.task.status = self.task.notice = ""
        return mode

    def operate(self, action, args):
        with self.lock:
            self._check()
            self._select(args["topic"])
            if action == "mm_preview":
                return _preview(self.state, self.bank, self.spec, args)
            if action == "mm_stop":
                self._stop()
                self.state.preview = None
                self.task.notice = "已停止后续维护。已提交的任务仍会继续，请刷新状态。"
                return self._view()
            mode = self._authorize(action, args)
            self.grant = self._active()
            if mode == "auto" and not self.grant:
                _reject("当前主题未授权自动维护")
        if action == "mm_history":
            return self._request(action)
        if action == "mm_reconcile":
            return self._reconcile(args)
        try:
            return self._advance(mode, review=action == "mm_review")
        except (ValueError, OSError):
            with self.lock:
                if mode == "auto" and self._active() is self.grant:
                    self._stop()
            raise

    def _reconcile(self, args):
        with self.lock:
            if args["confirmed"] is not True or self.task.status != "uncertain" or self.task.busy:
                _reject("请先在服务端核实未决操作")
            self.task.busy = True
        try:
            model = self._request("mm_get")["model"]
            with self.lock:
                self._check()
                self.task.operation = self.task.status = ""
                self.task.notice = "已按人工核实结果解除暂停，未发起生成。"
                return self._view(model)
        finally:
            with self.lock:
                self.task.busy = False

    def _observe(self):
        task = self.task
        if task.operation and task.status in PENDING:
            status = self._request("mm_operation", operation=task.operation)["status"]
            with self.lock:
                task.status = "uncertain" if status == "not_found" else status
                if task.status in FAILED:
                    self._stop()
                    task.notice = "未确认生成成功，自动维护已停止。请先核实服务状态。"
                elif status == "completed":
                    task.notice = ""
        return self._request("mm_get")["model"]

    def _action(self, mode, model):
        if mode == "read" or self.task.status in PENDING + FAILED:
            return None
        op = "mm_refresh" if model else "mm_create"
        if mode == "auto":
            return self._automatic(op, model)
        if op != "mm_"+mode:
            _reject("主题状态已改变，请重新预览")
        return op

    def _automatic(self, op, model):
        grant = self.grant
        if self._active() is not grant or not grant.remaining:
            return None
        if model and model["failed"]:
            self._stop()
            self.task.notice = "上次生成失败。请核实后单次刷新。"
            return None
        if not model or grant.dirty:
            return op
        if model["stale"] is True and model["updated"] and grant.refreshed != model["updated"]:
            return op
        return None

    def _charge(self, model):
        if self.grant:
            if self._active() is not self.grant:
                _reject("自动维护已停止")
            if not self.charged:
                self.grant.remaining -= 1
                self.grant.dirty = False
                self.grant.refreshed = model["updated"] if model else None
        self.charged = True
        self._invalidate()

    def _submit(self, op, model):
        self.charged = False
        try:
            result = self._request(op, before_send=lambda: self._charge(model))
        except (ValueError, OSError) as exc:
            with self.lock:
                if self.charged and getattr(exc, "code", "") != "mental_not_sent":
                    self.task.status = "uncertain"
                    self.task.notice = "提交结果未确认。已暂停，请先在 SCIAutoMemory 核实，勿重复提交。"
                if self._active() is self.grant:
                    self._stop()
            raise
        with self.lock:
            self.task.operation = result["operation"]
            self.task.status = "pending"
            self.task.notice = "已提交，刷新状态可查看处理结果。"
            if self.grant and self.grant.remaining == 0 and self._active() is self.grant:
                self._stop()
            return self._view(model)

    def _advance(self, mode, review=False):
        with self.lock:
            if self.task.busy:
                if review:
                    _reject("请等待当前主题完成检查")
                return self._view(status="running")
            self.task.busy = True
        try:
            model = self._observe()
            with self.lock:
                self._check()
                if review:
                    return self._review(model)
                op = self._action(mode, model)
                if not op:
                    return self._view(model)
            return self._submit(op, model)
        finally:
            with self.lock:
                self.task.busy = False

    def _invalidate(self):
        if self.session.reflection is self.state.review:
            self.session.reflection = None
        self.state.review = None

    def _review(self, model):
        if (not model or not model["updated"] or not model["content"].strip() or model["failed"]
                or model["stale"] is not False or self.task.status in PENDING + FAILED
                or (self._active() and self._active().dirty)):
            _reject("当前版本未就绪、已过期或有待处理变更，请先检查主题状态")
        refs = self.hs._references(*self.args[1:3], self.bank)
        ticket = local_reflection.Review(self.spec["source_query"], "", time.monotonic()+120, used=True)
        self.session.reflection = ticket
        review = local_reflection.result(self.session, ticket, dict(model, text=model["content"]), refs)
        self.state.review = self.session.reflection
        return review

    def capture(self, item):
        # Bind the consent at retention time. A subsequent opt-in cannot replay a prior write.
        self.grant = self.state.active
        self.document = item["document_id"]
        self.revision = item["metadata"]["sciauto_revision"]

    def retained(self, result):
        with self.lock:
            self._invalidate()
            grant = self.grant
            if not grant or self.state.active is not grant:
                return result
            self._select(grant.topic)
            if grant.revisions.get(self.document) != self.revision:
                grant.revisions[self.document] = self.revision
                grant.dirty = True
        try:
            view = self._advance("auto")
        except (ValueError, OSError):
            # The confirmed retain succeeded. Never make the client retry it for a failed refresh.
            with self.lock:
                if self._active() is grant:
                    self._stop()
                if self.task.status != "uncertain":
                    self.task.notice = "记忆已写入，主题未更新。请核实服务与维护授权。"
                view = self._view(status="uncertain" if self.task.status == "uncertain" else "failed")
        return dict(result, mental={k:view[k] for k in ("topic","status","remaining","queued","notice")})
