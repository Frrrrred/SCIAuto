"""Non-Blocking `Dreaming` Consolidator, `Observations` Proof-Count Synthesis & Office-Hours Privacy Gate (`workbench/memory_dreamer.py`).

Implements SCIAutoMemory (`Observations` + `Reflect`) + Anthropic `Dreaming` + gstack Office-Hours Privacy Gate:
1. `run_post_turn_dream_consolidation`: syncs human `.md` edits, refreshes provenance validity, audits doc-rot,
   and synthesizes proof-counted `Observations` summaries across approved memories without blocking live turns.
2. `reflect_memories`: dispositions-aware synthesis (`skepticism`, `literalism`, `empathy`) over 4-way RRF recall hits,
   always foregrounding `negative_result` dead-ends so refuted branches are never repeated.
3. `sanitize_external_search_query`: scrubs private workspace filenames, internal hex IDs, and unpublished precise
   decimals before external web/literature queries (`Office-Hours Privacy Gate`).
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re
import threading
import time

from sciauto import fs_atomic
from workbench.event_log import host_control_write_scope, record_host_file_digest


def sanitize_external_search_query(raw_query: str, *, private_terms=()) -> dict:
    """Scrub private workspace paths, hex hashes, unpublished multi-decimal metrics and project-private names
    (e.g. the project folder name) before a query leaves the machine."""
    q = str(raw_query or "").strip()
    scrubbed = re.sub(r"\b[0-9a-f]{16,64}\b", "", q, flags=re.I)
    scrubbed = re.sub(r"(?:[A-Za-z]:\\|/)[^\s]+", "", scrubbed)
    scrubbed = re.sub(r"\b\d+\.\d{3,}\b%?", "", scrubbed)
    removed_terms = []
    for term in private_terms or ():
        t = str(term or "").strip()
        if len(t) >= 3 and re.search(re.escape(t), scrubbed, flags=re.I):
            scrubbed = re.sub(re.escape(t), "", scrubbed, flags=re.I)
            removed_terms.append(t)
    scrubbed = re.sub(r"\s+", " ", scrubbed).strip()
    return {
        "ok": True,
        "originalLength": len(q),
        "sanitizedQuery": scrubbed,
        "redacted": scrubbed != q,
        "removedPrivateTerms": removed_terms,
    }


def reflect_memories(
    workspace_path: str | Path,
    *,
    query: str,
    skepticism: int = 4,
    literalism: int = 4,
) -> dict:
    from workbench import memory_fabric

    fab = memory_fabric.MemoryFabric(workspace_path)
    hits = fab.search(query, only_approved=True, limit=8)
    neg_hits = [h for h in hits if h.get("claim_type") == "negative_result"]
    # A high-scoring cluster must not displace an earlier, directly relevant counterexample.
    terms=set(re.findall(r"[\w-]+",query.casefold()))
    for h in fab.list_entries(review_state="approved"):
        if h.get("claim_type")!="negative_result" or any(n["id"]==h["id"] for n in neg_hits):continue
        if terms.intersection(re.findall(r"[\w-]+",(h["title"]+" "+h["body"]).casefold())):neg_hits.append(h)
    def observation(h):
        return dict(id=h["id"],revision=h.get("revision"),title=h["title"],body=h["body"][:240],provenance=h.get("provenance",{}))
    pos_hits = [h for h in hits if h.get("claim_type") != "negative_result"]
    return {
        "ok": True,
        "query": query,
        "disposition": {"skepticism": max(1, min(5, int(skepticism))), "literalism": max(1, min(5, int(literalism)))},
        "proofCount": len(pos_hits)+len(neg_hits),
        "negativeConstraints": [observation(h) for h in neg_hits],
        "supportingObservations": [observation(h) for h in pos_hits],
    }


def document_checkpoints(fab, approved):
    import json
    from . import memory_sources
    from contextlib import closing
    grouped={}
    for entry in approved:
        prov=entry["provenance"]
        locators=prov.get("file_line",[])
        for loc in ([locators] if isinstance(locators,str) else locators):
            match=re.fullmatch(r"([^:]+):L?(\d+)(?:-L?(\d+))?",loc)
            if match:
                name,first,last=match.groups()
                grouped.setdefault(name,[]).append((loc,int(first),int(last or first),entry))
    docs=[]
    for name,ranges in sorted(grouped.items()):
        with closing(fab._connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS dream_documents(path TEXT PRIMARY KEY,version TEXT,summary TEXT)")
            target=memory_sources.member(fab.root,name,{})
            with memory_sources.open_source(fab.root, target) as stream:
                raw=stream.read()
            version=hashlib.sha256(raw).hexdigest()
            if any(e["provenance"].get("_resolved",{}).get(loc)!=version for loc,_,_,e in ranges):
                continue
            signature=hashlib.sha256(json.dumps([version,sorted((r,e["id"],e["revision"]) for r,_,_,e in ranges)]).encode()).hexdigest()
            row=db.execute("SELECT summary FROM dream_documents WHERE path=? AND version=?",(name,signature)).fetchone()
            if row:docs.append(json.loads(row[0]));continue
            lines=raw.decode("utf-8-sig").splitlines()
            claims=[]
            for loc,first,last,e in ranges:
                excerpt="\n".join(lines[first-1:last])
                claims.append(dict(locator=loc,excerpt=excerpt,excerptSha256=hashlib.sha256(excerpt.encode()).hexdigest(),
                                   memoryId=e["id"],revision=e["revision"],claimType=e["claim_type"],title=e["title"]))
            doc=dict(path=name,sha256=version,claims=claims)
            db.execute("INSERT OR REPLACE INTO dream_documents VALUES(?,?,?)",(name,signature,json.dumps(doc,ensure_ascii=False)))
            docs.append(doc)
    return docs


def run_post_turn_dream_consolidation(workspace_path: str | Path) -> dict:
    from workbench import memory_fabric

    ws = Path(workspace_path).resolve()
    fab = memory_fabric.MemoryFabric(ws)
    md_sync = fab.sync_from_markdown()
    rot = fab.audit_doc_rot()
    approved = fab.list_entries(review_state="approved",auto_refresh=True)
    documents=document_checkpoints(fab,approved)

    by_type: dict[str, list[dict]] = {}
    for entry in approved:
        by_type.setdefault(entry["claim_type"], []).append(entry)

    observations = [
        {
            "claimType": ctype,
            "proofCount": len(items),
            "titles": [it["title"] for it in items[:5]],
            "latestUpdatedMs": max((int(it.get("updated_ms") or 0) for it in items), default=0),
        }
        for ctype, items in sorted(by_type.items())
    ]

    obs_file = ws / ".sciauto" / "memory" / "observations.json"
    payload = {
        "consolidatedAt": round(time.time(), 3),
        "markdownSynced": md_sync,
        "staleMemoryCount": len(rot.get("staleMemoryIds") or ()),
        "staleDocRefCount": len(rot.get("staleDocRefs") or ()),
        "observations": observations,"documents":documents,
    }

    def _rec(dest: Path, raw: bytes) -> None:
        record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)

    with host_control_write_scope(obs_file):
        fs_atomic.atomic_write_json(obs_file, payload, on_written=_rec)

    return {"ok": True, **payload}


_DREAM_LOCK = threading.Lock()
_DREAMING: set[str] = set()
_DREAM_THREADS: set[threading.Thread] = set()


def _has_consolidatable_memory(ws: Path) -> bool:
    import sqlite3
    from contextlib import closing

    topics_dir = ws / ".sciauto" / "memory" / "topics"
    if topics_dir.is_dir() and any(topics_dir.glob("*.md")):
        return True
    db_file = ws / ".sciauto" / "memory_fabric.sqlite3"
    if not db_file.is_file():
        return False
    try:
        with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True, timeout=1.0)) as conn:
            row = conn.execute("SELECT 1 FROM memories LIMIT 1").fetchone()
            return row is not None
    except sqlite3.Error:
        return False


def wait_all_dreams(timeout: float = 3.0) -> None:
    with _DREAM_LOCK:
        threads = list(_DREAM_THREADS)
    for t in threads:
        t.join(timeout=timeout)


def schedule_post_turn_dream(workspace_path: str | Path, *, min_interval_sec: float = 600.0):
    """Non-blocking Dreaming: after a turn is committed, consolidate memory in a background thread.

    Runs only for projects that actually contain memory entries or markdown topic notes, at most once per
    `min_interval_sec`, and never twice concurrently for the same project."""
    ws = Path(workspace_path).resolve()
    if not _has_consolidatable_memory(ws):
        return None
    obs = ws / ".sciauto" / "memory" / "observations.json"
    try:
        if obs.is_file() and time.time() - obs.stat().st_mtime < min_interval_sec:
            return None
    except OSError:
        return None
    key = str(ws)
    with _DREAM_LOCK:
        if key in _DREAMING:
            return None
        _DREAMING.add(key)

    def _run():
        try:
            if (ws / ".sciauto").is_dir():
                run_post_turn_dream_consolidation(ws)
        except Exception as exc:  # silent-ok: background consolidation must never break a committed turn
            logging.getLogger(__name__).warning("dream consolidation failed for %s: %s", ws, exc)
        finally:
            with _DREAM_LOCK:
                _DREAMING.discard(key)
                _DREAM_THREADS.discard(threading.current_thread())

    t = threading.Thread(target=_run, name="sciauto-dream", daemon=True)
    with _DREAM_LOCK:
        _DREAM_THREADS.add(t)
    t.start()
    return t
