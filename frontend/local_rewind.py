"""Project-owned component snapshots used by the desktop time-travel controls."""
import json
import hashlib
import hmac
from contextlib import closing
from contextlib import nullcontext
from uuid import uuid4

from workbench import turns, interactive_book, rewind_journal, member_io
from workbench.event_log import is_reparse_or_link
from workbench.checkpoints import CheckpointManager, NestedProject, check_project_path
from workbench.event_log import get_workspace_guard_lock
from workbench.provenance import ProvenanceLedger
from workbench.project import Busy
import local_data_figures
import local_figure_archive
import local_turns

def transcript(db, chat):
    return [r[0] for r in db.execute(f"""SELECT s.id FROM {turns.history_jobs(db)} s
            JOIN messages m ON m.job=s.id WHERE s.chat=? AND m.role='assistant'
            ORDER BY m.n""",(chat,))]

def harness_refs(root, chat):
    folder = root / "harness"
    if not folder.is_dir() or is_reparse_or_link(folder):
        return {}
    try:
        check_project_path(root, "harness")
    except NestedProject:
        return {}
    refs = {}
    for package in folder.iterdir():
        try:
            check_project_path(root, package.relative_to(root).as_posix())
        except NestedProject:
            continue
        statefile = package / "state.json"
        if is_reparse_or_link(package) or not statefile.is_file() or is_reparse_or_link(statefile):
            continue
        with member_io.open_file(root, statefile.relative_to(root).as_posix()) as source:
            raw = json.loads(source.read().decode("utf-8-sig"))
        if raw.get("chatId") != chat:
            continue
        if raw.get("format") != "sciautoharness" or raw.get("schemaVersion") != 1:
            raise ValueError("无法核验该会话的契约状态版本")
        refs[package.name] = project_harness_projection(raw)
    return refs


def state(db, project, chat):
    book = {}
    if turns.exists(db,"notebook_book"):
        revision,cells = interactive_book.contents(db)
        book = {"revision":revision,"cells":cells}
    figs = {f["id"]:f["version"] for f in local_data_figures.chat_figures(db,chat)}
    return dict(turns=transcript(db,chat), notebook=book, figures=figs, harness=harness_refs(project.path,chat))

def checked(db, project, lease, jobs, chat):
    project.authorize(db,lease,"write")
    jobs._chat(db,lease,chat)
    if db.execute("SELECT 1 FROM jobs WHERE chat=? AND status IN ('queued','armed','sent','unknown') LIMIT 1",(chat,)).fetchone():
        raise Busy("请等待当前轮次结束后再创建或恢复检查点")
    if ProvenanceLedger(project.path).list_blind_locks():
        raise PermissionError("活动盲锁期间，组件快照不可访问")

def create(project,lease,jobs,chat,label):
    with get_workspace_guard_lock(project.path), project.transaction(write=True) as db:
        checked(db,project,lease,jobs,chat)
        snap=state(db,project,chat)
        cp=CheckpointManager(project.path).create_checkpoint(chat_id=chat,turn_id=(snap["turns"] or ["empty-chat"])[-1],
            label=label,notebooks={"bookRevision":snap["notebook"].get("revision",0)},
            figures=snap["figures"],harness_state=snap["harness"])
        db.execute("""CREATE TABLE IF NOT EXISTS desktop_checkpoints(id TEXT PRIMARY KEY,
            chat TEXT,actor TEXT,generation INTEGER,state TEXT)""")
        db.execute("INSERT INTO desktop_checkpoints VALUES(?,?,?,?,?)",
            (cp["id"],chat,lease.sid,lease.generation,json.dumps(snap,ensure_ascii=False)))
        return {"checkpoint":cp}

def visible_figures(db,chat,figures):
    db.execute("CREATE TABLE IF NOT EXISTS rewound_figures(chat TEXT,image TEXT,PRIMARY KEY(chat,image))")
    current={r["id"]:r for r in db.execute("""SELECT f.*,v.version AS head FROM data_figures f
               JOIN vector_images v ON v.id=f.id WHERE f.chat=?""",(chat,))} if turns.exists(db,"data_figures") else {}
    db.execute("DELETE FROM rewound_figures WHERE chat=?",(chat,))
    db.executemany("INSERT INTO rewound_figures VALUES(?,?)",[(chat,k) for k in current.keys()-figures.keys()])
    for image,version in figures.items():
        row=current[image]
        if row["head"]==version:continue
        revision=uuid4().hex
        panel=(db.execute("SELECT * FROM panel_versions WHERE image=? AND version=?",(image,version)).fetchone()
               if turns.exists(db,"panel_versions") else None)
        if panel:
            import local_panel_figures
            program=db.execute("SELECT driver,environment FROM panel_programs WHERE image=?",(image,)).fetchone()
            runtime=local_panel_figures.version_runtime(db,image,version,program)
            svg=panel["svg"]
            local_panel_figures.save_runtime(db,image,revision,runtime["driver"],json.loads(runtime["environment"]))
            local_panel_figures.save_version(db,image,revision,row["head"],panel["source"],svg,
                                           {"restoredVersion":version},{"origin":"host"})
        else:
            old,_=local_figure_archive.stored_science(db,row,row["head"],version)
            svg=old["svg"]
            local_data_figures.remember_edit(db,image,revision,svg)
        db.execute("UPDATE vector_images SET svg=?,version=? WHERE id=?",(svg,revision,image))


def bind_transcript(db,lease,jobs,chat,turns_to_restore):
    parent=jobs._chat(db,lease,chat)
    branch=uuid4().hex
    db.execute("CREATE TABLE IF NOT EXISTS chat_forks(branch TEXT PRIMARY KEY REFERENCES chats(id),parent TEXT NOT NULL REFERENCES chats(id),generation INTEGER NOT NULL)")
    local_turns.snapshot_branch(db,lease,parent,branch,None)
    db.execute("CREATE TABLE IF NOT EXISTS rewound_jobs(chat TEXT, job TEXT, PRIMARY KEY(chat,job))")
    db.execute("DELETE FROM rewound_jobs WHERE chat=?",(chat,))
    visible=set(transcript(db,chat))
    if not set(turns_to_restore)<=visible:
        raise ValueError("检查点引用的轮次已不可用")
    db.executemany("INSERT INTO rewound_jobs VALUES(?,?)",[(chat,j) for j in visible-set(turns_to_restore)])
    if turns.exists(db,"chat_compaction"):
        db.execute("DELETE FROM chat_compaction WHERE chat=? AND actor=? AND generation=?",(chat,lease.sid,lease.generation))
    return branch

def authorize_impact(db, project, lease, chat, mode, checkpoint, secret, supplied, impact, live, apply, ledger):
    with closing(ledger._connect()) as auth:
        locks = [tuple(r) for r in auth.execute("SELECT path,locked,updated_ms FROM blind_locks ORDER BY path")]
        unlock = auth.execute("SELECT MAX(audit_id) FROM unblind_audit").fetchone()[0]
    bound = [project.id, lease.sid, lease.generation, chat, mode, checkpoint, impact, locks, unlock]
    if mode != "chat_only":
        bound.extend([live.get("notebook"), live.get("figures")])
    if mode != "artifacts_only":
        messages = db.execute(f"""SELECT m.n,m.job,m.role,m.text FROM {turns.history_jobs(db)} s
            JOIN messages m ON m.job=s.id WHERE s.chat=? ORDER BY m.n""", (chat,))
        bound.extend([live.get("turns"), [tuple(r) for r in messages]])
    if mode == "full_atomic":
        bound.append(live.get("harness"))
    nonce = supplied.partition(".")[0] if apply and isinstance(supplied, str) else uuid4().hex
    mac = hmac.new(secret, json.dumps([nonce, bound], sort_keys=True).encode(), hashlib.sha256).hexdigest()
    token = nonce + "." + mac
    if apply:
        if not isinstance(supplied, str) or not supplied.isascii() or len(nonce) != 32 or not hmac.compare_digest(token,supplied):
            raise Busy("回退影响已经改变，请重新预演后确认")
        db.execute("CREATE TABLE IF NOT EXISTS used_rewind_confirmations(nonce TEXT PRIMARY KEY)")
        if not db.execute("INSERT OR IGNORE INTO used_rewind_confirmations VALUES(?)", (nonce,)).rowcount:
            raise Busy("此次回退确认已使用，请重新预演")
    return token


def record_fork(db, lease, chat, result, now):
    db.execute("""CREATE TABLE IF NOT EXISTS rewind_fork_components(
        fork TEXT PRIMARY KEY,chat TEXT,actor TEXT,generation INTEGER,state TEXT)""")
    db.execute("INSERT INTO rewind_fork_components VALUES(?,?,?,?,?)",
               (result["forkId"],chat,lease.sid,lease.generation,json.dumps(now,ensure_ascii=False)))


def rewind(project,lease,jobs,chat,checkpoint,mode,*,secret,confirmation=None,apply=False,reason="",slot=None):
    manager=CheckpointManager(project.path)
    guard = rewind_journal.desktop_guard(project,manager) if apply else get_workspace_guard_lock(project.path)
    with guard as cleanup, (slot.lock if slot and apply else nullcontext()), project.transaction(write=apply) as db:
        project.authorize(db,lease,"write" if apply else "read")
        jobs._chat(db,lease,chat)
        ledger = ProvenanceLedger(project.path)
        if ledger.list_blind_locks():
            raise PermissionError("活动盲锁期间，组件快照不可访问")
        preview=manager.preview_rewind(checkpoint,mode=mode,expected_chat_id=chat)
        row=db.execute("SELECT * FROM desktop_checkpoints WHERE id=?",(checkpoint,)).fetchone() if turns.exists(db,"desktop_checkpoints") else None
        if row and (row["chat"],row["actor"],row["generation"])!=(chat,lease.sid,lease.generation):
            raise PermissionError("检查点不属于当前工程授权或会话")
        if row is None:
            legacy = dict(filesOnly=True, notebooksAffected=0, figuresAffected=0, harnessStateAffected=False,
                          turnsToHide=[], harnessPackages=[], componentStatus="旧检查点仅支持恢复文件，对话、笔记本、图件和契约保持不变")
            if mode != "artifacts_only":
                if apply:
                    raise ValueError(legacy["componentStatus"])
                return dict(preview, **legacy, applicable=False)
        if apply:
            checked(db,project,lease,jobs,chat)
            if mode in ("full_atomic","artifacts_only"):
                if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','armed','sent','unknown') LIMIT 1").fetchone():
                    raise Busy("本工程还有活动作业，无法恢复共享资产")
                if slot and turns.exists(db,"notebook_owner"):
                    other=db.execute("SELECT * FROM notebook_owner WHERE id=1").fetchone()
                    if other and other["token"]!=slot.owner and not interactive_book.definitely_exited(other["pid"],other["birth"]):
                        raise Busy("请先关闭另一窗口所属的 Notebook 内核")
        live = state(db, project, chat) if row else {}
        impact = manager.impact_digest(preview)
        token = authorize_impact(db, project, lease, chat, mode, checkpoint, secret, confirmation, impact, live, apply, ledger)
        if row is None:
            if not apply:
                return dict(preview, **legacy, applicable=True, confirmation=token)
            project.authorize(db,lease,"write")
            result=manager.apply_rewind(checkpoint,mode=mode,expected_chat_id=chat,reason=reason,
                                        desktop_db=db,expected_impact=impact,approved_preview=preview)
            record_fork(db, lease, chat, result, dict(filesOnly=True, turns=[], figures={}, notebook={}, harness={}))
            return dict(result, filesOnly=True, notebooks=None, figures=None, activeChat=chat,
                        abandonedChat=None, cleanupPending=cleanup)
        snap=json.loads(row["state"])
        if not apply:
            try:
                updates=harness_restore_plan(snap["harness"],harness_refs(project.path,chat)) if mode=="full_atomic" else {}
            except Busy as exc:
                return dict(preview,componentStatus=str(exc),applicable=False)
            artifacts=mode in ("full_atomic","artifacts_only")
            return dict(preview,confirmation=token,componentStatus="available",applicable=True,harnessPackages=list(updates),
                        notebooksAffected=int(artifacts and snap["notebook"].get("cells",[])!=live["notebook"].get("cells",[])),
                        figuresAffected=sum(snap["figures"].get(k)!=live["figures"].get(k) for k in snap["figures"].keys()|live["figures"].keys()) if artifacts else 0,
                        turnsToHide=sorted(set(live["turns"])-set(snap["turns"])) if preview["chatAffected"] else [])
        now=live
        updates=harness_restore_plan(snap["harness"],now["harness"]) if mode=="full_atomic" else {}
        if mode in ("full_atomic","artifacts_only"):
            if slot:slot.idle()
            cells=snap["notebook"].get("cells",[])
            if cells!=now["notebook"].get("cells",[]):
                interactive_book.setup(db)
                interactive_book.checked(db,interactive_book.contents(db)[0])
                interactive_book.replace(db,cells)
            visible_figures(db,chat,snap["figures"])
        branch=bind_transcript(db,lease,jobs,chat,snap["turns"]) if mode in ("chat_only","full_atomic") else None
        result=manager.apply_rewind(checkpoint,mode=mode,expected_chat_id=chat,
                             current_turn_id=(now["turns"] or ["empty-chat"])[-1],reason=reason,desktop_db=db,expected_impact=impact,approved_preview=preview)
        restore_harness(manager,chat,updates,now["harness"],result["forkId"])
        record_fork(db, lease, chat, result, now)
        db.execute("CREATE TABLE IF NOT EXISTS rewind_fork_chats(fork TEXT PRIMARY KEY,branch TEXT)")
        if branch:db.execute("INSERT INTO rewind_fork_chats VALUES(?,?)",(result["forkId"],branch))
        if slot and mode in ("full_atomic","artifacts_only"):
            slot.reset()
            interactive_book.setup(db)
            interactive_book.restarted(db,slot.kernel.epoch)
        return dict(result,activeChat=chat,abandonedChat=branch,cleanupPending=cleanup)

def harness_restore_plan(previous,current):
    if previous==current:
        return {}
    if set(previous)!=set(current):
        raise Busy("检查点后的契约清单已改变，请先处理新增或删除的契约")
    changes={}
    for name,target in previous.items():
        live=current[name]
        if target==live:continue
        if not isinstance(target,dict) or not isinstance(live,dict):
            raise Busy("旧检查点只有契约摘要，无法恢复阶段")
        if any(target[k]!=live[k] for k in ("revision","reviewDigest","approval","approved","replanRequired")):
            raise Busy("契约修订或人审决定已经改变")
        if not live.get("approved") or live.get("replanRequired") or target["kind"]!="project-harness-state" or live["kind"]!=target["kind"]:
            raise Busy("外部契约仅支持状态核对")
        if any(t.get("writer") or t.get("status")=="executing" for obj in (target,live) for t in obj["tasks"].values()):
            raise Busy("检查点涉及活动执行身份，请先完成该次执行")
        changes[name]=target
    return changes


def restore_harness(manager,chat,changes,current,fork):
    if not changes:return
    from workbench import builtin_harness
    rewind_journal.backup_controls(manager,fork,list(changes))
    for name,target in changes.items():
        path=rewind_journal.control_path(manager,name)
        live=json.loads(path.read_bytes().decode("utf-8-sig"))
        if project_harness_projection(live)!=current[name]:
            raise Busy("恢复期间契约已发生变化")
        live["tasks"]=target["tasks"]
        live["phase"]=target["phase"]
        live.setdefault("events",[]).append(dict(type="CheckpointPhasesRestored",fork=fork,chat=chat,
            previousTasks=current[name]["tasks"],at=builtin_harness._utc_now()))
        builtin_harness.evidence.refresh(manager.workspace_path,live,builtin_harness._utc_now(),builtin_harness._downstream_dependents)
        builtin_harness._save_state(manager.workspace_path,name,live)


def project_harness_projection(raw):
    keys=("kind","revision","reviewDigest","phase","approved","approval","tasks","replanRequired")
    return {k:raw.get(k) for k in keys}

def _fork_details(db, lease, chat, summary_only):
    if not turns.exists(db, "rewind_fork_components"):
        return {}
    branches = turns.exists(db, "rewind_fork_chats")
    branch = "b.branch" if branches else "NULL"
    join = "LEFT JOIN rewind_fork_chats b ON b.fork=c.fork" if branches else ""
    fields = ("json_array_length(c.state, '$.turns'), json_extract(c.state, '$.filesOnly')"
              if summary_only else "c.state")
    rows = db.execute(f"""SELECT c.fork, {branch}, {fields} FROM rewind_fork_components c {join}
                          WHERE c.chat=? AND c.actor=? AND c.generation=?""", (chat, lease.sid, lease.generation))
    details = {}
    for row in rows:
        if summary_only:
            values = dict(turnCount=row[2], filesOnly=bool(row[3]))
        else:
            snap = json.loads(row[2])
            values = dict(filesOnly=snap.get("filesOnly", False), turns=snap["turns"], figures=snap["figures"],
                          notebookRevision=snap["notebook"].get("revision"), contracts=list(snap["harness"]))
        details[row[0]] = dict(values, abandonedChat=row[1])
    return details


def listing(project, lease, jobs, chat, *, summary_only=False):
    if ProvenanceLedger(project.path).list_blind_locks():
        raise PermissionError("活动盲锁期间，组件快照不可访问")
    manager = CheckpointManager(project.path)
    with project.transaction() as db:
        jobs._chat(db, lease, chat)
        if summary_only:
            checkpoints, forks = manager.history_summary(chat)
        else:
            checkpoints = manager.list_checkpoints(chat)
            forks = [dict(id=f["id"], reason=f["reason"], createdAt=f["createdAt"], mode=f["mode"],
                          targetCheckpointId=f["targetCheckpointId"], fileCount=len(f["abandonedManifest"]))
                     for f in manager.list_forks(chat)]
        details = _fork_details(db, lease, chat, summary_only) if forks else {}
        return dict(checkpoints=checkpoints, forks=[dict(f, **details[f["id"]]) for f in forks if f["id"] in details])
