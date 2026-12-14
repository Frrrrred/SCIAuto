"""Content-addressed, conversation-scoped inspection of an explicitly selected SAV."""
import json
from pathlib import Path
from contextlib import contextmanager
from hashlib import sha256

from local_data_figures import access, member
from local_research import b64
from local_bibliography import stamp
from workbench import plot_data, sav_capacity, sav_dictionary_driver, turns
from workbench.project import Busy
from workbench.research_engine import run

PROFILE = plot_data.IMAGE + "/" + sha256(Path(sav_dictionary_driver.__file__).read_bytes()).hexdigest()
TABLE = """CREATE TABLE IF NOT EXISTS sav_dictionaries(
    chat TEXT, path TEXT, sha TEXT, profile TEXT, inspected TEXT, payload TEXT, digest TEXT,
    PRIMARY KEY(chat,path,sha,profile))"""


@contextmanager
def scope(project, lease, jobs, chat, write=False):
    with project.transaction(write=write) as db:
        project.authorize(db, lease, "write" if write else "read")
        jobs._chat(db,lease,chat)
        yield db


def receipt(key, inspected, payload, digest):
    _, path, sha, profile = key
    if sha256(payload.encode()).hexdigest() != digest:
        raise ValueError("保存的数据字典摘要不符")
    return dict(path=path, sha256=sha, profile=profile, inspected=inspected,
                digest=digest, table=json.loads(payload))


def cached(db, key):
    if not turns.exists(db, "sav_dictionaries"):
        return None
    row = db.execute("SELECT inspected,payload,digest FROM sav_dictionaries WHERE chat=? AND path=? AND sha=? AND profile=?",key).fetchone()
    return receipt(key,*row) if row else None


def extract(data, path):
    shape = sav_capacity.read(data,path)
    table = run("sav-dictionary", {"data":b64(data)})
    if [f["name"] for f in shape["fields"]] != [f["name"] for f in table["fields"]]:
        raise ValueError("字典的字段顺序与SAV 源文件不符")
    if table["rows"] not in (None,-1,shape["rows"]):
        raise ValueError("字典的观测数与 SAV 源文件不符")
    table["rows"] = shape["rows"]
    payload = json.dumps(table, ensure_ascii=False, allow_nan=False, separators=(",",":"))
    return stamp(), payload, sha256(payload.encode()).hexdigest()


def inspect(project, lease, jobs, secret, chat, item, checksum):
    access(project,lease,jobs,chat,"read")
    path, data, sha = member(project,lease,secret,item)
    if not sav_capacity.is_sav(path):
        raise ValueError("请选择 SAV 源文件")
    if sha != checksum:
        raise Busy("源文件与已选版本不同，请重新读取")
    key = (chat,path,sha,PROFILE)
    with scope(project,lease,jobs,chat) as db:
        previous = cached(db,key)
    if previous:
        return previous
    result = extract(data,path)
    writable = lease.role != "reader"
    with scope(project,lease,jobs,chat,writable) as db:
        if not writable:
            return receipt(key,*result)
        db.execute(TABLE)
        db.execute("INSERT OR IGNORE INTO sav_dictionaries VALUES(?,?,?,?,?,?,?)",key+result)
        return cached(db,key)
