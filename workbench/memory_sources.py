"""Resolve declared scientific memory sources from local, versioned records."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from . import member_io
from .event_log import host_control_write_scope, is_reparse_or_link


class EvidenceChanged(ValueError):
    status="changed"

class EvidenceMissing(ValueError):
    status="missing"

class EvidenceBlinded(ValueError):
    status="blinded"


def ledger_expected(root):
    """Recognize prior file evidence even if its access-control database is now missing."""
    from . import provenance
    control = root / ".sciauto"
    if os.path.lexists(provenance.workspace_vault_path(root) / "manifest.json"):
        return True
    if os.path.lexists(control / "memory" / "hypothesis_proposals.json"):
        return True
    path = control / "memory_fabric.sqlite3"
    if not os.path.lexists(path):
        return False
    if is_reparse_or_link(control) or is_reparse_or_link(path):
        return True
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            return db.execute(
                "SELECT 1 FROM memory_entries WHERE json_type(provenance,'$.file_line') IS NOT NULL "
                "OR json_type(provenance,'$.data_sha256') IS NOT NULL LIMIT 1"
            ).fetchone() is not None
    except (OSError, sqlite3.Error):
        return True


def prepare_first_ledger(root):
    """Only a new file-backed memory may initialize its project's first lock ledger."""
    from . import provenance
    ledger = root / ".sciauto" / "provenance.sqlite3"
    if os.path.lexists(ledger):
        return
    with host_control_write_scope(ledger):
        if os.path.lexists(ledger):
            return
        if ledger_expected(root):
            raise EvidenceMissing("工程盲锁账本缺失，请先恢复原账本")
        provenance.ProvenanceLedger(root)


def _read_locks(root):
    from . import provenance
    ledger = root / ".sciauto" / "provenance.sqlite3"
    if not ledger.is_file() or is_reparse_or_link(ledger.parent) or is_reparse_or_link(ledger) or ledger.stat().st_nlink != 1:
        raise EvidenceMissing("工程盲锁账本缺失或路径已变化，请先恢复原账本")
    try:
        with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            locks = {r[0] for r in db.execute("SELECT path FROM blind_locks WHERE locked=1")}
    except sqlite3.Error as exc:
        raise EvidenceMissing("无法核对工程盲锁账本，请检查原账本") from exc
    with provenance._BLIND_MEM_LOCK:
        locks.update(provenance._INPROC_BLIND_LOCKS.get(provenance._ctrl_key(ledger), {}))
    return locks


def member(root, name, cache):
    parts = Path(name)
    if parts.is_absolute() or parts.drive or not parts.parts or any(p in ("..",".sciauto",".git") for p in (s.casefold() for s in parts.parts)):
        raise ValueError("无效的工程记忆来源路径")
    target = root / parts
    if "locks" not in cache:
        cache["locks"] = _read_locks(root)
    from . import agent_tools
    if agent_tools._is_blind_locked_nfc_nfd(parts.as_posix(), cache["locks"]):
        raise EvidenceBlinded("记忆来源受活动盲锁保护")
    return target


@contextmanager
def open_source(root, file):
    try:
        with member_io.open_file(root, file.relative_to(root).as_posix()) as stream:
            yield stream
    except (FileNotFoundError, NotADirectoryError, PermissionError) as exc:
        raise EvidenceMissing(f"记忆来源缺失或路径不受信任：{file.name}") from exc


def source_size(root, name, cache):
    with open_source(root, member(root, name, cache)) as stream:
        return os.fstat(stream.fileno()).st_size


def _has_result(chunk, number, required):
    if isinstance(required, tuple) and not required[0] <= number <= required[1]:
        return False
    return bool(chunk.decode("utf-8-sig", errors="replace").strip())


def _fingerprint(stream, lines, required):
    if not lines and not required:
        return hashlib.file_digest(stream, "sha256").hexdigest(), None
    sha = hashlib.sha256()
    count = 0
    found = not required
    chunks = stream if lines else iter(lambda: stream.read(262144), b"")
    for count, chunk in enumerate(chunks, 1):
        sha.update(chunk)
        found = found or _has_result(chunk, count, required)
    if not found:
        raise ValueError("实验结果来源为空或指定范围没有有效内容")
    return sha.hexdigest(), count if lines else None


def source_file(root, name, cache, lines=False, *, required=None):
    file = member(root, name, cache)
    key = (file, lines, required)
    if key not in cache:
        with open_source(root, file) as stream:
            value = _fingerprint(stream, lines, required)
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


def resolve(root, prov, cache=None, *, require_result=False):
    from .memory_fabric import _matches_prov_field
    cache = {} if cache is None else cache
    result = {}
    for name,sha in (prov.get("data_sha256") or {}).items():
        actual,_ = source_file(root,name,cache,required=require_result)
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
                required = (int(a), int(b or a)) if require_result else None
                sha,count = source_file(root,name,cache,lines=True,required=required)
                if not 1<=int(a)<=int(b or a)<=count:
                    raise ValueError(f"工程来源行号超出范围：{s}")
                result[s] = sha
            else:
                result[s] = recorded(root,kind,s,prov.get("_origin",{}),cache)
    if not result:
        raise ValueError("科研记忆缺少可核验来源")
    return result
