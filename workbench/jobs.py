"""Persist ownership before scheduling; fence every write against the project's current grant."""
from contextlib import ExitStack, nullcontext
from hashlib import sha256
from codecs import utf_8_decode
from dataclasses import dataclass, field, replace
from threading import Event, RLock
import sqlite3
import logging
import uuid

from sciauto.catalog import PublishedModel
from sciauto.messages import Round
from . import wire, turns, research_turn, commit_queue, supplements, compaction
from .models import Catalogue, ChoiceError, RoutingChanged, check_routing_choice, message_body, process_key
from .project import AccessDenied, Busy
from . import tool_events, turn_permission, agent_exchange, instruction_layers
from . import memory_policy, harness_chat, telemetry
import json
from .identity import current_process, definitely_exited, invalid_process_identity


ACTIVE = ("queued","armed","sent","unknown")


@dataclass(frozen=True)
class Task:
    id: str
    lease: object
    chat: str
    catalogue: Catalogue
    model: PublishedModel
    prompt: str
    receipt: Round = field(default_factory=Round)
    turn: dict | None = None
    panel_notebook: object = field(default=None, compare=False, repr=False)
    project_path: object = field(default=None, compare=False, repr=False)
    user_draft: str | None = None
    selected_mcp: object = field(default=None, compare=False, repr=False)
    cancelled: Event = field(default_factory=Event, compare=False, repr=False)
    host_project: object = field(default=None, compare=False, repr=False)
    routing_stage: str = "locked"
    tool_offer_recorded: Event = field(default_factory=Event, compare=False, repr=False)
    agent_memory: object = field(default=None, compare=False, repr=False)
    history_paths: frozenset[str] = field(default_factory=frozenset, compare=False, repr=False)
    history_mentions: tuple = field(default_factory=tuple, compare=False, repr=False)
    history_memory: tuple = field(default_factory=tuple, compare=False, repr=False)
    memory_filtered: bool = False
    rule_paths: frozenset[str] = field(default_factory=frozenset, compare=False, repr=False)


def _with_agent_memory(task, body, focus):
    """Keep the optional child context out of transcripts, telemetry and resume files."""
    grant = getattr(task, "agent_memory", None)
    if not focus or not grant:
        return body
    first, *rest = body["messages"]
    if first.get("role") != "user" or not isinstance(first.get("content"), str):
        return body
    text = grant(focus)
    if not text:
        return body
    return {**body, "messages": [{**first, "content": first["content"] + text}, *rest]}


def _append_official_inputs(task, body, *, index=-1):
    # Keep image bytes and long paper text out of the persisted conversation and routing prompt.
    blocks = (task.turn or {}).get("officialInputs")
    if blocks:
        if not body["model"].startswith("ccs-via-official--") or body["model"] != task.model.id:
            raise RoutingChanged("附件对应的官方渠道已变化，请重新选择。")
        message = body["messages"][index]
        text = message["content"]
        prefix = [{"type":"text", "text":text}] if isinstance(text,str) else text
        message["content"] = [*prefix, *blocks]


def _current_prompt(task):
    """Only the active job may carry an expanded attachment prompt. Persist the short form."""
    turn=task.turn or {}
    if "expandedContext" not in turn and "expandedContextSha256" not in turn:
        return task.prompt
    text=turn.get("expandedContext")
    if not isinstance(text,str) or not text.strip():
        raise ValueError("本轮附件上下文缺失，请重新选择")
    raw=text.encode("utf-8")
    if len(raw)>2*1024*1024 or ("expandedContextSha256" in turn and sha256(raw).hexdigest()!=turn["expandedContextSha256"]):
        raise ValueError("本轮附件上下文已改变或超限，请重新选择")
    return text


def _reference_draft(task):
    turn=task.turn or {}
    if turn.get("relay") or turn.get("decision") is not None:
        return ""
    return turn.get("draft") or task.user_draft or ""


def _official_mode(task):
    """Only the original user text may seed a reusable main thread."""
    if not task.model.id.startswith("ccs-via-official--"):
        return ""
    turn = task.turn or {}
    # Policy snapshots alone are normal UI metadata. New kinds of turn context
    # (including decisions, relays and expanded inputs) default to a fresh thread.
    allowed = {"draft", "options", "files", "memorySources", "skillSources",
               "handoffPolicy", "reviewerPolicy", "receiptIntent", "allowPartialMaxTokens"}
    context = (task.history_paths, getattr(task, "history_mentions", ()), getattr(task,"history_memory",()),
               getattr(task,"memory_filtered",False), harness_chat.binding.get(),
               turn.get("memorySources"), turn.get("skillSources"))
    if turn.keys() - allowed or any(context):
        return ""
    draft = turn.get("draft", task.user_draft if task.user_draft is not None else task.prompt)
    if draft.strip() != task.prompt.strip() or compaction.EXACT_TURN.search(draft):
        return ""
    options = turn.get("options", {})
    return "" if options.keys() - {"mode", "effort"} else options.get("mode", "quick")


def _check_staged(root, paths, history_paths):
    from . import agent_tools, hooks
    from .manuscript_io import check_path
    try:
        for path in paths:
            check_path(root,path,write=False)
        if history_paths:
            # Historical snapshots carry canonical paths. Never reopen an older upload.
            locks=hooks._list_blind_locks_readonly(root,strict=True)
            if any(agent_tools._is_blind_locked_nfc_nfd(path,locks) for path in history_paths):
                raise AccessDenied("历史附件已受盲法保护，已停止本次发送")
    except PermissionError as error:
        raise AccessDenied("本轮或历史附件已受保护，已停止本次发送") from error


def _verified_choice(selected, catalogue, *, label="模型"):
    current = catalogue.match(selected.id, selected.display_name)
    if getattr(selected, "route_sha256", "") != getattr(current, "route_sha256", ""):
        raise RoutingChanged(f"{label}渠道已变化，请刷新并重新选择。")
    return current


def _verify_reviewer(task, refreshed):
    policy = (task.turn or {}).get("reviewerPolicy") or {}
    if policy.get("mode") != "model":
        return
    from . import parallel_subagents
    parallel_subagents.reviewer_policy(policy, refreshed)
    selected = next((item for item in task.catalogue.items if item.id == policy["model"]), None)
    if selected is None:
        raise ChoiceError("指定评审型号未获准，请重新选择")
    _verified_choice(selected, refreshed, label="评审模型")


class AlreadySubmitted(Busy):
    def __init__(self, status):
        super().__init__("此请求已提交")
        self.status = status


class Jobs:
    def __init__(self, project, manager, *, read_instructions=str, read_layers=None, recovery_lease=None):
        self.project, self.manager = project, manager
        self.read_instructions = read_instructions
        self.read_layers = read_layers or (lambda: {"host": self.read_instructions()})
        self._originals = {}
        self._owners = {}
        self._running = set()
        self._mutex = RLock()
        self.live = None
        self.science_connector = None
        self.closing = False
        self.process=current_process()
        lease = project.enter() if recovery_lease is None else recovery_lease
        try:
            if self._recover(lease, deliver=recovery_lease is not None):
                commit_queue.publish_ready_handoffs(project, lease)
        finally:
            if recovery_lease is None:
                project.leave(lease)

    def _recover(self, lease, *, deliver):
        """Recover abandoned jobs and report whether handoffs may need publication."""
        active="SELECT id,status,stopped,actor,generation,owner_pid,owner_birth FROM jobs WHERE status IN ('queued','armed','sent')"
        def needs_recovery(row):
            pid, birth = row["owner_pid"], row["owner_birth"]
            return invalid_process_identity(pid, birth) or definitely_exited(pid, birth)
        with self.project.transaction() as db:
            self.project.authorize(db, lease)
            if lease.role == "reader":
                return False
            def allowed(row):
                return lease.role == "owner" or row["actor"] == lease.sid
            candidates = [r["id"] for r in db.execute(active) if allowed(r) and needs_recovery(r)]
            if not candidates:
                return deliver and turns.exists(db, "handoff_publications")
        with self.project.transaction(write=True) as db:
            self.project.authorize(db, lease, "write")
            for job in candidates:
                row=db.execute(active+" AND id=?",(job,)).fetchone()
                if row is None or not allowed(row):continue
                if needs_recovery(row):
                    invalid = invalid_process_identity(row["owner_pid"],row["owner_birth"])
                    if invalid:
                        db.execute("INSERT INTO changes(event,actor,subject) VALUES('invalid_job_owner','recovery',?)", (job,))
                    elif commit_queue.restore(db, self.project, lease if deliver else None, row):
                        continue
                    state="stopped" if row["status"]=="queued" else "unknown"
                    db.execute("UPDATE jobs SET status=?,stopped=1 WHERE id=?", (state,row["id"]))
                    tool_events.failed(db,row["id"],state,None)
        return deliver

    @staticmethod
    def _chat(db, lease, chat):
        row = db.execute("SELECT * FROM chats WHERE id=? AND actor=?", (chat,lease.sid)).fetchone()
        if row is None:
            raise AccessDenied("会话不属于当前操作者")
        return row

    def new_chat(self, lease, model=None):
        chat = uuid.uuid4().hex
        with self.project.transaction(write=True) as db:
            self.project.authorize(db,lease,"write")
            db.execute("INSERT INTO chats VALUES(?,?,?,?)", (chat,lease.sid,model.id if model else None,
                                                             model.display_name if model else None))
        return chat

    def chats(self,lease):
        with self.project.transaction() as db:
            self.project.authorize(db,lease)
            return [dict(row) for row in db.execute("SELECT * FROM chats WHERE actor=? ORDER BY rowid DESC", (lease.sid,))]

    def shared_chats(self,lease):
        with self.project.transaction() as db:
            self.project.authorize(db,lease)
            return [dict(r) for r in db.execute("SELECT id,actor,model,label FROM chats ORDER BY rowid DESC LIMIT 100")]

    def history_page(self,lease,chat,number,offset,last):
        if any(type(n) is not int or not 0 <= n < 2**63 for n in (number,offset,last)):
            raise ValueError("历史分页位置无效")
        with self.project.transaction() as db:
            self.project.authorize(db,lease)
            if not last:
                last=db.execute("SELECT COALESCE(MAX(n),0) FROM messages").fetchone()[0]
            row=db.execute(f"""SELECT m.n,m.role,substr(CAST(m.text AS BLOB),?+1,24000) AS part,
                              length(CAST(m.text AS BLOB)) AS size
                              FROM messages m JOIN {turns.history_jobs(db)} j ON j.id=m.job WHERE j.chat=? AND m.n BETWEEN ? AND ?
                              ORDER BY m.n LIMIT 1""",(offset,chat,number,last)).fetchone()
        if row is None:
            return None
        part,consumed=utf_8_decode(row["part"],"strict",False)
        end=offset+consumed
        more=end < row["size"]
        cursor=[row["n"],end,last] if more else [row["n"]+1,0,last]
        return {"role":row["role"],"part":part,"first":offset==0,"next":cursor}

    def choose(self,lease,chat,model,catalogue, *, stage="locked", previous=None):
        _verified_choice(model, catalogue)
        with self.project.transaction(write=True) as db:
            self.project.authorize(db,lease,"write")
            row = self._chat(db,lease,chat)
            if previous is not None and previous != {"model": row["model"], "stage": turns.routing_stage(db, chat, row["model"])}:
                raise ChoiceError("会话选模已更新，请重新打开会话")
            check_routing_choice(catalogue, self.project.path, model.id, stage)
            turns.save_routing_stage(db, chat, stage)
            db.execute("UPDATE chats SET model=?,label=? WHERE id=?", (model.id,model.display_name,chat))

    def history(self,lease,chat):
        with self.project.transaction() as db:
            self.project.authorize(db,lease)
            self._chat(db,lease,chat)
            rows = db.execute(f"""SELECT m.role,m.text AS content FROM messages m JOIN {turns.history_jobs(db)} j ON m.job=j.id
                                 WHERE j.chat=? ORDER BY m.n""", (chat,))
            return [dict(r) for r in rows]

    @staticmethod
    def _existing(db, chat, submission):
        key, fingerprint = submission
        stored = db.execute("""SELECT j.status, s.fingerprint FROM send_intents s JOIN jobs j ON j.id=s.job
                               WHERE s.key=? AND j.chat=?""", (key,chat)).fetchone()
        if stored and stored["fingerprint"] != fingerprint:
            raise Busy("同一发送标识已用于其他消息")
        return stored["status"] if stored else None

    def submitted(self, lease, chat, submission):
        with self.project.transaction() as db:
            self.project.authorize(db, lease, "write")
            self._chat(db, lease, chat)
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='send_intents'").fetchone():
                return self._existing(db, chat, submission)

    def _new_submission(self, db, chat, submission):
        db.execute("""CREATE TABLE IF NOT EXISTS send_intents(key TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                      job TEXT UNIQUE NOT NULL REFERENCES jobs(id))""")
        previous = self._existing(db, chat, submission)
        if previous:
            raise AlreadySubmitted(previous)

    def bind_for_send(self, db, row, catalogue, expected):
        """Resolve and, on the first send, persist the choice inside the reservation transaction."""
        chat = row["id"]
        if row["model"] is None and row["label"] is None and expected is not None:
            model = _verified_choice(expected, catalogue)
            check_routing_choice(catalogue, self.project.path, model.id, "balanced")
            turns.save_routing_stage(db, chat, "balanced")
            db.execute("UPDATE chats SET model=?,label=? WHERE id=?", (model.id, model.display_name, chat))
            return model
        model = catalogue.match(row["model"], row["label"])
        if expected is not None and model != expected:
            raise ChoiceError("会话模型已改变，请重新选择")
        check_routing_choice(catalogue, self.project.path, model.id, turns.routing_stage(db, chat, model.id))
        return model

    @staticmethod
    def validate_prompt(prompt):
        if not isinstance(prompt,str) or not prompt.strip() or len(prompt.encode("utf-8")) > 65536:
            raise ValueError("请输入 1 至 65536 字节的任务内容")

    def _bind_connector(self, db, lease, chat, selection):
        if not selection:
            return None
        from . import tool_permissions
        from .toolpack_router import ProjectConnector
        resolve = getattr(self, "selected_mcp", None)
        if not resolve:
            raise PermissionError("当前工程无法核验科研连接器")
        who = tool_permissions.scope(chat, lease)

        def require_access(connection):
            if tool_permissions.sandbox_required(connection, who):
                raise tool_permissions.ToolDenied("容器沙箱禁止访问外部科研连接器，请取消本轮选择")

        def current():
            # Discovery itself may open a network connection or start a local process.
            with self.project.transaction() as fresh:
                require_access(fresh)
            return resolve(selection)

        require_access(db)
        return ProjectConnector(selection["name"], current, selection["version"])

    def enqueue(self,lease,chat,catalogue,prompt, *, submission=None, expected=None, open_chat=None, turn=None, user_draft=None):
        self.validate_prompt(prompt)
        with self._mutex:
            if self.closing:
                raise Busy("工作台正在结束任务")
            key=uuid.uuid4().hex
            with self.project.registering(key), self.project.transaction(write=True) as db:
                self.project.authorize(db,lease,"write")
                if open_chat is not None:
                    open_chat(db)
                row = self._chat(db,lease,chat)
                if submission:
                    self._new_submission(db, chat, submission)
                    if open_chat is None and (turn or {}).get("decision") is None:
                        turns.require_acknowledged(db, lease, chat)
                model = self.bind_for_send(db, row, catalogue, expected)
                active = db.execute("SELECT id FROM jobs WHERE chat=? AND status IN (?,?,?,?)", (chat,*ACTIVE)).fetchone()
                if active:
                    raise Busy("此会话已有排队、进行中或终态待确认的任务")
                library = getattr(self, "library", None)
                panel = (lambda **args: library.agent_notebook(self.project, lease, **args)) if library else None
                grant = getattr(library, "agent_memory_grant", None)
                bound = self._bind_connector(db, lease, chat, (turn or {}).get("researchConnector"))
                task = Task(key,lease,chat,catalogue,model,prompt,selected_mcp=bound,user_draft=user_draft,turn=turn,panel_notebook=panel,project_path=self.project.path,host_project=self.project,
                            routing_stage=turns.routing_stage(db, chat, model.id),
                            agent_memory=grant(self.project,lease,turn) if grant and (turn or {}).get("memorySources") else None)
                db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth)
                              VALUES(?,?,?,?,?,?,'queued',?,?)""",
                           (task.id,chat,lease.sid,lease.generation,model.id,model.display_name,*self.process))
                memories=(turn or {}).get("memorySources",[])
                receipts = []
                memory_policy.blocks(db,lease,memories,receipts=receipts)
                memory_policy.record(db,key,receipts)
                from . import skill_sources
                skill_sources.record(db,key,(turn or {}).get("skillSources",[]))
                if turn is not None:
                    turns.reserve(db,task)
                    supplements.reserve(db,task)
                if submission:
                    db.execute("INSERT INTO send_intents VALUES(?,?,?)", (*submission, key))
            self._originals[task.id] = task
            if library is not None and hasattr(library, "cancel_signals"):
                with library.cancel_lock:
                    library.cancel_signals[(self.project.key,task.id)] = task.cancelled
        if turn is not None and self.live is not None:
            self.live.watch(self.project.id,task)
        return task

    def status(self,job,lease):
        with self.project.transaction() as db:
            self.project.authorize(db,lease)
            row=db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()
            if row is None:
                raise ValueError("工程内无此任务")
            return row[0]

    def prior_claim(self,lease,chat):
        with self.project.transaction() as db:
            self.project.authorize(db,lease)
            self._chat(db,lease,chat)
            row=db.execute("SELECT status,owner_pid FROM jobs WHERE chat=? AND status IN (?,?,?,?)",
                           (chat,*ACTIVE)).fetchone()
            return dict(row) if row else None

    def stop(self,lease,job):
        # Signal an authorized local stop before waiting on the executor's workspace
        # write lock. Durable cancellation below rechecks the current lease.
        with self._mutex:
            task = self._originals.get(job)
        with self.project.transaction() as db:
            self.project.authorize(db,lease)
            row = db.execute("SELECT actor FROM jobs WHERE id=?", (job,)).fetchone()
            if not row or (row[0] != lease.sid and lease.role != "owner"):
                raise AccessDenied("Stop requires the job owner or project owner")
            if task is not None:
                task.cancelled.set()
        with self.project.transaction(write=True) as db:
            self.project.authorize(db,lease)
            row = db.execute("SELECT actor FROM jobs WHERE id=?", (job,)).fetchone()
            if not row or (row[0] != lease.sid and lease.role != "owner"):
                raise AccessDenied("无权停止此任务")
            db.execute("UPDATE jobs SET stopped=1 WHERE id=?", (job,))

    def _check(self, db, task):
        self.project.authorize(db,task.lease,"write")
        turn_permission.validate(db,task.id)

        row = db.execute("SELECT stopped,status FROM jobs WHERE id=?", (task.id,)).fetchone()
        if not row or row["stopped"] or row["status"] not in ("queued","armed","sent"):
            raise AccessDenied("任务已停止或已失效")

    def _send(self,task,send, *, business=False):
        from .event_log import get_workspace_guard_lock
        files=(task.turn or {}).get("files",()) if business else ()
        paths={f["stagedPath"] for f in files if isinstance(f,dict) and "stagedPath" in f}
        mentions = (*task.rule_paths, *(task.turn or {}).get("mentionedPaths", ())) if business else ()
        memory = (task.turn or {}).get("memorySources", ())
        protected=business and (paths or task.history_paths or mentions or task.history_mentions
                                or memory or task.history_memory)
        guard=get_workspace_guard_lock(self.project.path) if protected else nullcontext()
        with guard, self.manager.admit(task.catalogue.endpoint), self.project.transaction(write=True) as db:
            self._check(db,task)
            if business:
                if protected:
                    _check_staged(self.project.path,paths,task.history_paths)
                if mentions or task.history_mentions:
                    from . import workspace_mentions
                    try:
                        workspace_mentions.check_paths(self.project.path, mentions)
                        workspace_mentions.check_history(self.project.path, task.history_mentions)
                    except PermissionError as error:
                        raise AccessDenied("本轮或历史工程引用已受保护，已停止本次发送") from error
                if (task.turn or {}).get("teamSkills"):
                    raise AccessDenied("旧任务使用了已移除的团队技能")
                memory_policy.check_dispatch(db,task,memory)
                if task.cancelled.is_set():
                    raise AccessDenied("任务已停止")
                task.receipt.write_attempted = True
                task.receipt.http_complete = task.receipt.message_complete = False
            send()
            if business:
                db.execute("UPDATE jobs SET status='sent' WHERE id=?", (task.id,))

    def _request(self,task,stack):
        with self.project.transaction() as db:
            self._check(db,task)
        prompt=_current_prompt(task)
        cat = task.catalogue
        owner = stack.enter_context(self.manager.connect(cat.endpoint))
        if process_key(owner) != cat.process:
            raise ChoiceError("管理端进程已改变，请刷新模型目录")
        now = Catalogue(cat.endpoint,cat.process,wire.published(owner,lambda send: self._send(task,send)))
        current = _verified_choice(task.model, now)
        _verify_reviewer(task, now)
        task = replace(task, catalogue=now, model=current)
        from .event_log import get_workspace_guard_lock
        with get_workspace_guard_lock(self.project.path), self.project.transaction() as db:
            self._check(db,task)
            draft = (task.turn or {}).get("draft", task.prompt)
            sources=set()
            access = memory_policy.replay_access(db,task.lease,task.chat)
            history = compaction.history(db,task.lease,task.chat,_reference_draft(task),
                                         source_turns=sources,memory_access=access)
            task=replace(task,history_paths=turns.staged_paths(db,sources),
                         history_memory=memory_policy.replay_sources(access,sources),
                         memory_filtered=any(grant is None for grant in access.values()),
                         history_mentions=turns.mentioned_paths(db,sources))
            memory=memory_policy.context(db,task.lease,(task.turn or {}).get("memorySources",[]))
        history.append({"role":"user","content":prompt+memory})
        # Read after model negotiation, outside the personal store's write transaction.
        defaults = self.read_layers()
        with get_workspace_guard_lock(self.project.path), self.project.transaction(write=True) as db:
            self._check(db,task)
            layers = instruction_layers.active(db,task.lease,task.chat,defaults)
            turn_files = (task.turn or {}).get("files") or []
            targets = [f.get("path") or f.get("name","") for f in turn_files if isinstance(f,dict)]
            targets.extend((task.turn or {}).get("ruleTargetPaths", ()))
            resolved = instruction_layers.resolve_hierarchical_instructions(
                workspace_path=self.project.path, project=self.project, target_paths=targets, prompt_text=draft,
                host_text=layers.get("host", ""), project_text=defaults.get("project"),
                chat_text=layers.get("chat", ""))
            instructions = resolved["rendered"]
            task = replace(task,rule_paths=instruction_layers.source_paths(resolved["hits"]))
            body = message_body(task.model,history,instructions)
            instruction_layers.record(db,task.id,{},resolved["hits"])
            db.execute("UPDATE jobs SET status='armed' WHERE id=?", (task.id,))
        from . import harness_rules
        from .services import context_slots
        base_sys = body.get("system", "") + harness_rules.prompt(draft, "execution" if harness_chat.binding.get() else "intake")
        if harness_chat.binding.get():
            base_sys = base_sys + harness_chat.context(self.project.path, harness_chat.binding.get())
        is_research_turn = bool((task.turn or {}).get("options", {}).get("mode") in ("research", "plan"))
        body["system"] = context_slots.build_stable_system_prefix(
            base_sys,
            project_path=self.project.path,
            include_skill_index=is_research_turn,
        )
        from . import request_scope
        with request_scope.scope(self.project, task.lease, task.chat, task.id, task.model, rules=instructions,
                                 memory=memory, files=turn_files, routing_stage=task.routing_stage,
                                 official_mode=_official_mode(task), official_prompt=task.prompt):
            return self._answer(task, owner, body)

    def _answer(self, task, owner, body):
        if "options" not in (task.turn or {}):
            usage = {}
            _append_official_inputs(task, body)
            text = wire.answer(owner,body,task.model,lambda send:self._send(task,send,business=True),task.receipt, usage=usage)
            telemetry.record_model_reply(task, task.model.id, usage)
            return text
        connector = task.turn.get("researchConnector")
        proj = getattr(self, "project", None)
        proj_path = getattr(proj, "path", None)
        cfg_opts = {
            **dict(task.turn["options"]),
            "chatId": task.chat,
            "projectId": getattr(proj, "id", ""),
            "workspacePath": str(proj_path) if proj_path is not None else "",
        }
        if connector:
            from .tool_capabilities import check
            from .event_log import get_workspace_guard_lock
            with get_workspace_guard_lock(self.project.path):
                check("sciauto_mcp_summary", self.project.path)
                body = turns.configure(body,cfg_opts,task.turn["files"],task.selected_mcp or connector)
        else:
            body = turns.configure(body,cfg_opts,task.turn["files"])
        if task.turn["options"]["mode"] == "research":
            return self._research(task, owner, body)
        resp_style = str(task.turn.get("responseStyle") or "")
        if resp_style and isinstance(body.get("messages"), list):
            from .services import context_slots

            body = {
                **body,
                "messages": context_slots.append_ephemeral_turn_tail(
                    body["messages"],
                    response_style=resp_style,
                ),
            }
        _append_official_inputs(task, body)
        answer = self._stream(task, owner, body)
        if answer[0] == "tool_use":
            call = research_turn.single_call(*answer)
            if turn_permission.wait(self,task,call,body) is False:
                raise AccessDenied("本次工具操作未获授权")
            if cfg_opts["mode"]=="solo" and not turns.reply_text(answer[1]).strip():
                return self._solo_reply(task,owner,body,answer[1],call)
        return answer

    def _solo_reply(self,task,owner,body,blocks,call):
        self._guard(task)
        result,figure=turns.prepare_solo(task,call,self.project.path.name)
        # Reuse the authorized main request once. Never recover earlier attachment bytes
        # from the database, reassemble memories or offer tools to the synthesis.
        follow={k:v for k,v in body.items() if k not in ("tools","tool_choice")}
        follow["messages"]=[*body["messages"],{"role":"assistant","content":blocks},
                            {"role":"user","content":[result]}]
        self._guard(task)
        reason,reply=self._stream(task,owner,follow)
        self._guard(task)
        text=turns.reply_text(reply)
        if reason!="end_turn" or not text.strip() or any(b["type"]=="tool_use" for b in reply):
            raise ValueError("工具结果未获得完整的最终回复")
        return turns.SoloReply(blocks,result,figure,text)

    def _research(self, task, owner, body):
        with self.project.transaction() as db:
            self._check(db, task)
            if not research_turn._is_turn_plan_mode(task):
                agent_exchange.configure(db, task, body)
        _append_official_inputs(task, body)
        return research_turn.run(task,body,lambda data:self._stream(task,owner,data),
                                 lambda:self._guard(task),self.science_connector,lambda:self.next_supplements(task),
                                 lambda call:turn_permission.wait(self,task,call,body),
                                 lambda result:self._tool_result(task,result),self._agent_call)

    def _agent_call(self, task, call):
        with self.project.transaction(write=True) as db:
            self._check(db, task)
            result = agent_exchange.execute(db, task, call)
        return json.dumps(result, ensure_ascii=False)

    def _guard(self,task):
        if task.cancelled.is_set():
            raise AccessDenied("Job stopped")
        self.live.check()
        with self.project.transaction() as db:
            self._check(db,task)

    def _tool_result(self,task,result):
        with self.project.transaction(write=True) as db:
            self._check(db,task)
            tool_events.finish(db,task.id,"error" if result.get("is_error") else "result",result["content"],result["tool_use_id"])

    def next_supplements(self,task):
        with self.project.transaction(write=True) as db:
            self._check(db,task)
            return supplements.bind(db,task.id)

    def _stream(self,task,owner,body):
        from . import parallel_subagents
        lane=parallel_subagents.current_lane.get()
        outgoing = _with_agent_memory(task, body, parallel_subagents.current_memory_focus.get()) if lane else body
        def dispatch(send):
            if outgoing is body:
                return self._send(task, send, business=True)
            from .event_log import get_workspace_guard_lock
            with get_workspace_guard_lock(self.project.path):
                if not task.agent_memory.valid():
                    raise AccessDenied("子智能体记忆共享授权已变更")
                return self._send(task, send, business=True)
        def check():
            self._guard(task)
            parallel_subagents.checked_lane()
        def publish(index,part):
            check()
            if lane:
                parallel_subagents.publish_delta(index,part)
            else:
                self.live.push(task.id,index,part)
        choices=task.catalogue
        policy=(task.turn or {}).get("reviewerPolicy") or {}
        if lane and policy.get("mode")=="model" and policy.get("model")==body.get("model"):
            choices=self.manager.catalogue(task.catalogue.endpoint)
            _verify_reviewer(task, choices)
        response_model = next((item for item in choices.items if item.id==body.get("model")),None)
        if response_model is None:
            raise ChoiceError("本轮所选型号已离开获准目录")
        usage = {}
        from . import request_scope
        with (request_scope.scope(self.project,task.lease,task.chat,task.id,response_model,child=lane[1]) if lane else nullcontext()):
            answer = wire.streaming(owner,outgoing,response_model,dispatch,
                                    Round() if lane else task.receipt,publish,check,usage=usage)
        # Persist the first main request with tools once, even without explicit Skills.
        # A reviewer or a later synthesis step must not replace that evidence.
        if not lane and (body.get("tools") or (task.turn or {}).get("skillSources")) and not task.tool_offer_recorded.is_set():
            from . import skill_sources
            with self.project.transaction(write=True) as db:
                self._check(db,task)
                skill_sources.record_offered(db,task.id,body.get("tools") or [])
            task.tool_offer_recorded.set()
        sources=(task.turn or {}).get("experienceSources",[])
        if sources and not lane:
            with self.project.transaction(write=True) as db:
                self._check(db,task)
                db.execute("CREATE TABLE IF NOT EXISTS turn_experience_sources(job TEXT PRIMARY KEY,sources TEXT)")
                db.execute("INSERT OR IGNORE INTO turn_experience_sources VALUES(?,?)",(task.id,json.dumps(sources)))
        if not lane and any(b.get("type")=="tool_use" and b.get("name")=="sciauto_edit_file" for b in answer[1]):
            from . import edit_decisions
            with self.project.transaction(write=True) as db:
                self._check(db,task)
                edit_decisions.record_request(db,task,response_model.id,body,answer[1])
        child_usage = parallel_subagents.current_usage.get() if lane else None
        if isinstance(child_usage, dict):
            child_usage.update(usage)
        else:
            telemetry.record_model_reply(task, response_model.id, usage, answer[1])
        return answer

    def save_completed(self,task,answer):
        with self.project.transaction(write=True) as db:
            self._check(db,task)
            commit_queue.save(db,task.id,task.prompt,answer)

    def _publish(self,task,answer):
        prepared=None
        if isinstance(answer,turns.SoloReply):
            prepared=answer
            answer=("tool_use",answer.blocks)
        elif (isinstance(answer,tuple) and answer[0]=="tool_use" and task.turn
                and task.turn.get("options",{}).get("mode")=="solo"):
            calls=[b for b in answer[1] if b.get("type")=="tool_use"]
            durable_tools = {"sciauto_dag_workflow", "sciauto_cli_factory", "bound_scientific_cli"}
            call = calls[0] if len(calls) == 1 else {}
            tool_name = call.get("name")
            if tool_name == "sciauto_call_tool":
                tool_name = (call.get("input") or {}).get("tool_name")
            if tool_name in durable_tools:
                from . import agent_tools
                def guard():
                    with self.project.transaction() as db:
                        self._check(db,task)
                guard()
                ctx=agent_tools.context_for_task(task,call_id=call["id"],guard=guard)
                prepared=(ctx,agent_tools.execute_tool(ctx,call["name"],call["input"]))
        with self.project.transaction(write=True) as db:
            self._check(db,task)
            if isinstance(answer,research_turn.Reply):
                return commit_queue.deliver(db,task.id,task.prompt,answer,self.project.path.name)
            elif task.turn is not None:
                if "options" not in task.turn:
                    answer = ("end_turn",[{"type":"text","text":answer}])
                answer = turns.complete(db,task,*answer,self.project.path.name,prepared=prepared)
            db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)",
                           [(task.id,"user",task.prompt),(task.id,"assistant",answer)])
            db.execute("UPDATE jobs SET status='done' WHERE id=?", (task.id,))
            turn_permission.settle(db,task.id,"done")

    def _fail(self,task,error):
        receipt = task.receipt
        unknown = receipt.write_attempted and not (receipt.http_complete and receipt.message_complete)
        status = "unknown" if unknown else ("stopped" if isinstance(error, AccessDenied) else "failed")
        with self.project.transaction(write=True) as db:
            changed = db.execute("UPDATE jobs SET status=? WHERE id=? AND status IN ('queued','armed','sent')",
                                 (status,task.id))
            if not changed.rowcount:
                current = db.execute("SELECT status FROM jobs WHERE id=?", (task.id,)).fetchone()
                return current[0] if current else status
            tool_events.failed(db,task.id,status,error)
            if status == "failed":
                turns.remember_failure(db, task, error)
            commit_queue.forget(db,task.id)
            turn_permission.settle(db,task.id,"stopped")
        return status

    def abandon_unstarted(self,task):
        with self._mutex:
            if self._originals.get(task.id) is not task or task.id in self._running or task.id in self._owners:
                raise Busy("任务已经开始或结束")
            self._fail(task,AccessDenied("任务未能交给执行线程"))
            if self.live is not None:
                self.live.discard(task.id)
            self._originals.pop(task.id)
            self.project.release(task.id)

    def run(self,task):
        with self._mutex:
            if self._originals.get(task.id) is not task or task.id in self._running or task.id in self._owners:
                raise Busy("不能重复执行同一任务")
            self._running.add(task.id)
        stack = ExitStack()
        status = "unknown"
        saved = False
        token=None
        phase_token=None
        try:
            with self.project.transaction() as db:self._check(db,task)
            draft=(task.turn or {}).get("draft",task.user_draft if task.user_draft is not None else task.prompt)
            ref,notice=harness_chat.route(self.project.path,task.chat,draft,request_id=task.id)
            token=harness_chat.binding.set(ref)
            if ref:
                pkg=harness_chat.h.get_package(self.project.path,ref[0])
                phase_token=harness_chat.phase_binding.set(next((t["runId"] for t in pkg["tasks"].values() if t.get("writer")==task.chat),None))
            if notice:
                answer=("end_turn",[{"type":"text","text":notice}]) if "options" in (task.turn or {}) else notice
            else:
                answer=self._request(task,stack)
            if isinstance(answer,research_turn.Reply):
                self.save_completed(task,answer)
                saved = True
            self._publish(task,answer)
            if isinstance(answer,research_turn.Reply) and answer.handoff_utilization is not None:
                commit_queue.publish_ready_handoffs(self.project,task.lease,task.id)
                if getattr(answer, "auto_spawn_clean_window", False) and getattr(self, "library", None) is not None:
                    relay_fn = getattr(self.library, "auto_relay_clean_chat", None)
                    if callable(relay_fn):
                        try:
                            relay_fn(self.project.id, task.chat, job=task.id)
                        except (OSError, ValueError, RuntimeError):
                            pass
            status = "done"
        except (OSError,ValueError,RuntimeError,sqlite3.OperationalError) as error:
            status = self._fail(task,error)
        except Exception as error:
            # Preserve the traceback of adapter bugs, but never leave a departed
            # worker marked as running. Staged replies belong to commit recovery.
            if not saved:
                status = self._fail(task, error)
            raise
        finally:
            if phase_token is not None:harness_chat.phase_binding.reset(phase_token)
            if token is not None:harness_chat.binding.reset(token)
            with self._mutex:
                if self.live is not None:
                    self.live.discard(task.id)
                self._running.discard(task.id)
                if status == "unknown":
                    self._owners[task.id] = stack
                else:
                    stack.close()
                    self._originals.pop(task.id,None)
                    self.project.release(task.id)
        if self.live is not None:self.live.complete(self.project.id,task,status)
        return status

    def begin_close(self):
        with self._mutex, self.project.transaction(write=True) as db:
            self.closing = True
            db.executemany("UPDATE jobs SET stopped=1 WHERE id=?", [(key,) for key in self._originals])

    def outstanding(self):
        with self._mutex:
            return list(self._originals)

    def retained_after_run(self, job, project, lease, chat, owner):
        """Only an unwound request can be detached from its local owner."""
        with self._mutex:
            task = self._originals.get(job)
            return (task is not None and job in self._owners and job not in self._running
                    and self.process == owner and task.chat == chat
                    and (self.project.id, self.project.key, self.project.db_key) == (project.id, project.key, project.db_key)
                    and (task.lease.sid, task.lease.generation) == (lease.sid, lease.generation))

    def release_retained(self, job):
        with self._mutex:
            try:
                self._owners.pop(job).close()
            except (OSError, RuntimeError):
                logging.getLogger(__name__).warning("模型连接清理异常，本地任务已释放。")
            finally:
                self._originals.pop(job)
                self.project.release(job)

    def release_exited_manager(self, job):
        with self._mutex:
            task = self._originals[job]
            if job not in self._owners or job in self._running:
                return False
            # A registered gateway lives in this process. Shutdown cannot wait
            # for itself. Leave the durable unknown job and receipts untouched.
            if task.catalogue.process != self.process and not definitely_exited(*task.catalogue.process):
                return False
            self.release_retained(job)
            return True
