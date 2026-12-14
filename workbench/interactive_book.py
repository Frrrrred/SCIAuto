"""Persistent notebook cells and immutable execution receipts in the selected project."""
import hashlib
import json
import re
from uuid import uuid4

from .notebook_png import listed_result
from . import notebook_widgets
from .identity import current_process, definitely_exited
from .plot_data import DataError
from .project import Busy

NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",",":"))


def hash_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


MAX_CELLS = 512


def edited(cell, code, *, max_bytes=32768):
    if not isinstance(code,str) or len(code.encode()) > max_bytes:
        raise DataError(f"单元代码上限为 {max_bytes // 1024} KiB")
    metadata = dict(cell.get("metadata",{}))
    metadata.pop("sciauto",None)
    return dict(cell, source=code, outputs=[], execution_count=None, metadata=metadata)


def setup(db):
    db.execute('''CREATE TABLE IF NOT EXISTS notebook_agent_runs(
        intent TEXT PRIMARY KEY, actor TEXT, generation INTEGER, chat TEXT, job TEXT,
        code TEXT NOT NULL, epoch TEXT, result TEXT, synced INTEGER NOT NULL DEFAULT 0)''')
    db.execute("CREATE TABLE IF NOT EXISTS notebook_book (id INTEGER PRIMARY KEY, revision INTEGER, cells TEXT)")
    db.execute("CREATE TABLE IF NOT EXISTS notebook_owner (id INTEGER PRIMARY KEY, token TEXT, pid INTEGER, birth INTEGER)")
    db.execute("INSERT OR IGNORE INTO notebook_book VALUES(1,0,'[]')")
    db.execute("""CREATE TABLE IF NOT EXISTS notebook_events
               (id TEXT PRIMARY KEY, cell TEXT, epoch TEXT, source TEXT, started TEXT,
                ended TEXT, result TEXT, pid INTEGER, birth INTEGER)""")


def contents(db):
    row = db.execute("SELECT revision,cells FROM notebook_book WHERE id=1").fetchone()
    return row["revision"], json.loads(row["cells"])


def pending(db):
    for row in db.execute("SELECT * FROM notebook_events WHERE ended IS NULL").fetchall():
        if not definitely_exited(row["pid"], row["birth"]):
            raise Busy("工程 Notebook 有单元正在运行")
        complete(db, row["id"], {"status":"unconfirmed","message":"此前执行进程已结束"})


def checked(db, revision):
    pending(db)
    current,cells = contents(db)
    if type(revision) is not int or revision != current:
        raise Busy("Notebook 版本已改变，请重新打开")
    return cells


def replace(db,cells):
    db.execute("UPDATE notebook_book SET revision=revision+1,cells=? WHERE id=1",(encode(cells),))


def cell_at(cells, key):
    for index,cell in enumerate(cells):
        if cell["id"] == key:
            return index
    raise DataError("Notebook 单元不存在")


def modify(db, op, args):
    cells = checked(db,args["revision"])
    code_limit = 524288 if args.get("allowLargeCode") else 32768
    if op == "add":
        if len(cells) >= MAX_CELLS:
            raise DataError(f"每份工程 Notebook 最多 {MAX_CELLS} 个单元")
        cell = dict(id=uuid4().hex, cell_type="code", metadata={})
        cells.append(edited(cell,args["code"],max_bytes=code_limit))
    else:
        n = cell_at(cells,args["cell"])
        cells[n] = edited(cells[n],args["code"],max_bytes=code_limit)
    replace(db,cells)


def document(cells):
    cells,widgets=notebook_widgets.portable(cells)
    return dict(nbformat=4,nbformat_minor=5,metadata={**({"widgets":widgets} if widgets else {}),"kernelspec":{
        "name":"python3","language":"python","display_name":"Python 3"}},cells=cells)


def rows(db):
    return [dict(id=row["id"], cell=row["cell"], epoch=row["epoch"], source=row["source"],
                 started=row["started"], ended=row["ended"], result=listed_result(json.loads(row["result"])))
            for row in db.execute("SELECT * FROM notebook_events ORDER BY rowid DESC LIMIT 100")]


def reserve(db, args, epoch):
    key = args["intent"]
    if not isinstance(key,str) or not re.fullmatch(r"[a-f0-9]{32}",key):
        raise DataError("Notebook 执行标识无效")
    if db.execute("SELECT 1 FROM notebook_events WHERE id=?",(key,)).fetchone():
        raise Busy("这次运行已经登记，请查看执行记录")
    cells = checked(db,args["revision"])
    cell = cells[cell_at(cells,args["cell"])]
    if not cell["source"].strip():
        raise DataError("请输入要运行的代码")
    db.execute(f"INSERT INTO notebook_events VALUES(?,?,?,?,{NOW},NULL,?,?,?)",
               (key,cell["id"],epoch,cell["source"],encode({"status":"running"}),*current_process()))
    return notebook_widgets.execution(cell)


def complete(db, intent, result):
    db.execute(f"UPDATE notebook_events SET ended={NOW},result=? WHERE id=? AND ended IS NULL",
               (encode(result),intent))


def finish(db,args,result):
    if result.get("kind")=="widget":
        _,cells=contents(db)
        notebook_widgets.finish(cells,args,result)
        replace(db,cells)
        complete(db,args["intent"],result)
        return
    if result["status"] in ("ok","error"):
        _,cells = contents(db)
        cell = cells[cell_at(cells,args["cell"])]
        cell.update(outputs=result["outputs"], execution_count=result["count"])
        row = db.execute("SELECT epoch FROM notebook_events WHERE id=?",(args["intent"],)).fetchone()
        cell["metadata"]["sciauto"] = dict(intent=args["intent"], epoch=row["epoch"],
                                         truncated=result["truncated"])
        if result.get("widgets"):
            cell["metadata"]["sciauto"]["widgets"]=result["widgets"]
        replace(db,cells)
    else:
        _,cells = contents(db)
        n = cell_at(cells,args["cell"])
        cells[n] = edited(cells[n],cells[n]["source"])
        replace(db,cells)
    complete(db,args["intent"],result)


def claim(db, token):
    row = db.execute("SELECT * FROM notebook_owner WHERE id=1").fetchone()
    if row and row["token"] != token and not definitely_exited(row["pid"],row["birth"]):
        raise Busy("请先关闭另一窗口所属的 Notebook 桌面进程")
    db.execute("INSERT OR REPLACE INTO notebook_owner VALUES(1,?,?,?)",(token,*current_process()))


def restarted(db,epoch):
    db.execute("UPDATE notebook_book SET revision=revision+1 WHERE id=1")
    db.execute(f"INSERT INTO notebook_events VALUES(?,NULL,?,'',{NOW},{NOW},?,NULL,NULL)",
               (uuid4().hex,epoch,encode({"status":"restart"})))
