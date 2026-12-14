"""Selected-project notebook operations with an independently interruptible kernel."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from workbench.event_log import is_reparse_or_link
from workbench.identity import current_process
from workbench import interactive_book as book, manuscript_io, notebook_widgets
from workbench.interactive_kernel import Kernel, security_epoch
from workbench.notebook_png import PNG_MIME, decode_png
from workbench.plot_data import ContainerUnavailable, DataError
from workbench.project import Busy
import local_goal_files

_AUTO_SNAPSHOT_RE = re.compile(r"^Notebook-[0-9a-f]{64}\.ipynb$", re.IGNORECASE)
_SKIP_NOTEBOOK_DIRS = frozenset({".git", ".sciauto", ".sciauto-control", "__pycache__", "node_modules", ".venv", "venv"})


def _discover_workspace_ipynb(root: Path) -> list[str]:
    base = Path(root)
    if not base.is_dir() or base.is_symlink() or is_reparse_or_link(base):
        return []
    found: list[str] = []
    stack = [base]
    while stack and len(found) < 128:
        cur = stack.pop()
        try:
            entries = sorted(os.scandir(cur), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if not name or name.startswith(".") or name.casefold() in _SKIP_NOTEBOOK_DIRS:
                continue
            p = cur / name
            try:
                if entry.is_symlink() or is_reparse_or_link(p):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if (p / ".sciauto").exists():
                        continue
                    stack.append(p)
                elif entry.is_file(follow_symlinks=False) and name.lower().endswith(".ipynb"):
                    st = entry.stat(follow_symlinks=False)
                    if st.st_size <= 8 * 1024 * 1024 and getattr(st, "st_nlink", 1) in (0, 1):
                        found.append(p.relative_to(base).as_posix())
            except OSError:
                continue
    found.sort(key=lambda rel: (bool(_AUTO_SNAPSHOT_RE.match(Path(rel).name)), rel.count("/"), rel.casefold()))
    return found[:64]


def _parse_ipynb_cells(raw_text: str) -> list[dict]:
    try:
        doc = json.loads(raw_text)
    except (ValueError, TypeError) as exc:
        raise DataError("工程 .ipynb 文件不是合法的 JSON 格式") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("cells"), list):
        raise DataError("工程 .ipynb 文件缺少标准 cells 列表")
    parsed: list[dict] = []
    seen_ids: set[str] = set()
    for raw_cell in doc["cells"]:
        if not isinstance(raw_cell, dict):
            continue
        raw_meta = raw_cell.get("metadata")
        if isinstance(raw_meta, dict) and isinstance(raw_meta.get("sciauto"), dict) and raw_meta["sciauto"].get("widgetParametersFor"):
            continue
        raw_src = raw_cell.get("source", "")
        src = "".join(str(x) for x in raw_src) if isinstance(raw_src, list) else str(raw_src or "")
        if len(src.encode("utf-8")) > 524288:
            raise DataError("笔记本单个代码单元上限为 512 KiB")
        ctype = str(raw_cell.get("cell_type") or "code").strip().lower()
        if ctype != "code":
            if not src.strip():
                continue
            src = "\n".join(("# " + ln if ln else "#") for ln in src.splitlines())
            outputs: list[dict] = []
            exec_count = None
            meta = {"ipynbOriginalType": ctype}
        else:
            raw_outs = raw_cell.get("outputs")
            outputs = [o for o in raw_outs if isinstance(o, dict)] if isinstance(raw_outs, list) else []
            ec = raw_cell.get("execution_count")
            exec_count = ec if type(ec) is int else None
            meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
            meta.pop("sciauto", None)
        if len(parsed) >= book.MAX_CELLS:
            raise DataError(f"每份工程 Notebook 最多 {book.MAX_CELLS} 个单元")
        cand_id = str(raw_cell.get("id") or "").strip()
        if not cand_id or len(cand_id) > 64 or cand_id in seen_ids or not all(ch.isalnum() or ch in "-_" for ch in cand_id):
            cand_id = uuid4().hex
        seen_ids.add(cand_id)
        parsed.append(
            {
                "id": cand_id,
                "cell_type": "code",
                "source": src,
                "outputs": outputs,
                "execution_count": exec_count,
                "metadata": meta,
            }
        )
    return parsed


def _ensure_meta(db) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS notebook_meta (id INTEGER PRIMARY KEY, active_file TEXT NOT NULL DEFAULT '', hydrated INTEGER NOT NULL DEFAULT 0)"
    )
    db.execute("INSERT OR IGNORE INTO notebook_meta VALUES(1, '', 0)")


def _get_meta(db) -> tuple[str, int]:
    _ensure_meta(db)
    row = db.execute("SELECT active_file, hydrated FROM notebook_meta WHERE id=1").fetchone()
    if row is None:
        return "", 0
    return str(row["active_file"] or ""), int(row["hydrated"] or 0)


def _set_meta(db, active_file: str, hydrated: int = 1) -> None:
    _ensure_meta(db)
    db.execute("UPDATE notebook_meta SET active_file=?, hydrated=? WHERE id=1", (str(active_file or ""), int(hydrated)))


class Registry:
    def __init__(self):
        self.live = set()
        self.lock = threading.Lock()

    def mark(self, key, active):
        with self.lock:
            if active:
                self.live.add(key)
            else:
                self.live.discard(key)

    def recover(self, db, project):
        pid, birth = current_process()
        query = "SELECT id FROM notebook_events WHERE ended IS NULL AND pid=? AND birth=?"
        with self.lock:
            for row in db.execute(query, (pid,birth)).fetchall():
                if (project,row["id"]) not in self.live:
                    book.complete(db,row["id"],{"status":"unconfirmed","message":"此前请求已结束，结果未确认"})


REGISTRY = Registry()


class Slot:
    def __init__(self, closing):
        self.owner = uuid4().hex
        self.closing = closing
        self.lock = threading.RLock()
        self.kernel = Kernel()
        self.intent = None

    def idle(self):
        if self.intent:
            raise Busy("请先停止正在运行的单元")

    def synchronize(self, root, *, restart=False):
        epoch = security_epoch(root)
        kernel = self.kernel
        if restart or kernel.security_epoch != epoch or (kernel.process and kernel.process.poll() is not None):
            self.idle()
            self.reset()
            self.kernel.bind(root, epoch)

    def reset(self):
        self.kernel.close()
        self.kernel = Kernel()


class Pool:
    def __init__(self):
        self.lock = threading.Lock()
        self.slots = {}
        self.closing = threading.Event()

    def slot(self,key):
        with self.lock:
            if self.closing.is_set():
                raise Busy("Notebook 服务正在关闭")
            if key not in self.slots:
                self.slots[key] = Slot(self.closing)
            return self.slots[key]

    def close_all(self):
        self.closing.set()
        errors = []
        with self.lock:
            for slot in self.slots.values():
                try:
                    slot.kernel.close()
                except (OSError, ValueError, RuntimeError) as error:
                    errors.append(str(error))
        if errors:
            raise DataError("未确认所有工程内核已退出 · "+" / ".join(errors))


class Notebook:
    def __init__(self, project, lease, slot):
        self.project,self.lease,self.slot = project,lease,slot

    @contextmanager
    def transaction(self):
        with self.project.transaction(write=True) as db:
            self.project.authorize(db,self.lease,"write")
            book.setup(db)
            REGISTRY.recover(db,self.project.key)
            yield db

    def view(self,db):
        rev,cells = book.contents(db)
        has_queue=db.execute("SELECT 1 FROM sqlite_master WHERE name='notebook_agent_runs'").fetchone()
        pending=db.execute("SELECT count(*) FROM notebook_agent_runs WHERE actor=? AND generation=? AND synced=0 AND result IS NOT NULL",
                           (self.lease.sid,self.lease.generation)).fetchone()[0] if has_queue else 0
        has_meta = db.execute("SELECT 1 FROM sqlite_master WHERE name='notebook_meta'").fetchone()
        active_file = ""
        if has_meta:
            row = db.execute("SELECT active_file FROM notebook_meta WHERE id=1").fetchone()
            active_file = str(row["active_file"] or "") if row is not None else ""
        ipynb_files = _discover_workspace_ipynb(self.project.path)
        return dict(revision=rev,cells=cells,pendingCount=pending,events=book.rows(db),active=self.slot.intent,
                    executing=self.slot.kernel.executing.is_set(),epoch=self.slot.kernel.epoch,
                    ipynbFiles=ipynb_files,activeFile=active_file)

    def _load_ipynb_into_db(self, db, rel_path: str) -> str:
        clean_input = str(rel_path or "").strip().replace("\\", "/").lstrip("/")
        if not clean_input or not clean_input.lower().endswith(".ipynb"):
            raise DataError("请选择工程内的 .ipynb 笔记本文件")
        try:
            _, clean_rel, raw_bytes, _ = manuscript_io.preview(self.project.path, clean_input, "notebook-load")
        except FileNotFoundError as exc:
            raise DataError(f"未找到工程笔记本文件: {clean_input}") from exc
        except (ValueError, OSError) as exc:
            raise DataError(str(exc)) from exc
        cells = _parse_ipynb_cells(raw_bytes.decode("utf-8-sig"))
        book.replace(db, cells)
        _set_meta(db, clean_rel, 1)
        return clean_rel

    def _auto_hydrate_if_empty(self, db) -> None:
        _active_file, hydrated = _get_meta(db)
        rev, cells = book.contents(db)
        if rev != 0 or cells or hydrated:
            return
        candidates = [f for f in _discover_workspace_ipynb(self.project.path) if not _AUTO_SNAPSHOT_RE.match(Path(f).name)]
        if not candidates:
            return
        try:
            self._load_ipynb_into_db(db, candidates[0])
        except (DataError, PermissionError):
            _set_meta(db, "", 1)

    def command(self,op,args):
        from workbench.event_log import get_workspace_guard_lock
        if op in ("run","widget"):
            with get_workspace_guard_lock(self.project.path):
                with self.slot.lock:
                    self.slot.synchronize(self.project.path)
                return self.run(args,op)
        # A running cell owns the workspace write lock. Status and interrupt
        # need only the authorized read view and must reach the live kernel.
        with self.slot.lock:
            if self.slot.intent:
                with self.project.transaction() as db:
                    self.project.authorize(db,self.lease,"write")
                    if op == "stop":
                        self.stop(args)
                    elif op != "open":
                        self.slot.idle()
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='notebook_book'").fetchone():
                        return self.view(db)
                    return dict(revision=0,cells=[],events=[],active=self.slot.intent,
                                executing=self.slot.kernel.executing.is_set(),epoch=self.slot.kernel.epoch)
        with get_workspace_guard_lock(self.project.path), self.slot.lock:
            if op == "open" and self.slot.kernel.security_epoch is not None:
                self.project.check(self.lease,"write")
                self.slot.synchronize(self.project.path)
            with self.transaction() as db:
                if op == "stop":
                    self.stop(args)
                elif op == "open":
                    self.recover(db)
                    self._flush_pending_agent_cells(db)
                    self._auto_hydrate_if_empty(db)
                else:
                    self.slot.idle()
                    return self.change(db,op,args)
                return self.view(db)

    def _flush_pending_agent_cells(self, db):
        _,cells=book.contents(db)
        queued=db.execute("SELECT intent,code,result,epoch FROM notebook_agent_runs WHERE actor=? AND generation=? AND synced=0 AND result IS NOT NULL ORDER BY rowid LIMIT ?",
                          (self.lease.sid,self.lease.generation,book.MAX_CELLS-len(cells))).fetchall()
        changed=False
        for run_intent,code_txt,raw,epoch_val in queued:
            result=json.loads(raw)
            cell_id = uuid4().hex
            cells.append(
                {
                    "id": cell_id,
                    "cell_type": "code",
                    "source": code_txt,
                    "outputs": list(result.get("outputs") or []),
                    "execution_count": result.get("count"),
                    "metadata": {
                        "sciauto": {
                            "intent": run_intent,
                            "epoch": epoch_val,
                            "truncated": bool(result.get("truncated", False)),
                            "origin": "agent_tool",
                        }
                    },
                }
            )
            db.execute(
                f"INSERT OR IGNORE INTO notebook_events VALUES(?,?,?,?,{book.NOW},{book.NOW},?,?,?)",
                (run_intent, cell_id, epoch_val, code_txt, book.encode(result), *current_process()),
            )
            db.execute("UPDATE notebook_agent_runs SET synced=1 WHERE intent=?",(run_intent,))
            changed = True
        if changed:
            book.replace(db, cells)

    @staticmethod
    def recover(db):
        try:
            book.pending(db)
        except Busy:
            pass

    def stop(self,args):
        if not self.slot.intent or args["intent"] != self.slot.intent:
            raise Busy("单元运行已改变，请刷新")
        self.slot.kernel.interrupt()

    def change(self,db,op,args):
        if op in ("add","edit"):
            book.modify(db,op,args)
        elif op == "delete":
            cells=book.checked(db,args["revision"])
            del cells[book.cell_at(cells,args["cell"])]
            book.replace(db,cells)
            self._flush_pending_agent_cells(db)
        elif op == "restart":
            book.checked(db,args["revision"])
            book.claim(db,self.slot.owner)
            self.slot.reset()
            book.restarted(db,self.slot.kernel.epoch)
        elif op == "list-files":
            _ensure_meta(db)
            return self.view(db)
        elif op == "load-file":
            book.pending(db)
            self._load_ipynb_into_db(db, args.get("path", ""))
            return self.view(db)
        elif op == "save-png":
            return self.save_png(db,args)
        elif op == "save":
            return self.save(db,args)
        else:
            raise DataError("未知 Notebook 操作")
        return self.view(db)

    def save_png(self,db,args):
        cells=book.checked(db,args["revision"])
        cell=cells[book.cell_at(cells,args["cell"])]
        n=args["index"]
        if type(n) is not int or not 0<=n<len(cell["outputs"]):
            raise DataError("请选择有效的单元输出")
        raw=decode_png(cell["outputs"][n].get("data",{}).get(PNG_MIME))
        if raw is None:
            raise DataError("此输出没有可保存的 PNG")
        name="Notebook-"+hashlib.sha256(raw).hexdigest()+".png"
        local_goal_files.publish_bytes(self.project,name,raw)
        return dict(self.view(db),file=name)

    def save(self,db,args):
        cells = book.checked(db,args["revision"])
        content = book.encode(book.document(cells))
        bound_file, _ = _get_meta(db)
        explicit_path = str(args.get("path") or "").strip().replace("\\", "/").lstrip("/")
        target_rel = explicit_path or bound_file
        if target_rel:
            if not target_rel.lower().endswith(".ipynb"):
                raise DataError("保存目标路径须以 .ipynb 结尾")
            try:
                target_path, clean_rel = manuscript_io.check_path(self.project.path, target_rel, write=True)
                if target_path.exists():
                    _, _, before_bytes, expected_ver = manuscript_io.preview(self.project.path, clean_rel, "notebook-save")
                    manuscript_io.apply(self.project.path, clean_rel, "notebook-save", expected_ver, before_bytes, content)
                else:
                    manuscript_io.write_new(self.project.path, clean_rel, content.encode("utf-8"))
            except (ValueError, OSError) as exc:
                raise DataError(str(exc)) from exc
            _set_meta(db, clean_rel, 1)
            return dict(self.view(db), file=clean_rel)
        name = "Notebook-"+book.hash_text(content)+".ipynb"
        local_goal_files.publish(self.project,name,content)
        return dict(self.view(db),file=name)

    def run(self,args,op):
        slot = self.slot
        key = (self.project.key,args["intent"])
        with slot.lock:
            slot.idle()
            code = self.begin(args,key,op)
            slot.intent = args["intent"]
        try:
            return self.process_result(args,code)
        finally:
            REGISTRY.mark(key,False)
            with slot.lock:
                if slot.intent == args["intent"]:
                    slot.intent = None
                    slot.kernel.executing.clear()

    def begin(self,args,key,op):
        slot = self.slot
        registered = False
        try:
            with self.transaction() as db:
                book.claim(db,slot.owner)
                code = book.reserve(db,args,slot.kernel.epoch)
                if op=="widget":
                    code=self.widget_command(db,args)
                REGISTRY.mark(key,True)
                registered = True
            return code
        except BaseException:
            if registered:
                REGISTRY.mark(key,False)
            raise

    def widget_command(self,db,args):
        if self.slot.kernel.process is None:
            raise Busy("请先在当前内核运行控件单元")
        _,cells=book.contents(db)
        cell=cells[book.cell_at(cells,args["cell"])]
        epoch=self.slot.kernel.epoch
        command=notebook_widgets.update(cell,args,epoch)
        command["ids"]=notebook_widgets.live_ids(cells,epoch)
        return command

    def process_result(self,args,code):
        result = self.calculate(code)
        if isinstance(code,dict) and code["op"]=="widget":
            result.setdefault("kind","widget")
        with self.slot.lock, self.transaction() as db:
            book.finish(db,args,result)
            self.slot.intent = None
            self.slot.kernel.executing.clear()
            return self.view(db)

    def calculate(self,code):
        def guard():
            if self.slot.closing.is_set():
                raise DataError("桌面已退出")
            self.project.check(self.lease,"write")
        try:
            return self.slot.kernel.execute(code,guard)
        except (RuntimeError,ValueError,OSError,TimeoutError) as error:
            with self.slot.lock:
                self.slot.reset()
            result = dict(status="unconfirmed",message="内核执行未确认 · "+str(error)[:240])
            if isinstance(error, ContainerUnavailable):
                result["dependency"] = "docker"
            return result


def agent_cell(library, project, lease, *, code, reset=False, job_guard=None, timeout=None, chat="", job="", call=""):
    from workbench.event_log import get_workspace_guard_lock

    def guard():
        if job_guard is not None:
            job_guard()
        project.check(lease, "write")
        if library.notebooks.closing.is_set():
            raise DataError("Notebook 服务正在关闭")

    key = (project.id, project.key, lease.sid, lease.generation)
    slot = library.notebooks.slot(key)
    with get_workspace_guard_lock(project.path):
        guard()
        with slot.lock:
            slot.idle()
            run_intent=hashlib.sha256(book.encode([lease.sid,lease.generation,chat,job,call]).encode()).hexdigest()[:32] if job and call else uuid4().hex
            with project.transaction(write=True) as db:
                project.authorize(db,lease,"write")
                book.setup(db)
                prior=db.execute("SELECT code,result,synced FROM notebook_agent_runs WHERE intent=?",(run_intent,)).fetchone()
                if prior:
                    if prior["code"]!=code or prior["result"] is None:
                        raise Busy("此单元已登记，结果尚待确认")
                    result=json.loads(prior["result"])
                    return {"outputs":result["outputs"],"execution_count":result["count"],"syncState":"synced" if prior["synced"] else "pending","intent":run_intent}
                slot.synchronize(project.path,restart=reset)
                db.execute("INSERT INTO notebook_agent_runs(intent,actor,generation,chat,job,code,epoch) VALUES(?,?,?,?,?,?,?)",
                           (run_intent,lease.sid,lease.generation,chat,job,code,slot.kernel.epoch))
            slot.intent=run_intent
        try:
            result=slot.kernel.execute(code,guard,timeout=timeout)
            guard()
            with project.transaction(write=True) as db:
                project.authorize(db,lease,"write")
                db.execute("UPDATE notebook_agent_runs SET result=?,epoch=? WHERE intent=?",(book.encode(result),slot.kernel.epoch,run_intent))
                _,cells=book.contents(db)
                full=len(cells)>=book.MAX_CELLS
            if getattr(library,"event_bus",None) is not None:
                library.event_bus.publish(topic="notebook",project=project.id,payload={"op":"agent_cell","executionCount":result.get("count")})
            return {"outputs":result["outputs"],"execution_count":result["count"],"syncState":"pending","capacityFull":full,"intent":run_intent}
        except BaseException:
            with slot.lock:
                slot.reset()
            raise
        finally:
            with slot.lock:
                slot.intent = None
                slot.kernel.executing.clear()


def operate(library, project, op, args):
    if not isinstance(args,dict):
        raise DataError("Notebook 请求格式无效")
    with library.open_selected_project(project) as target:
        lease = target.enter()
        key = (target.id,target.key,lease.sid,lease.generation)
        return Notebook(target,lease,library.notebooks.slot(key)).command(op,args)
