"""Conversation-scoped tool policies and single-use approval receipts."""
import json
import os
from pathlib import Path
import re
import shlex
from time import time
import unicodedata
from uuid import NAMESPACE_URL, uuid5
from .event_log import record_host_db_patch, record_host_db_row
from . import tool_capabilities as _tool_capabilities
from .turns import exists

TOOLS={"terminal":"工程科研终端","literature":"文献检索","browser":"出版页浏览器","report":"工程报告写回",
       "inspect":"检查所选数据","table":"发布统计表","chart":"发布图件","verify":"核对目标产物",
       "sciauto_project_info":"读取工程信息","sciauto_read_attachment":"读取所选附件",
       "sciauto_csv_summary":"CSV 列统计","sciauto_column_notebook":"运行 Notebook",
       "sciauto_mcp_summary":"科研 MCP 连接器", "sciauto_send_artifact":"发送版本产物",
       "sciauto_open_artifact":"打开收到的版本","sciauto_artifact_feedback":"发送版本反馈"}
PRESET_SCHEMA = """CREATE TABLE IF NOT EXISTS tool_permission_presets(
    chat TEXT, actor TEXT, generation INTEGER, preset TEXT NOT NULL, PRIMARY KEY(chat, actor, generation))"""
POLICY="tool_policies"
REQUEST="tool_requests"
SCOPE="chat=? AND actor=? AND generation=?"
ACTIVE=("pending","allowed","running")
WAIT=600


class ToolDenied(PermissionError):
    pass


def schema(db):
    db.execute("PRAGMA trusted_schema=OFF")
    trig = db.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger', 'view') LIMIT 1").fetchone()
    if trig is not None:
        raise ToolDenied(f"检测到非法数据库触发器或视图: {trig[0]!r}")
    db.execute("""CREATE TABLE IF NOT EXISTS tool_policies(chat TEXT,actor TEXT,generation INTEGER,
        tool TEXT,mode TEXT NOT NULL,revision INTEGER NOT NULL,PRIMARY KEY(chat,actor,generation,tool))""")
    db.execute("""CREATE TABLE IF NOT EXISTS tool_requests(id TEXT PRIMARY KEY,chat TEXT,actor TEXT,
        generation INTEGER,job TEXT,tool TEXT,input TEXT,status TEXT,revision INTEGER,expires REAL)""")


def session_run_ids(db,chat,lease,current):
    """Use the project's host-owned run registrations for this exact grant."""
    ids = {str(current)}
    for table in ("jobs", "research_goals"):
        if not exists(db,table):
            continue
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        if {"id","chat","actor","generation"} <= columns:
            rows = db.execute(f"SELECT id FROM {table} WHERE chat=? AND actor=? AND generation=?",
                              (chat,lease.sid,lease.generation))
            ids.update(str(row[0]) for row in rows)
    return ids


def scope(chat,lease):
    return chat,lease.sid,lease.generation


def recorded_preset(db, who):
    if exists(db, "tool_permission_presets"):
        row = db.execute("SELECT preset FROM tool_permission_presets WHERE " + SCOPE, who).fetchone()
        if row is not None:
            return row[0]
    return None


def sandbox_required(db, who):
    preset = recorded_preset(db, who)
    if preset is not None:
        return preset == "sandbox_auto"
    if not exists(db, POLICY):
        return False
    # Before preset markers existed the macro wrote an all-allow policy.
    # Keep its isolation even when an individual permission was later narrowed.
    rows = dict(db.execute("SELECT tool,mode FROM tool_policies WHERE " + SCOPE, who))
    executors = ("sciauto_run_python", "sciauto_notebook_cell", "sciauto_run_command")
    if not all(name in rows for name in (*executors, "terminal")):
        return False
    from .interactive_controls import preset_tool_modes
    usual = preset_tool_modes("auto_edit", list(rows))
    return any(mode == "allow" and usual[name] != "allow" for name, mode in rows.items())


def policy(db, who, tool):
    from .tool_capabilities import SANDBOX_AUTO
    required = sandbox_required(db, who)
    if required and tool not in SANDBOX_AUTO:
        revision = 0
        if exists(db, POLICY):
            row = db.execute("SELECT revision FROM tool_policies WHERE " + SCOPE + " AND tool=?", (*who, tool)).fetchone()
            if row is not None:
                revision = row[0]
        return {"mode": "deny", "revision": revision}
    stored = stored_policy(db, who, tool)
    if not required and stored["mode"] == "allow" and recorded_preset(db, who) is None:
        from .interactive_controls import preset_tool_modes
        if preset_tool_modes("auto_edit", [tool])[tool] != "allow":
            return {**stored, "mode": "ask"}
    return stored


def stored_policy(db,who,tool):
    if tool not in TOOLS and not str(tool or "").startswith("sciauto_"):raise ValueError("工具未登记")
    if exists(db,POLICY):
        row=db.execute("SELECT mode,revision FROM tool_policies WHERE "+SCOPE+" AND tool=?",(*who,tool)).fetchone()
        if row:return dict(row)
    return {"mode":"project","revision":0}


def _policy_pk(who, tool) -> str:
    return json.dumps([*who, tool], ensure_ascii=False, separators=(",", ":"))


def _patch_request_row(db_or_path, key: str, *, status: str, revision: int | None = None) -> None:
    cols: dict[int, object] = {7: status}
    if revision is not None:
        cols[8] = int(revision)
    record_host_db_patch(db_or_path, "tool_requests", str(key), cols)


class PolicyRevisionConflict(ToolDenied):
    """Another writer already updated this policy."""


def set_policy(db,who,tool,mode,expected):
    if mode not in ("project","allow","ask","deny") or type(expected) is not int:raise ValueError("无效的工具权限")
    schema(db)
    if recorded_preset(db, who) is None and not db.execute("SELECT 1 FROM tool_policies WHERE " + SCOPE + " LIMIT 1", who).fetchone():
        db.execute(PRESET_SCHEMA)
        db.execute("INSERT INTO tool_permission_presets VALUES(?,?,?,?)", (*who, "custom"))
    prior=stored_policy(db,who,tool)
    if prior["revision"]!=expected:raise PolicyRevisionConflict("工具权限已经改变，请重新核对")
    if prior["mode"]==mode:return prior
    db.execute("INSERT OR REPLACE INTO tool_policies VALUES(?,?,?,?,?,?)",(*who,tool,mode,expected+1))
    affected=[(str(r[0]), int(r[1])) for r in db.execute("SELECT id, revision FROM tool_requests WHERE "+SCOPE+
              " AND tool=? AND status IN ('pending','allowed','running')",(*who,tool)).fetchall()]
    db.execute("UPDATE tool_requests SET status='revoked',revision=revision+1 WHERE "+SCOPE+
               " AND tool=? AND status IN ('pending','allowed','running')",(*who,tool))
    record_host_db_row(db, "tool_policies", _policy_pk(who, tool), (*who, tool, mode, expected + 1))
    for k, prev_rev in affected:
        record_host_db_patch(db, "tool_requests", k, {7: "revoked", 8: prev_rev + 1})
    return {"mode":mode,"revision":expected+1}


def effective(row,now=None):
    item=dict(row)
    if item["status"]=="pending" and item["expires"] <= (time() if now is None else now):
        item["status"]="expired"
    return item


def get(db,who,key,now=None):
    row=db.execute("SELECT * FROM tool_requests WHERE "+SCOPE+" AND id=?",(*who,key)).fetchone()
    if not row:raise ToolDenied("工具请求不属于当前会话或授权代次")
    return effective(row,now)


def request_key(who, job, action):
    return uuid5(NAMESPACE_URL,json.dumps([*who,job,action],ensure_ascii=False)).hex


def request(db,who,job,action,tool,args,now=None):
    schema(db)
    pref=policy(db,who,tool)
    raw=json.dumps(args,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
    key=request_key(who, job, action)
    status={"project":"allowed","allow":"allowed","ask":"pending","deny":"denied"}[pref["mode"]]
    end=(time() if now is None else now)+WAIT
    cur=db.execute("INSERT OR IGNORE INTO tool_requests VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (key,*who,job,tool,raw,status,0,end))
    row=get(db,who,key,now)
    if (row["tool"],row["input"])!=(tool,raw):raise ToolDenied("同一请求的工具或参数已经改变")
    if cur.rowcount:
        record_host_db_row(db, "tool_requests", key, (key, *who, job, tool, raw, status, 0, end))
    return row


def answer(db,who,key,decision,revision,now=None):
    if decision not in ("allow","deny","revoke") or type(revision) is not int:raise ValueError("工具决定无效")
    schema(db)
    row=get(db,who,key,now)
    target={"allow":"allowed","deny":"denied","revoke":"revoked"}[decision]
    if row["status"]==target and row["revision"]==revision+1:return row
    valid=("allowed","running") if decision=="revoke" else ("pending",)
    if row["status"] not in valid or row["revision"]!=revision:raise ToolDenied("工具请求已经处理、撤回或过期")
    db.execute("UPDATE tool_requests SET status=?,revision=revision+1 WHERE id=?",(target,key))
    record_host_db_patch(db, "tool_requests", key, {7: target, 8: revision + 1})
    return get(db,who,key,now)


def start(db,who,key,now=None):
    schema(db)
    row=get(db,who,key,now)
    if row["status"]!="allowed":raise ToolDenied("工具尚未获准或本次调用已结束")
    db.execute("UPDATE tool_requests SET status='running' WHERE id=?",(key,))
    record_host_db_patch(db, "tool_requests", key, {7: "running"})
    return {"id":key,"revision":row["revision"]}


def check(db,who,ticket):
    row=get(db,who,ticket["id"])
    if (row["status"],row["revision"])!=("running",ticket["revision"]):
        raise ToolDenied("本次工具授权已撤回")


def complete(db,who,ticket):
    schema(db)
    check(db,who,ticket)
    db.execute("UPDATE tool_requests SET status='done' WHERE id=?",(ticket["id"],))
    record_host_db_patch(db, "tool_requests", ticket["id"], {7: "done"})


def reset_copy(db):
    """Keep conversation restrictions and closed history when the project identity changes (patch-only, zero full-row readback)."""
    schema(db)
    if exists(db, POLICY):
        pol_targets = [
            (json.dumps(list(tuple(r)[:4]), ensure_ascii=False, separators=(",", ":")), int(r[4]))
            for r in db.execute("SELECT chat, actor, generation, tool, revision FROM tool_policies WHERE mode='allow'").fetchall()
        ]
        db.execute("UPDATE tool_policies SET mode='ask',revision=revision+1 WHERE mode='allow'")
        for pk, old_rev in pol_targets:
            record_host_db_patch(db, "tool_policies", pk, {4: "ask", 5: old_rev + 1})
    if exists(db, REQUEST):
        req_targets = [
            (str(r[0]), int(r[1]))
            for r in db.execute("SELECT id, revision FROM tool_requests WHERE status IN ('pending','allowed','running')").fetchall()
        ]
        db.execute("UPDATE tool_requests SET status='revoked',revision=revision+1"
                   " WHERE status IN ('pending','allowed','running')")
        for req_id, old_rev in req_targets:
            record_host_db_patch(db, "tool_requests", req_id, {7: "revoked", 8: old_rev + 1})


def listing(db,who):
    prefs={}
    if exists(db,POLICY):
        prefs={r["tool"]:{"mode":r["mode"],"revision":r["revision"]} for r in db.execute(
            "SELECT tool,mode,revision FROM tool_policies WHERE "+SCOPE,who)}
    rows=[]
    if exists(db,REQUEST):
        rows=[effective(r) for r in db.execute("SELECT * FROM tool_requests WHERE "+SCOPE+
              " ORDER BY rowid DESC LIMIT 64",who)]
    return {"tools":TOOLS,"policies":prefs,"calls":[{k:r[k] for k in ("id","tool","input","status","revision","expires","job")} for r in rows]}


UNTRUSTED_CONSENT_SOURCES = frozenset({"teammate_message", "subagent", "agent_mail", "web", "literature", "untrusted_data"})
READ_ONLY_SAFE_TOOLS = frozenset({
    "sciauto_list_files", "sciauto_read_file", "sciauto_literature_search", "sciauto_literature_read",
    "sciauto_inspect_table_precision", "sciauto_project_info", "sciauto_csv_summary", "inspect", "verify",
}) | _tool_capabilities.READ_ONLY_ANALYSIS
FILE_SCOPED_CONSENT_TOOLS = frozenset({"sciauto_write_file", "sciauto_edit_file", "sciauto_compile_manuscript"})
CONTAINER_ONLY_SUBPROCESS_TOOLS = frozenset({"sciauto_column_notebook", "sciauto_compile_manuscript"})
SAFE_PROJECT_DEFAULT_TOOLS = CONTAINER_ONLY_SUBPROCESS_TOOLS | frozenset({
    "sciauto_write_file", "sciauto_edit_file", "sciauto_delegate_subagent", "sciauto_delegate_parallel",
    "sciauto_harness_manage", "sciauto_send_artifact", "sciauto_open_artifact", "sciauto_artifact_feedback",
    "sciauto_read_attachment", "sciauto_mcp_summary", "literature", "table", "chart", "report",
})

_REDIR_OP_RE = re.compile(r"(?:<<-|<<<|<<|<>|<&|>&|>>|>\|?|<)")
_REDIR_PREFIX_RE = re.compile(r"^\d*(?:&>>|&>|<<-|<<<|<<|<>|<&|>&|>>|>\|?|<)")
_SCANCEL_JOBID_RE = re.compile(r"^\d+(?:_\d+)?$")
_POSIX_SHELL_STEMS = frozenset({"sh", "bash"})
_CMD_STEMS = frozenset({"cmd"})
_PS_STEMS = frozenset({"powershell", "pwsh"})
_PYTHON_STEMS = frozenset({"python", "python3"})
_BENIGN_LITERAL_STEMS = frozenset({
    "echo", "cat", "head", "tail", "wc", "ls", "pwd", "true", "false", "mkdir", "touch", "stat",
    "uname", "whoami", "date", "grep", "diff", "rm", "scancel", "squeue", "sinfo", "sacct", "nvidia-smi", "sciauto-csv",
})
_ALLOWED_GIT_GLOBAL_FLAGS = frozenset({"--no-pager", "-p", "--paginate", "--no-optional-locks"})
_ALLOWED_GIT_READONLY_SUBCMDS = frozenset({"status", "log", "diff", "show", "branch", "rev-parse", "ls-files", "describe"})
_ALLOWED_PS_ZERO_ARG_SWITCHES = frozenset({"-nop", "-noprofile", "-nol", "-nologo", "-noni", "-noninteractive"})
_SHELL_OR_INTERP_STEMS = _POSIX_SHELL_STEMS | _PS_STEMS | _CMD_STEMS | _PYTHON_STEMS
_SHELL_SCRIPT_SUFFIXES = frozenset({".sh", ".bash", ".zsh", ".dash", ".ksh", ".ash", ".csh", ".tcsh", ".fish", ".ps1", ".cmd", ".bat"})
_MAX_INSPECTED_SCRIPTS = 32
MAX_INSPECTED_SCRIPT_BYTES = 4 * 1024 * 1024
_FAIL_CLOSED_SENTINEL = "__SCIAUTO_INVALID_PS_ENC__ .sciauto_blind_vault .sciauto scancel"


def _has_forbidden_control_char(s: str) -> bool:
    """Reject ALL C0 control bytes except `\\t` and `\\n` (after normalizing `\\r\\n -> \\n`), plus DEL/C1 (`0x7F..0x9F`) and Unicode LS/PS."""
    norm_s = s.replace("\r\n", "\n")
    for ch in norm_s:
        code = ord(ch)
        if (code < 32 and ch not in ("\t", "\n")) or (0x7F <= code <= 0x9F) or ch in ("\u2028", "\u2029"):
            return True
    return False




# --- Cohesive permission submodules bound into `workbench.tool_permissions` ---
from ._facade import bind_modules as _bind_modules  # noqa: E402
from .permissions_pkg import (  # noqa: E402
    shell_lexer as _shell_lexer,
    command_unwrapper as _command_unwrapper,
    python_ast_mutators as _python_ast_mutators,
    r_mutators as _r_mutators,
    protected_mutation_guard as _protected_mutation_guard,
    cascade_evaluator as _cascade_evaluator,
)

_bind_modules(
    globals(),
    _shell_lexer,
    _command_unwrapper,
    _python_ast_mutators,
    _r_mutators,
    _protected_mutation_guard,
    _cascade_evaluator,
)
del _bind_modules
