"""Conversation options and completed structured turns, scoped to an authorized project transaction."""
import json
import time
from dataclasses import dataclass
from threading import Event, Lock
from collections import deque

from sciauto.sqlite_utils import ensure_tables, table_exists as exists


from sciauto.messages import TARGET_MODEL
from .models import ChoiceError, EFFORT_LEVELS, default_turn_options, supports_effort, validate_turn_options
from .project import AccessDenied, Busy
from . import agent_tools, csv_figure, tool_events

agent_tools.ensure_registered()

EFFORT = EFFORT_LEVELS
TOOL = {"name": "sciauto_project_info", "description": "Read the current SCIAuto project title.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}


def routing_stage(db, chat, model):
    if exists(db, "chat_routing"):
        row = db.execute("SELECT stage FROM chat_routing WHERE chat=?", (chat,)).fetchone()
        if row:
            return row[0]
    return "locked" if model else "balanced"


def save_routing_stage(db, chat, stage):
    db.execute("CREATE TABLE IF NOT EXISTS chat_routing(chat TEXT PRIMARY KEY REFERENCES chats(id),stage TEXT NOT NULL)")
    db.execute("INSERT OR REPLACE INTO chat_routing VALUES(?,?)", (chat, stage))


def defaults(model):
    return default_turn_options(model)


def validate(model, options, published=None):
    agent_tools.ensure_registered()
    return validate_turn_options(model, options, published, pending_catalogue=published is None)


def settings(db, chat, model):
    if exists(db, "chat_options"):
        row = db.execute("SELECT options FROM chat_options WHERE chat=? AND model=?", (chat, model)).fetchone()
        if row:
            return validate(model, json.loads(row[0]))
    return defaults(model)


def save(db, chat, model, options, *, published=None):
    validate(model, options, published)
    core_options = {"effort": options["effort"], "mode": options["mode"]}
    db.execute("CREATE TABLE IF NOT EXISTS chat_options(chat TEXT PRIMARY KEY,model TEXT,options TEXT)")
    db.execute("INSERT OR REPLACE INTO chat_options VALUES(?,?,?)", (chat, model, json.dumps(core_options)))


def reviewer_choice(db,chat):
    if exists(db,"chat_review_choice"):
        row=db.execute("SELECT policy FROM chat_review_choice WHERE chat=?",(chat,)).fetchone()
        if row: return json.loads(row[0])
    return {"mode":"auto"}


def pending_receipt(db, lease, chat):
    if exists(db, "turn_pending"):
        row = db.execute("""SELECT p.intent FROM turn_pending p CROSS JOIN jobs j ON j.id=p.job
                            WHERE j.chat=? AND j.actor=? AND j.generation=?""",
                         (chat, lease.sid, lease.generation)).fetchone()
        if row:
            return {"id": chat, "intent": row[0]}


def require_acknowledged(db, lease, chat):
    # Recheck inside the reservation transaction, even for a legacy or stale client.
    if pending_receipt(db, lease, chat):
        raise Busy("此会话有待核对的消息，请先刷新会话并核对发送状态。")
    if exists(db, "home_pending") and db.execute(
            """SELECT 1 FROM home_pending p JOIN home_submissions h ON h.chat=p.chat
               WHERE p.chat=? AND h.actor=? AND h.generation=?""", (chat, lease.sid, lease.generation)).fetchone():
        raise Busy("请先核对当前会话的首发状态。")


def _reserve_receipt(db, task, intent):
    db.execute("""CREATE TABLE IF NOT EXISTS turn_pending(
        job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, intent TEXT NOT NULL)""")
    db.execute("INSERT INTO turn_pending(job,intent) VALUES(?,?)", (task.id, intent))


def reserve(db, task):
    turn = task.turn
    if "options" in turn:
        validate_turn_options(task.model.id, turn["options"], task.model)
    if "receiptIntent" in turn:
        _reserve_receipt(db, task, turn.pop("receiptIntent"))
    if "options" in turn and settings(db, task.chat, task.model.id) != turn["options"]:
        raise ChoiceError("会话选项已改变，请刷新")
    from . import turn_decisions
    if "options" in turn:
        turn_decisions.consume(db, task, turn.get("decision"))
    if "options" in turn and turn["options"].get("mode") == "plan":
        turn["planMode"] = True
        turn["options"] = {**turn["options"], "mode": "research", "planMode": True}
    if "options" in turn:
        turn["allowPartialMaxTokens"] = True
    db.execute("""CREATE TABLE IF NOT EXISTS conversation_turns(
        job TEXT PRIMARY KEY REFERENCES jobs(id), draft TEXT, files TEXT, started INTEGER,
        finished INTEGER, blocks TEXT, result TEXT)""")
    started = int(time.time()*1000)
    values = (task.id, turn["draft"], json.dumps(turn["files"]), started)
    db.execute("INSERT INTO conversation_turns(job,draft,files,started) VALUES(?,?,?,?)", values)
    if "reviewerPolicy" in turn:
        db.execute("CREATE TABLE IF NOT EXISTS chat_review_choice(chat TEXT PRIMARY KEY REFERENCES chats(id),policy TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO chat_review_choice VALUES (?,?)",(task.chat,json.dumps(turn["reviewerPolicy"])))
    agent_tools.bind_task_db(db, task)


PLAN_MODE_SYSTEM_GUIDE = (
    "\n\n【只读规划模式 (Plan Mode)】当前处于纯只读勘察与方案设计阶段："
    "1. 请先使用只读工具查看工程真实文件、目录结构或数据摘要，严禁尝试任何写文件或破坏性执行；"
    "2. 若存在需要人类拍板的方法路线分歧，请调用 `sciauto_ask_question` 提供带推荐项的选项卡片；"
    "3. 完成勘察后输出结构清晰的实施计划（目标、分步验证与风险），以便用户一键点击『批准并立即继续 (Proceed)』转入执行。"
)


def configure(body, options, files=(), connector=None):
    if options["effort"] != "default":
        body.update(thinking={"type":"adaptive"}, output_config={"effort":options["effort"]})
    else:
        body.pop("thinking", None)
        body.pop("output_config", None)
    is_plan = bool(options.get("mode") == "plan" or options.get("planMode"))
    if options["mode"] == "solo":
        body["tools"] = [TOOL, csv_figure.SCHEMA] if any(map(csv_figure.is_csv, files)) else [TOOL]
    if options["mode"] in ("research", "plan"):
        if body.get("max_tokens") == 8192:
            body["max_tokens"] = 16384
        prompt_text = ""
        msgs = body.get("messages")
        if isinstance(msgs, list) and msgs:
            from . import builtin_harness
            from .services import context_slots
            builtin_harness.ensure_research_system_prompt(body)
            ws_opt = options.get("workspacePath")
            body["system"] = context_slots.build_stable_system_prefix(
                str(body.get("system") or ""),
                project_path=ws_opt,
                include_skill_index=bool(ws_opt),
            )
            last_c = msgs[-1].get("content", "")
            prompt_text = last_c if isinstance(last_c, str) else json.dumps(last_c, ensure_ascii=False)
        base_opts = dict(options)
        if "chatId" in base_opts and "cacheStable" not in base_opts:
            base_opts["cacheStable"] = True
        eff_opts = {**base_opts, "mode": "research", "planMode": True} if is_plan else base_opts
        if is_plan:
            body["system"] = (str(body.get("system") or "") + PLAN_MODE_SYSTEM_GUIDE).strip()
        from . import research_turn, toolpack_router

        if eff_opts.get("cacheStable") and prompt_text:
            # Add-only sticky mount: the prompt may add a needed pack once; it never removes packs mid-session.
            toolpack_router.mount_intent_packs(
                str(eff_opts.get("chatId") or ""),
                prompt_text,
                project_id=str(eff_opts.get("projectId") or ""),
                workspace_path=eff_opts.get("workspacePath"),
                plan_mode=is_plan,
            )
        eff_prompt = "" if eff_opts.get("cacheStable") else prompt_text
        if tools := research_turn.offered(files, connector, prompt=eff_prompt, options=eff_opts):
            body["tools"] = tools
    return body


@dataclass(frozen=True)
class SoloReply:
    blocks: list
    result: dict
    figure: tuple | None
    text: str


def _check_figure(task):
    from .tool_capabilities import check
    from . import builtin_harness
    root=getattr(task,"project_path",None)
    check(csv_figure.NAME,root)
    builtin_harness.check_write_gate(root,csv_figure.NAME,chat=getattr(task,"chat",None))


def prepare_solo(task,call,title):
    """Stage only the two offered solo tools. Nothing is published until the reply commits."""
    figure=None
    if call["name"]==csv_figure.NAME:
        _check_figure(task)
        content,figure=csv_figure.prepare(task.id,task.turn["files"],call["input"])
    elif call["name"]==TOOL["name"] and call["input"]=={}:
        content=title
    else:
        raise ValueError("工具或参数不在授权范围")
    LiveReplies.tool_status(task.id, call, "done")
    return {"type":"tool_result","tool_use_id":call["id"],"content":content},figure


def tool_result(db, task, reason, calls, title, prepared=None):
    if (task.turn["options"]["mode"], reason, len(calls)) != ("solo", "tool_use", 1):
        raise ValueError("模型返回了未授权的工具调用")
    call = calls[0]
    if isinstance(prepared,SoloReply):
        if prepared.figure is not None:
            from . import figure_store
            _check_figure(task)
            figure_store.insert(db,*prepared.figure)
        return prepared.result
    if call["name"] == csv_figure.NAME:
        _check_figure(task)
        content = csv_figure.execute(db,task.id,task.turn["files"],call["input"])
    elif call["name"] == TOOL["name"] and call["input"] == {}:
        content = title
    elif agent_tools.is_known_tool(call["name"]):
        if prepared is None:
            ctx = agent_tools.context_for_task(task, call_id=str(call.get("id") or ""), bound_db=db)
            content = agent_tools.execute_tool(ctx, call["name"], call["input"])
        else:
            ctx,content=prepared
        agent_tools.apply_artifacts(
            db,
            task.chat,
            task.id,
            task.lease,
            figures=ctx.figures,
            notebooks=ctx.notebooks,
            file_changes=ctx.file_changes,
            manuscripts=ctx.manuscripts,
            delegations=ctx.delegations,
        )
    else:
        raise ValueError("工具或参数不在授权范围")
    return {"type":"tool_result", "tool_use_id":call["id"], "content":content}


def reply_text(blocks):
    return "\n\n".join(b["text"] for b in blocks if b["type"]=="text")


def complete(db, task, reason, blocks, title, *, prepared=None):
    calls = [b for b in blocks if b["type"] == "tool_use"]
    allow_partial = bool((getattr(task, "turn", None) or {}).get("allowPartialMaxTokens"))
    if not calls and reason != "end_turn" and not (allow_partial and reason == "max_tokens" and any(b.get("type") == "text" and b.get("text") for b in blocks)):
        raise ValueError("模型回复未完成")
    result = tool_result(db,task,reason,calls,title,prepared) if calls else None
    if result:
        tool_events.finish(db,task.id,"error" if result.get("is_error") else "result",result["content"],result["tool_use_id"])
    text = prepared.text if isinstance(prepared,SoloReply) else reply_text(blocks)
    if reason=="max_tokens":
        text += "\n\n[输出达到模型长度上限，正文未完]"
    finished = int(time.time()*1000)
    values = (finished, json.dumps(blocks), json.dumps(result), task.id)
    db.execute("UPDATE conversation_turns SET finished=?,blocks=?,result=? WHERE job=?", values)
    from . import session_plan
    bound = agent_tools._TASK_BINDINGS.get(task.id, {})
    session_plan.evolve_from_turn(
        db,
        getattr(task, "lease", None),
        getattr(task, "chat", ""),
        task.id,
        bound.get("project_path") or getattr(task, "project_path", None),
        prompt=(getattr(task, "turn", None) or {}).get("draft") or getattr(task, "prompt", ""),
        final_text=text,
        exchanges=[],
        file_changes=[],
    )
    return text


def history_jobs(db):
    # Both the original and the receiving chat must belong to the job's actor.
    source = """SELECT j.id,j.chat,j.actor AS job_actor FROM jobs j
                JOIN chats c ON c.id=j.chat AND c.actor=j.actor"""
    if exists(db, "fork_jobs"):
        source += """ UNION ALL SELECT j.id,f.branch,j.actor FROM fork_jobs f
                      JOIN jobs j ON j.id=f.job
                      JOIN chats c ON c.id=j.chat AND c.actor=j.actor
                      JOIN chats b ON b.id=f.branch AND b.actor=j.actor"""
    source = f"({source})"
    if exists(db,"rewound_jobs"):
        return f"(SELECT s.id,s.chat,s.job_actor FROM {source} s WHERE NOT EXISTS (SELECT 1 FROM rewound_jobs r WHERE r.chat=s.chat AND r.job=s.id))"
    return source


def mentioned_paths(db, source_turns):
    """Check selected historical user drafts independently of staged attachments."""
    if not source_turns or not exists(db, "conversation_turns"):
        return ()
    from .workspace_mentions import historical_refs
    rows = db.execute("""SELECT draft FROM conversation_turns
                         WHERE job IN (SELECT value FROM json_each(?))
                           AND (instr(draft, '@file:') OR instr(draft, '@folder:'))""",
                      (json.dumps(list(source_turns)),))
    return tuple(dict.fromkeys(ref for row in rows for ref in historical_refs(row[0])))


def staged_paths(db,source_turns):
    """Inspect only attachment paths from the history selected by this read transaction."""
    if not source_turns or not exists(db,"conversation_turns"):
        return frozenset()
    rows=db.execute("""SELECT DISTINCT json_extract(f.value,'$.stagedPath')
                       FROM conversation_turns t, json_each(t.files) f
                       WHERE t.job IN (SELECT value FROM json_each(?))
                         AND f.type='object' AND json_type(f.value,'$.stagedPath') IS NOT NULL""",
                    (json.dumps(list(source_turns)),))
    return frozenset(row[0] for row in rows)



FAILURE_NOTICES = {
    "tool_unknown": "本轮未完成，科研连接器的工具结果未确认。请核对工具执行记录。",
    "model_context": "模型服务报告本轮超过上下文窗口。草稿已保留，请缩短内容或新建会话。",
    "request_size": "本轮序列化请求超过本机请求容量上限（默认通道 1 MiB / 会话消息通道 32 MiB）。草稿已保留，请缩短内容或新建会话。",
}


def remember_failure(db, task, error):
    reason = getattr(error, "turn_failure", None)
    if task.turn is not None and reason in FAILURE_NOTICES:
        db.execute("UPDATE conversation_turns SET result=? WHERE job=?", (json.dumps(reason), task.id))


def failure_notice(db, lease, chat, intent_key):
    if not exists(db, "conversation_turns"):
        return None
    row = db.execute("""SELECT t.result FROM send_intents s JOIN jobs j ON j.id=s.job
                        JOIN conversation_turns t ON t.job=j.id
                        WHERE s.key=? AND j.chat=? AND j.actor=? AND j.generation=? AND j.status='failed'""",
                     (intent_key, chat, lease.sid, lease.generation)).fetchone()
    if row and row[0]:
        return next((text for code,text in FAILURE_NOTICES.items() if row[0] == json.dumps(code)), None)
    return None


def history(db, chat, *, display, after=0, job=None, evidence=False, excluded=(), included=None):
    join = "LEFT JOIN conversation_turns t ON t.job=j.id" if exists(db,"conversation_turns") else ""
    fields = "t.*" if join else "NULL AS started"
    boundary = "AND m.job=?" if job is not None else ""
    args = (chat, after, job) if job is not None else (chat, after)
    if included is not None:
        boundary += " AND m.job IN (SELECT value FROM json_each(?))"
        args += (json.dumps(list(included)),)
    if excluded:
        boundary += " AND m.job NOT IN (SELECT value FROM json_each(?))"
        args += (json.dumps(list(excluded)),)
    rows = db.execute(f"""SELECT m.n,m.job AS turn_id,m.role,m.text,{fields} FROM messages m JOIN {history_jobs(db)} j ON j.id=m.job
                      {join} WHERE j.chat=? AND m.n>? {boundary} ORDER BY m.n""", args)
    result = []
    for row in rows:
        item = {"role":row["role"], "content":row["text"]}
        if display or evidence:item["messageId"]=row["n"]
        if display and row["role"]=="assistant":
            item["turn"] = row["turn_id"]
        elif evidence:
            item["sourceTurn"] = row["turn_id"]
        if row["started"] is not None:
            decorate(row, item, result, display, evidence)
        result.append(item)
    return result


def decorate(row, item, result, display, evidence=False):
    if item["role"] == "user":
        if display:
            item.update(content=row["draft"], files=json.loads(row["files"]), createdAt=row["started"])
        return
    blocks, tool = json.loads(row["blocks"]), json.loads(row["result"])
    if isinstance(tool,list):
        return research_history(row,item,result,display,blocks,tool,evidence)
    if display:
        item["createdAt"] = row["finished"]
        thinking_txt = "\n".join(b.get("thinking", "") for b in blocks if isinstance(b, dict) and b.get("type") == "thinking").strip()
        if thinking_txt:
            item["thinking"] = thinking_txt[:4000]
            if len(thinking_txt) > 4000:
                item["fullThinking"] = thinking_txt[:32000]
        if tool:
            call = next(b for b in blocks if b["type"] == "tool_use" and b["id"] == tool["tool_use_id"])
            item["tool"] = {"name": call["name"], "value": tool["content"]}
            if evidence:item["tool"].update(callId=call["id"],isError=bool(tool.get("is_error")))
    elif tool:
        result.append({"role":"assistant","content":blocks})
        if item["content"].strip() and not reply_text(blocks).strip():
            # Older solo jobs kept the synthesis in messages.text only.
            result.append({"role":"user","content":[tool]})
        else:
            item.update(role="user", content=[tool])


def research_history(row,item,result,display,blocks,exchanges,evidence=False):
    from . import research_turn

    if display:
        thinking_parts = []
        for pair in exchanges:
            for b in pair[0].get("content", []):
                if isinstance(b, dict) and b.get("type") == "thinking" and b.get("thinking"):
                    thinking_parts.append(b["thinking"])
        for b in blocks:
            if isinstance(b, dict) and b.get("type") == "thinking" and b.get("thinking"):
                thinking_parts.append(b["thinking"])
        item.update(createdAt=row["finished"],tools=[card for pair in exchanges for card in research_turn.tool_cards(pair,evidence=evidence)])
        if thinking_parts:
            joined_th = "\n".join(thinking_parts).strip()
            item["thinking"] = joined_th[:4000]
            if len(joined_th) > 4000:
                item["fullThinking"] = joined_th[:32000]
    else:
        result.extend(message for pair in exchanges for message in pair)
        item["content"]=blocks


from contextlib import contextmanager
from weakref import WeakSet


class LiveReplies:
    _INSTANCES = WeakSet()
    _SUPPRESSED = {}
    _META_LOCK = Lock()

    def __init__(self, notify=None):
        self.lock = Lock()
        self.closing = Event()
        self.notify = notify
        self.scopes = {}
        self.next_update = {}
        self.pending = {}
        self.carried_text = {}
        self.meta = {}
        self.tool_steps = {}
        self.serial = 0
        self.settled = deque(maxlen=128)
        with self._META_LOCK:
            self._INSTANCES.add(self)

    def watch(self, project, task):
        with self.lock:
            self.tool_steps[task.id] = (getattr(task, "project_path", None), {})
        if self.notify is None:
            return
        scope = dict(project=project, chat=task.chat, actor=task.lease.sid)
        with self.lock:
            self.scopes[task.id] = scope
        self.notify("turn-preview", **scope)

    def _changed(self, job, *, text=False):
        # Notify only the owner. The shared event history must not contain text.
        with self.lock:
            scope = self.scopes.get(job)
            if not scope:
                return
            if text:
                now = time.monotonic()
                if now < self.next_update.get(job, 0):
                    return
                self.next_update[job] = now + 0.15
        self.notify("turn-preview", **scope)

    @classmethod
    def clear_job(cls, job):
        if not job:
            return
        with cls._META_LOCK:
            instances = list(cls._INSTANCES)
        for inst in instances:
            inst.discard(job)

    @classmethod
    def advance_step(cls, job, *, step: int, max_steps: int, active_tool: str = "", focus: str = ""):
        """Preserve prior buffered text across multi-step tool calls instead of blanking the UI bubble."""
        if not job:
            return
        now_ms = int(time.time() * 1000)
        with cls._META_LOCK:
            instances = list(cls._INSTANCES)
        for inst in instances:
            inst._advance_local_step(job, step=step, max_steps=max_steps, active_tool=active_tool, focus=focus, now_ms=now_ms)

    @classmethod
    def update_meta(cls, job, **fields):
        if not job:
            return
        with cls._META_LOCK:
            instances = list(cls._INSTANCES)
        for inst in instances:
            inst._update_local_meta(job, **fields)

    @classmethod
    def tool_status(cls, job, call, status):
        """Publish only fixed host tool names and status. Call IDs stay private."""
        from .tool_permissions import TOOLS
        if not job or status not in ("waiting", "running", "done", "failed"):
            return
        with cls._META_LOCK:
            if job in cls._SUPPRESSED:
                return
            instances = list(cls._INSTANCES)
        name = call.get("name")
        tool = name if isinstance(name, str) and name.startswith("sciauto_") and name in TOOLS else "tool"
        for inst in instances:
            inst._record_step(job, call["id"], tool, status)

    def _record_step(self, job, key, tool, status):
        with self.lock:
            if job not in self.tool_steps:
                return
            _, rows = self.tool_steps[job]
            meta = self.meta.setdefault(job, {"startedMs": int(time.time()*1000)})
            row = dict(step=meta.get("step", 1), tool=tool, status=status)
            if rows.get(key) == row:
                return
            rows[key] = row
            if len(rows) > 12:
                del rows[next(iter(rows))]
            active = next((r for r in reversed(rows.values()) if r["status"] in ("waiting","running")), None)
            meta["activeTool"] = active["tool"] if active else ""
            meta["focus"] = {"waiting":"等待工具授权", "running":"正在执行工具",
                             "done":"工具执行完成", "failed":"工具执行失败"}[(active or row)["status"]]
        self._changed(job)

    @staticmethod
    def _hide_tool_names(root):
        from . import hooks
        try:
            return root is None or bool(hooks._list_blind_locks_readonly(root, strict=True))
        except PermissionError:
            return True

    def _advance_local_step(self, job, *, step: int, max_steps: int, active_tool: str, focus: str, now_ms: int):
        with self.lock:
            blocks = self.pending.pop(job, {})
            cur_txt = "\n\n".join("".join(blocks[i]) for i in sorted(blocks)).strip()
            if cur_txt:
                prev = self.carried_text.get(job, "")
                self.carried_text[job] = (prev + "\n\n" + cur_txt).strip() if prev else cur_txt
            m = self.meta.setdefault(job, {"startedMs": now_ms})
            m.update({"step": step, "maxSteps": max_steps, "activeTool": active_tool, "focus": focus})
            self.next_update.pop(job, None)
        self._changed(job)

    def _update_local_meta(self, job, **fields):
        now_ms = int(time.time() * 1000)
        with self.lock:
            m = self.meta.setdefault(job, {"startedMs": now_ms})
            m.update({k: v for k, v in fields.items() if v is not None})
        self._changed(job)

    @classmethod
    @contextmanager
    def suppress(cls, job):
        if not job:
            yield
            return
        with cls._META_LOCK:
            cls._SUPPRESSED[job] = cls._SUPPRESSED.get(job, 0) + 1
        try:
            yield
        finally:
            with cls._META_LOCK:
                cls._SUPPRESSED[job] -= 1
                if not cls._SUPPRESSED[job]:
                    del cls._SUPPRESSED[job]

    def complete(self,project,task,status):
        if status not in ("done","failed"):return
        with self.lock:
            self.serial+=1
            self.settled.append((self.serial,task.lease.sid,project,task.chat,task.id,status))

    def completions(self,actor,cursor):
        if cursor is not None and (type(cursor) is not int or cursor<0):
            raise ValueError("完成事件位置无效")
        with self.lock:
            rows=[r for r in self.settled if r[1]==actor and cursor is not None and r[0]>cursor]
            return self.serial,rows

    def push(self, job, index, part):
        if not part:
            return
        with self._META_LOCK:
            if job in self._SUPPRESSED:
                return
        with self.lock:
            self.pending.setdefault(job, {}).setdefault(index, []).append(part)
        self._changed(job, text=True)

    def read(self, job):
        with self.lock:
            return self._buffered_text(job)

    def _buffered_text(self, job):
        blocks = self.pending.get(job, {})
        cur = "\n\n".join("".join(blocks[i]) for i in sorted(blocks))
        carried = self.carried_text.get(job, "")
        return (carried + "\n\n" + cur) if (carried and cur) else (cur or carried)

    def has_meta(self, job) -> bool:
        with self.lock:
            return job in self.meta

    def read_rich(self, job):
        now_ms = int(time.time() * 1000)
        with self._META_LOCK:
            suppressed = job in self._SUPPRESSED
        with self.lock:
            text = self._buffered_text(job)
            m = dict(self.meta.get(job) or {})
            root, rows = self.tool_steps.get(job, (None, {}))
            steps = [dict(row) for row in rows.values()]
        if suppressed:
            steps = []
            m.update(activeTool="", focus="")
        elif (steps or m.get("activeTool")) and self._hide_tool_names(root):
            for row in steps:
                row["tool"] = "tool"
            if m.get("activeTool"):
                m["activeTool"] = "tool"
        started = int(m.get("startedMs") or now_ms)
        return {
            "text": text,
            "steps": steps,
            "step": int(m.get("step") or 1),
            "maxSteps": int(m.get("maxSteps") or 1),
            "activeTool": str(m.get("activeTool") or ""),
            "focus": str(m.get("focus") or ""),
            "elapsedMs": max(0, now_ms - started),
            "pendingQuestion": m.get("pendingQuestion"),
            "pendingPlan": m.get("pendingPlan"),
            "handoffReady": bool(m.get("handoffReady")),
        }

    def discard(self, job):
        with self.lock:
            self.pending.pop(job, None)
            self.carried_text.pop(job, None)
            self.meta.pop(job, None)
            self.tool_steps.pop(job, None)
            self.next_update.pop(job, None)
            scope = self.scopes.pop(job, None)
        if scope:
            self.notify("turn-preview", **scope)

    def check(self):
        if self.closing.is_set():
            raise AccessDenied("工作台正在退出")
