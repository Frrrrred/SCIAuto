"""Resolve declared scientific memory sources from local, versioned records."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from .event_log import is_reparse_or_link


class EvidenceChanged(ValueError):
    status="changed"

class EvidenceMissing(ValueError):
    status="missing"

class EvidenceBlinded(ValueError):
    status="blinded"


def member(root, name, cache):
    parts = Path(name)
    if parts.is_absolute() or parts.drive or not parts.parts or any(p in ("..",".sciauto",".git") for p in (s.casefold() for s in parts.parts)):
        raise ValueError("无效的工程记忆来源路径")
    target = root / parts
    if not target.is_file() or any(is_reparse_or_link(p) for p in (target,*target.parents) if p==root or root in p.parents):
        raise EvidenceMissing(f"记忆来源缺失或路径已改变：{name}")
    if "locks" not in cache:
        from .provenance import ProvenanceLedger
        cache["locks"] = ProvenanceLedger(root).list_blind_locks()
    key = parts.as_posix().casefold()
    if any(key==p.casefold() or key.startswith(p.casefold()+"/") for p in cache["locks"]):
        raise EvidenceBlinded("记忆来源受活动盲锁保护")
    return target


def source_file(root, name, cache, lines=False):
    file = member(root,name,cache)
    key = (file,lines)
    if key not in cache:
        before = file.stat()
        with file.open("rb") as stream:
            if lines:
                sha = hashlib.sha256()
                count = 0
                for line in stream:
                    sha.update(line)
                    count += 1
                value = sha.hexdigest(),count
            else:
                value = hashlib.file_digest(stream,"sha256").hexdigest(),None
        after = file.stat()
        if (before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns):
            raise ValueError("核对期间来源文件已变化")
        cache[key] = value
    return cache[key]


def recorded(root, kind, source, origin, cache=None):
    rec_key = ("rec", kind, source, origin.get("chat"), origin.get("actor"))
    if isinstance(cache, dict) and rec_key in cache:
        val = cache[rec_key]
        if isinstance(val, Exception):
            raise val
        return val
    project = root/".sciauto"/"project.sqlite3"
    if not project.is_file() or is_reparse_or_link(project):
        raise ValueError("出处缺少对应的本地工程记录")
    with closing(sqlite3.connect(project.as_uri()+"?mode=ro",uri=True)) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if kind=="turn" and {"jobs","messages"}<=tables:
            job = source.split(":",1)[1]
            row = db.execute("""SELECT j.chat,j.actor,m.n,m.text FROM jobs j JOIN messages m ON m.job=j.id
                              WHERE j.id=? AND m.role='assistant' ORDER BY m.n DESC LIMIT 1""",(job,)).fetchone()
            if row and (not origin.get("chat") or row[0]==origin["chat"]) and (not origin.get("actor") or row[1]==origin["actor"]):
                out = dict(turn=job,message=row[2],sha256=hashlib.sha256(row[3].encode()).hexdigest())
                if isinstance(cache, dict):
                    cache[rec_key] = out
                return out
        if kind=="doi":
            doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)","",source,flags=re.I).lower()
            if {"lit_editions","lit_screen","lit_queries"}<=tables:
                for edition,sha,xmlsha,chat in db.execute("""SELECT e.id,e.sha,e.xmlsha,q.chat FROM lit_editions e
                        JOIN lit_screen s ON s.edition=e.id JOIN lit_queries q ON q.id=s.query
                        WHERE lower(e.doi)=? ORDER BY e.id""",(doi,)):
                    if not origin.get("chat") or chat==origin["chat"]:
                        out = dict(doi=doi,edition=edition,sha256=sha,xmlsha=xmlsha)
                        if isinstance(cache, dict):
                            cache[rec_key] = out
                        return out
            if {"paper_versions","paper_members","paper_raw"}<=tables:
                for metadata,chat in db.execute("SELECT p.metadata,m.chat FROM paper_versions p JOIN paper_members m ON m.id=p.id"):
                    m=json.loads(metadata)
                    if str(m.get("doi","")).casefold()==doi and (not origin.get("chat") or chat==origin["chat"]):
                        out = dict(doi=doi,metadataSha256=hashlib.sha256(metadata.encode()).hexdigest())
                        if isinstance(cache, dict):
                            cache[rec_key] = out
                        return out
    err = EvidenceMissing(f"查无可核验的本地{kind}记录：{source}")
    if isinstance(cache, dict):
        cache[rec_key] = err
    raise err


def resolve(root, prov, cache=None):
    from .memory_fabric import _matches_prov_field
    cache = {} if cache is None else cache
    result = {}
    for name,sha in (prov.get("data_sha256") or {}).items():
        actual,_ = source_file(root,name,cache)
        if actual!=sha:
            raise EvidenceChanged(f"数据完整性校验失败：源数据 {name} 当前哈希与声明值不一致")
        result["data:"+name] = actual
    for kind in ("turn","doi","file_line"):
        if kind not in prov:
            continue
        values = prov[kind] if isinstance(prov[kind],list) else [prov[kind]]
        if not values:
            raise ValueError("出处列表为空")
        for s in values:
            if not isinstance(s,str) or not _matches_prov_field(kind,s):
                raise ValueError("出处字段格式无效")
            if kind=="file_line":
                name,a,b = re.fullmatch(r"([^:]+):L?(\d+)(?:-L?(\d+))?",s).groups()
                sha,count = source_file(root,name,cache,lines=True)
                if not 1<=int(a)<=int(b or a)<=count:
                    raise ValueError(f"工程来源行号超出范围：{s}")
                result[s] = sha
            else:
                result[s] = recorded(root,kind,s,prov.get("_origin",{}),cache)
    if not result:
        raise ValueError("科研记忆缺少可核验来源")
    return result
