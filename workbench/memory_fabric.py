"""B1 & B3 Unified Provenance-Bound Scientific Memory Fabric & Supervised Auto-Memory.
Unifies project memories with mandatory provenance, automatic `stale` invalidation on data SHA drift,
human review workflow (`proposed -> approved | rejected | stale`), and <=200-line / <=25KB `MEMORY.md`
index + per-topic Markdown ledgers (including `negative_result.md`).
"""
from __future__ import annotations
from . import event_log, memory_sources
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

from .event_log import (
    host_control_write_scope,
    host_db_tx_scope,
    is_reparse_or_link,
    record_host_db_patch,
    record_host_db_row,
    record_host_db_schema_init,
    record_host_file_digest,
)

ALLOWED_CLAIM_TYPES = frozenset(
    {
        "negative_result",
        "calibration_constant",
        "verified_observation",
        "dataset_quirk",
        "env_pitfall",
        "preference",
        "working_hypothesis",
    }
)
CLAIM_PRIORITY = {
    "negative_result": 0,
    "calibration_constant": 1,
    "verified_observation": 2,
    "dataset_quirk": 3,
    "env_pitfall": 4,
    "preference": 5,
    "working_hypothesis": 6,
}
CLAIM_LABELS = {
    "negative_result": "阴性结论与证伪路径账本",
    "calibration_constant": "仪器与模拟标定常数",
    "verified_observation": "已核实验观测结论",
    "dataset_quirk": "数据集清洗口径与异常值",
    "env_pitfall": "运行环境与依赖踩坑",
    "preference": "学术规范与审稿排版偏好",
    "working_hypothesis": "待验证工作假设",
}
MAX_INDEX_LINES = 200
MAX_INDEX_BYTES = 25_600

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_TURN_PROV_RE = re.compile(r"^@?turn:[A-Za-z0-9_-]{2,64}$")
_FILE_LINE_RE = re.compile(r"^[^:\s]{1,220}:L?\d+(?:-L?\d+)?$")
_DOI_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?10\.\d{4,9}/\S+$", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_entries (
    id           TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    body         TEXT NOT NULL,
    claim_type   TEXT NOT NULL,
    scope        TEXT NOT NULL,
    provenance   TEXT NOT NULL,
    created_by   TEXT NOT NULL,
    review_state TEXT NOT NULL CHECK (review_state IN ('proposed','approved','rejected','stale')),
    reviewer     TEXT,
    revision     INTEGER NOT NULL,
    created_ms   INTEGER NOT NULL,
    updated_ms   INTEGER NOT NULL
);
"""


def _tokenize(text: str) -> set[str]:
    return set(_token_seq(text))


def _token_seq(text: str) -> list[str]:
    """Words (>=2 chars) plus CJK characters and bigrams, keeping repeats (term frequency matters for BM25)."""
    low = str(text or "").casefold()
    words = re.findall(r"[a-z0-9_.\-]{2,}", low)
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", low))
    bigrams = [cjk[i : i + 2] for i in range(len(cjk) - 1)] if len(cjk) >= 2 else []
    return words + list(cjk) + bigrams


def _fts5_bm25(query: str, documents: list[str], tokenized: bool = False) -> list[float] | None:
    """Okapi BM25 (term frequency + length normalisation) from SQLite FTS5 over the same tokens as `_tokenize`.
    Returns one non-negative score per document, or None when this SQLite build lacks FTS5."""
    q_toks = sorted(set(_token_seq(query)))
    if not q_toks or not documents:
        return None
    try:
        with closing(sqlite3.connect(":memory:")) as con:
            con.execute("CREATE VIRTUAL TABLE d USING fts5(t, tokenize=\"unicode61 remove_diacritics 0 tokenchars '-_.'\")")
            texts = documents if tokenized else (" ".join(_token_seq(doc)) for doc in documents)
            con.executemany("INSERT INTO d(rowid, t) VALUES(?, ?)", enumerate(texts, start=1))
            match = " OR ".join('"' + t.replace('"', '""') + '"' for t in q_toks)
            rows = con.execute("SELECT rowid, -bm25(d) FROM d WHERE d MATCH ?", (match,)).fetchall()
    except sqlite3.OperationalError:
        return None
    out = [0.0] * len(documents)
    for rowid, score in rows:
        out[int(rowid) - 1] = max(0.0, float(score))
    return out


_DENSE_ENCODER: object = None  # None = not probed yet, False = unavailable


def _dense_encoder():
    """ONNX sentence encoder when onnxruntime, tokenizers and weights are present; otherwise False."""
    global _DENSE_ENCODER
    if _DENSE_ENCODER is None:
        weights = Path(os.environ.get("SCIAUTO_MEMORY_WEIGHTS") or "/engine/memory_weights")
        try:
            if not ((weights / "model_quantized.onnx").is_file() and (weights / "tokenizer.json").is_file()):
                raise FileNotFoundError(str(weights))
            from .memory_encoder import Encoder

            _DENSE_ENCODER = Encoder(weights)
        except (ImportError, OSError, RuntimeError, ValueError):
            _DENSE_ENCODER = False
    return _DENSE_ENCODER


def _dense_cosines(query: str, documents: list[str]) -> list[float] | None:
    enc = _dense_encoder()
    if not enc or not documents:
        return None
    q = enc.vectors([query])[0]
    out: list[float] = []
    for i in range(0, len(documents), 16):
        out.extend(float(x) for x in enc.vectors(documents[i : i + 16]) @ q)
    return out


def retrieval_backends() -> dict:
    return {"lexical": "fts5_bm25" if _fts5_bm25("probe", ["probe"]) is not None else "python_idf",
            "dense": "onnx" if _dense_encoder() else "trigram"}


def _normalize_data_sha_map(d_sha: object) -> dict[str, str] | None:
    if d_sha is None:
        return None
    raw_pairs: list[tuple[str, str]] = []
    if isinstance(d_sha, dict):
        raw_pairs = [(str(k).strip(), str(v).strip().lower()) for k, v in d_sha.items() if str(k).strip()]
    elif isinstance(d_sha, list):
        for item in d_sha:
            if isinstance(item, dict) and item.get("path") and item.get("sha256"):
                raw_pairs.append((str(item["path"]).strip(), str(item["sha256"]).strip().lower()))
            else:
                raise ValueError("provenance.data_sha256 必须为 {rel_path: sha256} 字典或含 path/sha256 的列表")
    else:
        raise ValueError("provenance.data_sha256 格式无效")

    out: dict[str, str] = {}
    for k, v in raw_pairs:
        if not _HEX64_RE.fullmatch(v):
            raise ValueError(f"provenance.data_sha256 的哈希值必须为 64 位小写十六进制 SHA-256: {k}={v!r}")
        out[k] = v
    return out or None


def _matches_prov_field(key: str, val: str) -> bool:
    s = val.strip()
    if not s:
        return False
    if key == "turn":
        return bool(_TURN_PROV_RE.fullmatch(s))
    if key == "file_line":
        return bool(_FILE_LINE_RE.fullmatch(s))
    if key == "doi":
        return bool(_DOI_RE.fullmatch(s))
    return False


def _turn_alias(provenance):
    if not isinstance(provenance,dict) or "turnId" not in provenance:
        return provenance
    result=dict(provenance)
    raw=result.pop("turnId")
    if not isinstance(raw,str):
        raise ValueError("轮次标识无效")
    token=raw.removeprefix("@turn:").removeprefix("turn:")
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}",token) or raw not in (token,"turn:"+token,"@turn:"+token):
        raise ValueError("轮次标识无效")
    canonical="@turn:"+token
    if "turn" in result and result["turn"] not in (canonical,"turn:"+token):
        raise ValueError("轮次出处不一致")
    return dict(result,turn=canonical)


def _has_valid_provenance(prov: object) -> bool:
    if not isinstance(prov, dict) or not prov:
        return False
    if "data_sha256" in prov and prov["data_sha256"] is not None:
        norm_map = _normalize_data_sha_map(prov["data_sha256"])
        if norm_map:
            return True
    for key in ("turn", "file_line", "doi"):
        val = prov.get(key)
        if isinstance(val, str) and _matches_prov_field(key, val):
            return True
        if isinstance(val, list) and any(_matches_prov_field(key, str(x)) for x in val):
            return True
    return False


def _file_sha256(path: Path) -> str:
    from .identity import sha256_file
    return sha256_file(path)


def _atomic_write_ctrl_file(dest: Path, data: bytes) -> None:
    from .identity import atomic_write_bytes
    atomic_write_bytes(dest, data, retry_perm=True)


_HYPOTHESIS_TYPES = {
    "tested": "working_hypothesis",
    "supported": "verified_observation",
    "falsified": "negative_result",
}


def _hypothesis_decision(outcome, evidence_note):
    decision = str(outcome or "").strip().lower()
    if decision not in _HYPOTHESIS_TYPES:
        raise ValueError("请明确登记人工意见或选择支持、证伪")
    note = evidence_note.strip() if isinstance(evidence_note, str) else ""
    if not note or len(note) > 600:
        raise ValueError("请填写 1 至 600 字的人工意见或实验核验依据")
    return decision, note


def _result_sources(provenance):
    if not isinstance(provenance, dict):
        raise ValueError("升格须提供新增实验结果出处，如 results.txt:L2")
    sources = {}
    if "file_line" in provenance:
        sources["file_line"] = provenance["file_line"]
    hashes = _normalize_data_sha_map(provenance.get("data_sha256"))
    if hashes:
        sources["data_sha256"] = hashes
    if not sources or set(provenance) != set(sources):
        raise ValueError("请单独提供新增实验结果的文件行号或数据 SHA-256，文献和会话不能代替实验结果")
    return sources


def _checked_sources(root, current, sources, proposal=None):
    cache = {}
    previous = memory_sources.resolve(root, current, cache)
    if current.get("_resolved") != previous:
        raise ValueError("原假设出处已变化或未核验，请刷新后复核")
    if not sources:
        return previous, {}
    results = memory_sources.resolve(root, sources, cache, require_result=True)
    if proposal is not None and proposal.get("resultSnapshot") != results:
        raise ValueError("提案中的实验结果已改变或缺少版本记录，请重新提交证据")
    known = {v for v in previous.values() if isinstance(v, str)}
    if not set(results.values()) - known:
        raise ValueError("未提供新增实验结果，重复或空白来源仅可登记人工意见")
    return previous, results


def _merge_result_sources(prov, sources):
    if "file_line" in sources:
        def lines(record):
            refs = record.get("file_line", [])
            return refs if isinstance(refs, list) else [refs]
        prov["file_line"] = list(dict.fromkeys(lines(prov) + lines(sources)))
    if "data_sha256" in sources:
        prov["data_sha256"] = {**(prov.get("data_sha256") or {}), **sources["data_sha256"]}


def _record_hypothesis(cur, decision, note, reviewer, sources, checked, now, proposal):
    prov = dict(cur["provenance"])
    if "_hypothesis" in prov:
        prov.setdefault("_hypothesisHistory", []).append(prov["_hypothesis"])
    event = {"outcome": decision, "evidenceNote": note, "reviewer": reviewer,
             "updatedMs": now, "expectedRevision": cur["revision"]}
    if proposal:
        event["proposalId"] = proposal["proposalId"]
    prov["_hypothesis"] = event
    if sources:
        event["resultSources"] = sources
        _merge_result_sources(prov, sources)
        prov["_resolved"] = {**checked[0], **checked[1]}
        if "_classification" in prov:
            prov.setdefault("_classificationHistory", []).append(prov["_classification"])
        prov["_classification"] = {"previous": cur["claim_type"], "type": _HYPOTHESIS_TYPES[decision],
                                   "actor": reviewer, "revision": cur["revision"] + 1}
    return json.dumps(prov, ensure_ascii=False, sort_keys=True)


def _guard_hypothesis_classification(current, target):
    if target == current["claim_type"] or target not in ("verified_observation", "negative_result"):
        return
    previous = current["provenance"].get("_classificationHistory", [])
    if current["claim_type"] == "working_hypothesis" or any(x.get("type") == "working_hypothesis" for x in previous):
        raise ValueError("请先保留工作假设，再从假设演化台提交新增实验结果及核验结论")


def _read_proposal_records(path):
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list) or any(
        not isinstance(x, dict) or not {"memoryId", "proposalId", "status"} <= x.keys() for x in items
    ):
        raise ValueError("无效的假设提案记录")
    return items


class MemoryFabric:
    """Host-governed scientific memory store.
    Note: `decide_proposal` and `auto_approve=True` are exclusively invoked by authenticated host UI routes
    (`frontend/local_backend.py`), NEVER exposed to model tool schemas (`agent_tools` / `ub_quality_and_memory`
    hardcode `_from_agent_tool=True`, `created_by='agent'`, `auto_approve=False`).
    """

    def __init__(self, workspace_path: str | Path, *, read_only=False):
        from . import event_log
        self.root = Path(workspace_path).resolve()
        self.meta_dir = self.root / ".sciauto"
        self.mem_dir = self.meta_dir / "memory"
        self.topics_dir = self.mem_dir / "topics"
        self.db_path = self.meta_dir / "memory_fabric.sqlite3"
        self.read_only = read_only
        if read_only:
            return
        self.topics_dir.mkdir(parents=True, exist_ok=True)
        if not event_log.schema_already_verified(self.db_path, "memory_fabric_v1"):
            need_init = not self.db_path.is_file()
            if not need_init:
                with closing(self._connect()) as db:
                    need_init = not event_log.table_exists(db, "memory_entries")
            if need_init:
                with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
                    with closing(self._connect()) as db, db:
                        db.execute(SCHEMA)
                    record_host_db_schema_init(self.db_path)
            event_log.mark_schema_verified(self.db_path, "memory_fabric_v1")
        idx_md = self.mem_dir / "MEMORY.md"
        if self.db_path.is_file() and idx_md.is_file() and "mem_" in idx_md.read_text("utf8", errors="ignore"):
            with closing(self._connect()) as db:
                legacy = [r[0] for r in db.execute(
                    "SELECT id FROM memory_entries WHERE review_state='approved' "
                    "AND claim_type='verified_observation' AND json_type(provenance,'$._classification') IS NULL")]
            if legacy:
                derived = (idx_md, self.topics_dir / "verified_observation.md")
                if any(any(mid in body for mid in legacy) for path in derived if path.is_file()
                       for body in (path.read_text("utf8"),)):
                    self.rebuild_markdown_views(_skip_refresh=True)

    def _connect(self) -> sqlite3.Connection:
        from . import event_log
        if self.read_only:
            db = sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, timeout=.25)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            return db
        return event_log.open_guarded_sqlite(self.db_path, timeout=8.0)

    def _row_to_dict(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        d["provenance"] = json.loads(d["provenance"])
        d["needsClassification"] = (d["claim_type"]=="unclassified" or
            d["claim_type"]=="verified_observation" and "_classification" not in d["provenance"])
        return d

    def _verify_data_sha_map_on_disk(self, d_map: dict[str, str] | None) -> None:
        if not isinstance(d_map, dict):
            return
        for rel_p, exp_sha in d_map.items():
            fp = (self.root / str(rel_p).replace("\\", "/").lstrip("/")).resolve()
            if self.root not in fp.parents or is_reparse_or_link(fp) or not fp.is_file():
                raise ValueError(f"数据完整性校验失败：源数据文件不存在或越界 `{rel_p}`")
            if _file_sha256(fp) != str(exp_sha).strip().lower():
                raise ValueError(f"数据完整性校验失败：源数据 `{rel_p}` 当前哈希与声明值不一致")

    def propose_memory(
        self,
        *,
        title: str,
        body: str,
        claim_type: str | None = None,
        scope: str = "project",
        provenance: dict,
        created_by: str = "agent",
        auto_approve: bool = False,
        origin_chat: str = "",
        origin_actor: str = "",
        _from_agent_tool: bool = False,
    ) -> dict:
        if _from_agent_tool:
            created_by = "agent"
            auto_approve = False
        clean_title = re.sub(r"\s+", " ", str(title or "")).strip()[:160]
        clean_body = str(body or "").strip()[:4000]
        if not clean_title or not clean_body:
            raise ValueError("科研记忆需要非空的 title 与 body")
        claim_type = "unclassified" if claim_type is None else claim_type
        if claim_type not in ALLOWED_CLAIM_TYPES and (claim_type != "unclassified" or auto_approve):
            raise ValueError(f"非法科研记忆类型: {claim_type!r}")
        provenance = _turn_alias(provenance)
        if not _has_valid_provenance(provenance):
            raise ValueError("科研记忆入库必须附带格式合法的可核验出处 provenance（@turn:<id>、64位 data_sha256、file:L行号 或 10.xxxx DOI）")
        if auto_approve and str(created_by or "agent") != "user":
            raise PermissionError("仅允许人类用户 (created_by='user') 直接免审入库，智能体提案必须经过人工审阅")

        norm_prov = {k:v for k,v in provenance.items() if k in ("data_sha256","turn","file_line","doi")}
        if claim_type != "unclassified":
            norm_prov["_classification"] = {"type":claim_type, "actor":created_by, "revision":1}
        if origin_chat or origin_actor:
            norm_prov["_origin"] = {"chat":origin_chat,"actor":origin_actor}
        if "data_sha256" in norm_prov and norm_prov["data_sha256"] is not None:
            norm_prov["data_sha256"] = _normalize_data_sha_map(norm_prov["data_sha256"])
        if "file_line" in norm_prov or norm_prov.get("data_sha256") or claim_type == "working_hypothesis":
            memory_sources.prepare_first_ledger(self.root)
        if auto_approve:
            norm_prov["_resolved"] = memory_sources.resolve(self.root,norm_prov)

        mem_id = f"mem_{uuid.uuid4().hex[:16]}"
        ts_ms = int(time.time() * 1000)
        state = "approved" if auto_approve else "proposed"
        prov_json = json.dumps(norm_prov, ensure_ascii=False, sort_keys=True)
        row_tup = (
            mem_id,
            clean_title,
            clean_body,
            claim_type,
            str(scope or "project"),
            prov_json,
            str(created_by or "agent"),
            state,
            "human_direct" if auto_approve else None,
            1,
            ts_ms,
            ts_ms,
        )
        with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                db.execute(
                    "INSERT INTO memory_entries(id, title, body, claim_type, scope, provenance, created_by, review_state, reviewer, revision, created_ms, updated_ms) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    row_tup,
                )
            record_host_db_row(self.db_path, "memory_entries", mem_id, row_tup)
        if auto_approve:
            self.rebuild_markdown_views()
        return self.get_entry(mem_id)  # type: ignore[return-value]

    def get_entry(self, mem_id: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM memory_entries WHERE id=?", (str(mem_id or "").strip(),)).fetchone()
        return self._row_to_dict(row) if row else None

    def list_entries(self, *, review_state: str | None = None, auto_refresh: bool = False,
                     ids=None) -> list[dict]:
        if auto_refresh and review_state in ("approved", None):
            self.refresh_provenance_validity()
        with closing(self._connect()) as db:
            clauses, args = [], []
            if review_state:
                clauses.append("review_state=?")
                args.append(review_state)
            if ids is not None:
                clauses.append("id IN (SELECT value FROM json_each(?))")
                args.append(json.dumps(list(ids)))
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            rows = db.execute("SELECT * FROM memory_entries" + where + " ORDER BY updated_ms DESC", args).fetchall()
        items = [self._row_to_dict(r) for r in rows]
        if review_state=="stale":
            cache={}
            for item in items:
                prov=item["provenance"]
                item["staleReason"]=prov.get("_staleReason","历史记录未保存失效原因")
                try:
                    resolved=memory_sources.resolve(self.root,prov,cache)
                    matches=not prov.get("_resolved") or prov["_resolved"]==resolved
                    item["sourceStatus"]="restored" if matches else "changed"
                    item["currentReason"]="出处可重新核验，仍待人工复核" if matches else "当前出处版本与已批准版本不同"
                except (ValueError,OSError) as exc:
                    item["sourceStatus"]=getattr(exc,"status","unavailable")
                    item["currentReason"]=str(exc) if isinstance(exc,ValueError) else "当前无法读取记忆出处"

        return [r for r in items if not r["needsClassification"]] if review_state=="approved" else items

    def decide_proposal(
        self,
        mem_id: str,
        *,
        action: str,
        reviewer: str = "user",
        edited_title: str | None = None,
        edited_body: str | None = None,
        edited_claim_type: str | None = None,
        expected_revision: int | None = None,
        revalidate_stale: bool = False,
        _from_agent_tool: bool = False,
    ) -> dict:
        if _from_agent_tool:
            raise PermissionError("智能体严禁调用记忆审批接口 decide_proposal")
        if action not in ("approve", "edit", "reject"):
            raise ValueError("action 必须为 approve / edit / reject")
        cur = self.get_entry(mem_id)
        if cur is None:
            raise KeyError(f"未找到记忆提案: {mem_id}")
        if expected_revision is not None and int(cur["revision"]) != int(expected_revision):
            raise ValueError(f"记忆条目版本号已改变（期望 {expected_revision}，当前 {cur['revision']}）")
        if cur["review_state"] == "rejected" and action != "reject":
            raise ValueError("已驳回的记忆提案不可重新激活，请提交带最新证据的新提案")

        prov = dict(cur["provenance"])
        if action=="reject" and edited_claim_type is not None:
            raise ValueError("驳回时不能修改分类")
        claim_type = cur["claim_type"] if edited_claim_type is None else edited_claim_type
        _guard_hypothesis_classification(cur, claim_type)
        if cur["review_state"]=="approved":
            prov.setdefault("_reviewHistory",[]).append({k:cur[k] for k in
                ("title","body","claim_type","review_state","reviewer","revision","updated_ms")})
        if action in ("edit","approve"):
            if claim_type not in ALLOWED_CLAIM_TYPES or cur["needsClassification"] and edited_claim_type is None:
                raise ValueError("请选择经人工核验的记忆类型")
            previous = prov.get("_classification")
            prov["_classification"] = {"previous":cur["claim_type"],"type":claim_type,"actor":reviewer,
                                       "revision":cur["revision"]+1}
            if previous:
                prov.setdefault("_classificationHistory",[]).append(previous)
        if action in ("approve", "edit"):
            if cur["review_state"]=="stale" and not revalidate_stale:
                raise ValueError("证据已失效，需要重新核验原始出处或提交新提案")
            if not prov.get("_legacySource"):
                if claim_type == "working_hypothesis":
                    memory_sources.prepare_first_ledger(self.root)
                resolved = memory_sources.resolve(self.root,prov)
                if prov.get("_resolved") and resolved!=prov["_resolved"]:
                    raise ValueError("原出处已变化，请提交包含新证据和结论的新提案")
                prov["_resolved"] = resolved
            prov.pop("_staleReason",None)

        new_title = re.sub(r"\s+", " ", str(edited_title)).strip()[:160] if edited_title else re.sub(r"\s+", " ", cur["title"]).strip()[:160]
        new_body = str(edited_body).strip()[:4000] if edited_body else cur["body"]
        new_state = "rejected" if action == "reject" else "approved"
        prov_json = json.dumps(prov, ensure_ascii=False, sort_keys=True)
        ts_ms = int(time.time() * 1000)
        expect_rev = int(expected_revision) if expected_revision is not None else int(cur["revision"])
        rev_str = str(reviewer or "user")
        with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                upd = db.execute(
                    "UPDATE memory_entries SET title=?, body=?, claim_type=?, provenance=?, review_state=?, reviewer=?, revision=?, updated_ms=? WHERE id=? AND revision=?",
                    (new_title, new_body, claim_type, prov_json, new_state, rev_str, expect_rev + 1, ts_ms, mem_id, expect_rev),
                )
                if upd.rowcount != 1:
                    raise ValueError(f"记忆条目 `{mem_id}` 在并发修改中版本号已改变，请刷新后重试")
            record_host_db_patch(
                self.db_path,
                "memory_entries",
                mem_id,
                {1: new_title, 2: new_body, 3: claim_type, 5: prov_json, 7: new_state, 8: rev_str, 9: expect_rev + 1, 11: ts_ms},
            )
        self.rebuild_markdown_views()
        return self.get_entry(mem_id)  # type: ignore[return-value]

    def refresh_provenance_validity(self) -> list[str]:
        candidates = self.list_entries(review_state="approved") + self.list_entries(review_state="proposed")
        if not candidates:
            return []
        sha_memo: dict = {}
        drifted_items: list[tuple[dict, str]] = []
        for item in candidates:
            prov = item["provenance"]
            d_map = prov.get("data_sha256")
            if prov.get("_legacySource") and not d_map:
                continue
            if item["review_state"] == "proposed" and not d_map:
                continue
            try:
                declared = prov if item["review_state"] == "approved" else {"data_sha256": d_map}
                resolved = memory_sources.resolve(self.root, declared, sha_memo)
                drifted = item["review_state"] == "approved" and (
                    resolved != prov.get("_resolved") and not (set(prov) == {"data_sha256"})
                )
            except (ValueError, OSError) as exc:
                drifted = True
                reason = str(exc) if isinstance(exc, ValueError) else "无法读取记忆出处"
            else:
                reason = "当前出处版本与已批准版本不同"
            if drifted:
                drifted_items.append((item, reason))
        if not drifted_items:
            return []
        stale_revs = []
        ts_ms = int(time.time() * 1000)
        with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                for item, reason in drifted_items:
                    old_rev = int(item["revision"])
                    prov_json = json.dumps({**item["provenance"], "_staleReason": reason}, ensure_ascii=False, sort_keys=True)
                    upd = db.execute(
                        "UPDATE memory_entries SET provenance=?, review_state='stale', revision=?, updated_ms=? WHERE id=? AND revision=?",
                        (prov_json, old_rev + 1, ts_ms, item["id"], old_rev),
                    )
                    if upd.rowcount == 1:
                        stale_revs.append((str(item["id"]), old_rev + 1, prov_json))
            for mid, new_rev, prov_json in stale_revs:
                record_host_db_patch(self.db_path, "memory_entries", mid, {5: prov_json, 7: "stale", 9: new_rev, 11: ts_ms})
        stale_ids = [m[0] for m in stale_revs]
        if stale_ids:
            self.rebuild_markdown_views(_skip_refresh=True)
        return stale_ids

    def rebuild_markdown_views(self, *, _skip_refresh: bool = False) -> dict:
        if not _skip_refresh:
            self.refresh_provenance_validity()
        with host_control_write_scope(self.db_path):
            approved = self.list_entries(review_state="approved")
            by_type: dict[str, list[dict]] = {}
            for item in approved:
                by_type.setdefault(item["claim_type"], []).append(item)

            for existing_topic in list(self.topics_dir.glob("*.md")):
                if existing_topic.stem not in by_type:
                    with host_control_write_scope(existing_topic):
                        if existing_topic.exists():
                            existing_topic.unlink()
                        record_host_file_digest(existing_topic, None, None)

            for ctype, items in by_type.items():
                topic_file = self.topics_dir / f"{ctype}.md"
                lines = [f"# {CLAIM_LABELS.get(ctype, ctype)} (`{ctype}`)", ""]
                for it in items:
                    prov_str = json.dumps(it["provenance"], ensure_ascii=False)
                    safe_lines = []
                    for ln in it["body"].splitlines():
                        stripped_ln = ln.lstrip()
                        if stripped_ln.startswith("#") or stripped_ln.startswith("- 出处溯源"):
                            safe_lines.append("\\" + ln)
                        else:
                            safe_lines.append(ln)
                    lines.append(f"## {it['title']} (`{it['id']}`)")
                    lines.append("\n".join(safe_lines))
                    lines.append(f"- 出处溯源：`{prov_str}`")
                    lines.append("")
                topic_bytes = ("\n".join(lines).rstrip() + "\n").encode("utf-8")
                with host_control_write_scope(topic_file):
                    _atomic_write_ctrl_file(topic_file, topic_bytes)
                    record_host_file_digest(topic_file, hashlib.sha256(topic_bytes).hexdigest(), topic_bytes)

            recall_counts = self._read_recall_counts()
            ordered = sorted(
                approved,
                key=lambda x: (
                    CLAIM_PRIORITY.get(x["claim_type"], 99),
                    -int(recall_counts.get(x["id"], {}).get("count", 0)),
                    -int(x["updated_ms"]),
                ),
            )
            idx_lines = [
                "# SCIAuto 工程科研记忆常驻索引 (MEMORY.md)",
                "> 上限：200 行 / 25 KB；详细证据见 `topics/<kind>.md`。",
                "",
            ]
            omitted = 0
            for it in ordered:
                one_liner = re.sub(r"\s+", " ", it["body"]).strip()[:90]
                bullet = f"- [{it['claim_type']}] **{it['title']}**：{one_liner} → `topics/{it['claim_type']}.md#{it['id']}`"
                candidate = "\n".join([*idx_lines, bullet, f"<!-- omitted: {omitted + 1} -->"]) + "\n"
                if len(idx_lines) >= MAX_INDEX_LINES - 1 or len(candidate.encode("utf-8")) > MAX_INDEX_BYTES - 120:
                    omitted += 1
                    continue
                idx_lines.append(bullet)
            if omitted > 0 and len(idx_lines) < MAX_INDEX_LINES:
                idx_lines.append(f"- … 另有 {omitted} 条已归档于 `topics/*.md`（可按语义检索按需调入）。")

            index_md = self.mem_dir / "MEMORY.md"
            idx_bytes = ("\n".join(idx_lines[:MAX_INDEX_LINES]) + "\n").encode("utf-8")
            with host_control_write_scope(index_md):
                _atomic_write_ctrl_file(index_md, idx_bytes)
                record_host_file_digest(index_md, hashlib.sha256(idx_bytes).hexdigest(), idx_bytes)
        return {"indexPath": str(index_md), "approvedCount": len(approved), "omittedInIndex": omitted}

    def archive_entry(
        self,
        mem_id: str,
        *,
        actor: str = "user",
        expected_revision: int | None = None,
        _from_agent_tool: bool = False,
    ) -> dict:
        if _from_agent_tool:
            raise PermissionError("智能体严禁归档受监督记忆")
        return self.decide_proposal(
            mem_id,
            action="reject",
            reviewer=actor,
            expected_revision=expected_revision,
            _from_agent_tool=False,
        )

    def migrate_legacy_memories(self, project_db_path: str | Path | None = None) -> dict:
        """Non-destructively import legacy `project_memory` SQLite rows and `.sciauto/on_demand_memory.jsonl` notes."""
        db_file = Path(project_db_path) if project_db_path else (self.meta_dir / "project.sqlite3")
        legacy_type_map = {
            "user": "preference",
            "feedback": "negative_result",
            "project": "dataset_quirk",
            "reference": "verified_observation",
        }
        candidates: list[tuple[str, str, str, str, dict]] = []
        if db_file.is_file():
            try:
                with closing(sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True, timeout=3.0)) as pconn:
                    has_pm = pconn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='project_memory'"
                    ).fetchone()
                    if has_pm:
                        for fname, ver, _mod, raw_fields in pconn.execute(
                            "SELECT filename, version, modified, fields FROM project_memory ORDER BY modified ASC"
                        ):
                            data = json.loads(raw_fields)
                            title = str(data.get("title") or "").strip()[:160]
                            body = str(data.get("body") or "").strip()[:4000]
                            if not title or not body:
                                continue
                            ctype = legacy_type_map.get(str(data.get("type") or ""), "verified_observation")
                            mid = "mem_leg_" + hashlib.sha256(f"pm:{fname}".encode("utf-8")).hexdigest()[:12]
                            prov = {
                                "_legacySource": "project_memory",
                                "_legacyFilename": fname,
                                "_legacyVersion": ver,
                                "_classification": {"type": ctype, "actor": "user", "revision": 1},
                            }
                            candidates.append((mid, title, body, ctype, prov))
            except (OSError, sqlite3.Error, ValueError):
                pass

        jsonl_file = self.meta_dir / "on_demand_memory.jsonl"
        if jsonl_file.is_file():
            try:
                for idx, ln in enumerate(jsonl_file.read_text(encoding="utf-8", errors="replace").splitlines()):
                    s = ln.strip()
                    if not s:
                        continue
                    try:
                        obj = json.loads(s)
                    except ValueError:
                        continue
                    if not isinstance(obj,dict) or any(k in obj for k in ("schemaVersion","fabricId","reviewState")):
                        continue
                    title = str(obj.get("title") or obj.get("topic") or obj.get("key") or f"历史笔记 #{idx + 1}").strip()[:160]
                    body = str(obj.get("body") or obj.get("content") or "").strip()[:4000]
                    if not title or not body:
                        continue
                    tags = [str(t).lower() for t in (obj.get("tags") or [])] if isinstance(obj.get("tags"), list) else []
                    ctype = "env_pitfall" if "pitfall" in tags else ("preference" if "preference" in tags else "verified_observation")
                    sig = hashlib.sha256(f"jsonl:{title}:{body}".encode("utf-8")).hexdigest()[:12]
                    mid = f"mem_leg_{sig}"
                    prov = {
                        "_legacySource": "on_demand_jsonl",
                        "_legacyLine": idx + 1,
                        "_classification": {"type": ctype, "actor": "user", "revision": 1},
                    }
                    candidates.append((mid, title, body, ctype, prov))
            except (OSError, ValueError):
                pass

        imported = 0
        ts_ms = int(time.time() * 1000)
        if candidates:
            with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
                with closing(self._connect()) as db, db:
                    for mid, title, body, ctype, prov in candidates:
                        exists_row = db.execute("SELECT 1 FROM memory_entries WHERE id=?", (mid,)).fetchone()
                        if exists_row:
                            continue
                        prov_json = json.dumps(prov, ensure_ascii=False, sort_keys=True)
                        row_tup = (mid, title, body, ctype, "project", prov_json, "user", "approved", "legacy_migration", 1, ts_ms, ts_ms)
                        db.execute(
                            "INSERT INTO memory_entries(id, title, body, claim_type, scope, provenance, created_by, review_state, reviewer, revision, created_ms, updated_ms) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            row_tup,
                        )
                        record_host_db_row(self.db_path, "memory_entries", mid, row_tup)
                        imported += 1
        if imported:
            self.rebuild_markdown_views(_skip_refresh=True)
        return {"imported": imported, "totalCandidates": len(candidates)}

    def _recall_stats_path(self) -> Path:
        return self.mem_dir / "recall_stats.json"

    def _read_recall_counts(self) -> dict[str, dict]:
        p = self._recall_stats_path()
        if not p.is_file():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def recall_counts_snapshot(self) -> dict:
        return self._read_recall_counts()

    def record_recall_access(self, mem_ids: list[str] | tuple[str, ...]) -> dict[str, dict]:
        from sciauto import fs_atomic

        clean_ids = [str(mid or "").strip() for mid in mem_ids if str(mid or "").strip()]
        if not clean_ids:
            return self._read_recall_counts()
        p = self._recall_stats_path()
        now_ms = int(time.time() * 1000)

        def _mut(cur: dict) -> dict:
            nxt = dict(cur) if isinstance(cur, dict) else {}
            for k in clean_ids:
                prev = nxt.get(k) if isinstance(nxt.get(k), dict) else {"count": 0, "lastMs": 0}
                nxt[k] = {"count": int(prev.get("count") or 0) + 1, "lastMs": now_ms}
            return nxt

        def _rec(dest: Path, raw: bytes) -> None:
            record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)

        with host_control_write_scope(p):
            return fs_atomic.locked_json_update(p, _mut, default_factory=dict, on_written=_rec)

    def _working_hypothesis(self, mem_id):
        current = self.get_entry(mem_id)
        if current is None:
            raise KeyError(f"未找到假设条目: {mem_id}")
        if current["review_state"] != "approved" or current["claim_type"] != "working_hypothesis":
            raise ValueError("仅可核验已批准且仍有效的工作假设")
        return current

    def _refresh_hypothesis_index(self):
        try:
            self.rebuild_markdown_views()
        except OSError as exc:
            raise OSError("核验结论已写入，记忆索引未刷新。请检查磁盘后重建索引，无需重复批准。") from exc

    def evolve_hypothesis(
        self,
        mem_id: str,
        *,
        outcome: str,
        evidence_note: str = "",
        provenance: dict | None = None,
        reviewer: str = "user",
        expected_revision: int | None = None,
        _from_agent_tool: bool = False,
        _proposal: dict | None = None,
        check_write=None,
    ) -> dict:
        """Record a human opinion, or bind a formal decision to reviewed, fresh results."""
        if _from_agent_tool:
            raise PermissionError("智能体严禁越权直接定稿假设演化状态，须提交人工复核")
        decision, note = _hypothesis_decision(outcome, evidence_note)
        cur = self._working_hypothesis(mem_id)
        if type(expected_revision) is not int or cur["revision"] != expected_revision:
            raise ValueError("缺少假设版本或版本已变化，请刷新后重新审阅")
        sources = {} if decision == "tested" else _result_sources(provenance)
        next_type = _HYPOTHESIS_TYPES[decision]
        rev_str = str(reviewer or "user")
        old_rev = cur["revision"]
        ts_ms = int(time.time() * 1000)
        new_body = cur["body"]
        if sources:
            new_body += f"\n\n[实验核验结论 · {decision}] {note}"
        with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
            checked = _checked_sources(self.root, cur["provenance"], sources, _proposal)
            prov_json = _record_hypothesis(cur, decision, note, rev_str, sources, checked, ts_ms, _proposal)
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if check_write is not None:
                    check_write()
                upd = db.execute(
                    "UPDATE memory_entries SET body=?, claim_type=?, provenance=?, reviewer=?, revision=?, updated_ms=? "
                    "WHERE id=? AND revision=? AND review_state='approved' AND claim_type='working_hypothesis'",
                    (new_body, next_type, prov_json, rev_str, old_rev + 1, ts_ms, mem_id, old_rev),
                )
                if upd.rowcount != 1:
                    raise ValueError("假设版本已变化，请刷新后重新审阅")
            record_host_db_patch(
                self.db_path, "memory_entries", mem_id,
                {2: new_body, 3: next_type, 5: prov_json, 8: rev_str, 9: old_rev + 1, 11: ts_ms},
            )
        self._refresh_hypothesis_index()
        return self.get_entry(mem_id)  # type: ignore[return-value]

    def _proposals_path(self) -> Path:
        return self.mem_dir / "hypothesis_proposals.json"

    def _reconcile_hypothesis_receipts(self, items):
        """A committed SQLite decision wins over an interrupted JSON receipt write."""
        pending = {item["proposalId"]: item for item in items if item["status"] == "pending_human_gate"}
        if not pending or not self.db_path.is_file():
            return
        with closing(self._connect()) as db:
            for key in {item["memoryId"] for item in pending.values()}:
                row = db.execute("SELECT provenance FROM memory_entries WHERE id=?", (key,)).fetchone()
                if not row:
                    continue
                prov = json.loads(row[0])
                for event in [prov.get("_hypothesis", {}), *prov.get("_hypothesisHistory", [])]:
                    target = pending.get(event.get("proposalId"))
                    if target:
                        target.update(status="approved", reviewedBy=event.get("reviewer"))

    def list_hypothesis_proposals(self, *, status: str | None = "pending_human_gate") -> list[dict]:
        p = self._proposals_path()
        if not p.is_file():
            return []
        try:
            items = _read_proposal_records(p)
        except ValueError as exc:
            if status is None:
                raise ValueError("假设提案记录损坏，已阻止覆盖，请恢复原始记录") from exc
            return []
        self._reconcile_hypothesis_receipts(items)
        return [x for x in items if status is None or x.get("status") == status]

    def _save_hypothesis_proposals(self, items):
        path = self._proposals_path()
        raw = (json.dumps(items, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _atomic_write_ctrl_file(path, raw)
        record_host_file_digest(path, hashlib.sha256(raw).hexdigest(), raw)

    def propose_hypothesis_evolution(
        self,
        mem_id: str,
        *,
        proposed_outcome: str,
        evidence_note: str,
        provenance: dict,
        proposer: str = "agent",
    ) -> dict:
        """Freeze what the reviewer will see, including the result file versions."""
        decision, note = _hypothesis_decision(proposed_outcome, evidence_note)
        with host_control_write_scope(self._proposals_path()):
            cur = self._working_hypothesis(mem_id)
            sources = {} if decision == "tested" else _result_sources(provenance)
            _, snapshot = _checked_sources(self.root, cur["provenance"], sources)
            record = {
                "memoryId": mem_id, "memoryTitle": cur["title"], "expectedRevision": cur["revision"],
                "proposedOutcome": decision, "evidenceNote": note, "proposer": str(proposer or "agent"),
                "provenance": sources or _turn_alias(provenance or {}), "resultSnapshot": snapshot,
            }
            items = self.list_hypothesis_proposals(status=None)
            for item in items:
                if item.get("status") == "pending_human_gate" and all(item.get(k) == v for k, v in record.items()):
                    return item
            record.update(proposalId="hprop_" + uuid.uuid4().hex[:16], status="pending_human_gate",
                          createdMs=int(time.time() * 1000))
            items.append(record)
            self._save_hypothesis_proposals(items)
        return record

    def _pending_hypothesis_proposal(self, proposal_id):
        items = self.list_hypothesis_proposals(status=None)
        target = next((x for x in items if x.get("proposalId") == proposal_id), None)
        if target is None or target.get("status") != "pending_human_gate":
            raise ValueError("假设提案已处理或不存在，请刷新")
        return items, target

    def approve_hypothesis_proposal(self, proposal_id: str, *, reviewer: str = "user", steering_note: str = "",
                                    check_write=None) -> dict:
        with host_control_write_scope(self._proposals_path(), self.db_path):
            items, target = self._pending_hypothesis_proposal(proposal_id)
            note = target["evidenceNote"]
            if steering_note.strip():
                note = f"{note}（人工批注：{steering_note.strip()}）"
            updated = self.evolve_hypothesis(
                target["memoryId"], outcome=target["proposedOutcome"], evidence_note=note,
                provenance=target["provenance"], reviewer=reviewer,
                expected_revision=target.get("expectedRevision"), _proposal=target, check_write=check_write,
            )
            target.update(status="approved", reviewedBy=reviewer)
            try:
                self._save_hypothesis_proposals(items)
            except OSError as exc:
                raise OSError("核验结论已写入，提案回执未保存。请刷新核对状态，无需重复批准。") from exc
        return updated

    def reject_hypothesis_proposal(self, proposal_id: str, *, reviewer: str = "user", reason: str = "",
                                   check_write=None) -> dict:
        with host_control_write_scope(self._proposals_path()):
            items, target = self._pending_hypothesis_proposal(proposal_id)
            target.update(status="rejected", reviewedBy=reviewer, rejectReason=str(reason or "")[:300])
            if check_write is not None:
                check_write()
            self._save_hypothesis_proposals(items)
        return target

    def audit_doc_rot(self) -> dict:
        """`Dreaming` stale-reference audit across `AGENTS.md`, `Process.md`, `docs/*.md`, and approved memories."""
        doc_candidates = [self.root / "AGENTS.md", self.root / "SCIAuto.md", self.root / "Process.md"]
        docs_dir = self.root / "docs"
        if docs_dir.is_dir() and not is_reparse_or_link(docs_dir):
            doc_candidates.extend(sorted(docs_dir.glob("*.md")))

        ref_pat = re.compile(r"`([A-Za-z0-9_./\\-]+\.(?:py|js|mjs|ts|tsx|md|csv|tsv|json|tex|typ|yaml|yml|sh|r|R|ipynb))(?::L?\d+(?:-L?\d+)?)?`")
        stale_doc_refs: list[dict] = []
        checked_docs: list[str] = []

        for doc_p in doc_candidates:
            if not doc_p.is_file() or is_reparse_or_link(doc_p):
                continue
            rel_doc = doc_p.relative_to(self.root).as_posix()
            checked_docs.append(rel_doc)
            try:
                txt = doc_p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            seen_in_doc: set[str] = set()
            for m in ref_pat.finditer(txt):
                raw_ref = m.group(1).strip().replace("\\", "/").lstrip("/")
                if not raw_ref or raw_ref in seen_in_doc or ".." in raw_ref.split("/"):
                    continue
                if raw_ref.startswith(("topics/", "http://", "https://")):
                    continue
                seen_in_doc.add(raw_ref)
                target = (self.root / raw_ref).resolve()
                if self.root not in target.parents or not target.exists():
                    stale_doc_refs.append({"doc": rel_doc, "ref": raw_ref, "reason": "referenced_file_missing"})

        drifted_mem_ids = self.refresh_provenance_validity()
        # Semantic contradiction check: flag project docs still asserting falsified `negative_result` hypotheses without negation/falsified marker
        neg_entries = [e for e in self.list_entries(review_state="approved", auto_refresh=False) if e.get("claim_type") == "negative_result"]
        semantic_conflicts: list[dict] = []
        neg_markers = ("falsified", "rejected", "invalid", "failed", "diverged", "已证伪", "已否定", "不成立", "失败", "阴性")
        for doc_p in doc_candidates:
            if not doc_p.is_file() or is_reparse_or_link(doc_p):
                continue
            rel_doc = doc_p.relative_to(self.root).as_posix()
            txt = doc_p.read_text(encoding="utf-8", errors="replace")
            low_txt = txt.casefold()
            for neg in neg_entries:
                title = str(neg.get("title") or "").strip()
                if len(title) >= 6 and title.casefold() in low_txt:
                    if not any(m in low_txt for m in neg_markers):
                        semantic_conflicts.append(
                            {
                                "doc": rel_doc,
                                "memoryId": neg["id"],
                                "hypothesisTitle": title,
                                "reason": "contradicts_falsified_hypothesis",
                            }
                        )
        return {
            "ok": True,
            "checkedDocs": checked_docs,
            "staleDocRefs": stale_doc_refs,
            "staleMemoryIds": drifted_mem_ids,
            "semanticConflicts": semantic_conflicts,
        }

    def sync_from_markdown(self) -> dict:
        r"""Bi-directional human-authoritative `.md` -> SQLite sync (`ai-memory` Markdown-truth principle):
        Detects direct user edits inside `.sciauto/memory/topics/*.md` (`## Title (\`mem_...\`)`) and updates SQLite.
        """
        updated_ids: list[str] = []
        if not self.topics_dir.is_dir():
            return {"ok": True, "updated": 0, "updatedIds": []}
        sec_re = re.compile(r"(?m)^##\s+(.+?)\s+\(`(mem_[A-Za-z0-9_]+)`\)\s*$")
        ts_ms = int(time.time() * 1000)
        for md_file in sorted(self.topics_dir.glob("*.md")):
            if is_reparse_or_link(md_file):
                continue
            raw_md = md_file.read_text(encoding="utf-8", errors="replace")
            matches = list(sec_re.finditer(raw_md))
            for idx, m in enumerate(matches):
                title_md = m.group(1).strip()[:160]
                mid = m.group(2).strip()
                seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_md)
                chunk = raw_md[m.end() : seg_end].strip()
                body_lines = [ln for ln in chunk.splitlines() if not ln.lstrip().startswith("- 出处溯源：")]
                body_md = "\n".join(body_lines).strip()[:4000]
                if not body_md:
                    continue
                cur = self.get_entry(mid)
                if cur is None or cur.get("review_state") != "approved":
                    continue
                if cur["title"] != title_md or cur["body"].strip() != body_md:
                    old_rev = int(cur["revision"])
                    with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
                        with closing(self._connect()) as db, db:
                            upd = db.execute(
                                "UPDATE memory_entries SET title=?, body=?, reviewer='human_md_sync', revision=?, updated_ms=? WHERE id=? AND revision=?",
                                (title_md, body_md, old_rev + 1, ts_ms, mid, old_rev),
                            )
                            if upd.rowcount == 1:
                                record_host_db_patch(
                                    self.db_path,
                                    "memory_entries",
                                    mid,
                                    {1: title_md, 2: body_md, 8: "human_md_sync", 9: old_rev + 1, 11: ts_ms},
                                )
                                updated_ids.append(mid)
        if updated_ids:
            self.rebuild_markdown_views(_skip_refresh=True)
        return {"ok": True, "updated": len(updated_ids), "updatedIds": updated_ids}

    def search(self, query: str, *, only_approved: bool = True, limit: int = 8, record_access: bool = True) -> list[dict]:
        """4-Way Reciprocal Rank Fusion (`RRF`) + Causal Polarity Reranker (`memory_rank`):
        Fuses (1) BM25 Lexical, (2) Character-Trigram Dense Cosine, (3) Entity/Causal Stance (`soft_rerank_passages`),
        and (4) Temporal Recency + Recall Frequency.
        """
        from . import memory_rank

        q_str = str(query or "").strip()
        if not q_str:
            return []
        if only_approved:
            self.refresh_provenance_validity()
        q_toks = _tokenize(q_str)
        pool = self.list_entries(review_state="approved" if only_approved else None)
        if not pool:
            return []

        def _trigram_vec(s: str) -> dict[str, float]:
            clean = re.sub(r"\s+", " ", s.casefold()).strip()
            grams: dict[str, float] = {}
            for i in range(max(1, len(clean) - 2)):
                g = clean[i : i + 3]
                grams[g] = grams.get(g, 0.0) + 1.0
            norm_v = math.sqrt(sum(v * v for v in grams.values())) or 1.0
            return {k: v / norm_v for k, v in grams.items()}

        q_vec = _trigram_vec(q_str)
        recall_counts = self._read_recall_counts()
        full_texts = [f"{it['title']} {it['body']}" for it in pool]
        matches = []
        lexical_documents = []
        df = dict.fromkeys(q_toks, 0)
        for text, item in zip(full_texts, pool):
            tokens = _token_seq(f"{text} {item['claim_type']}")
            matched = q_toks & set(tokens)
            matches.append(matched or ())
            for term in matched:
                df[term] += 1
            lexical_documents.append(" ".join(tokens))
        fts = _fts5_bm25(q_str, lexical_documents, True)
        del lexical_documents
        idf = {term: math.log(1.0 + (len(pool) - count + 0.5) / (count + 0.5)) for term, count in df.items()}
        phrase = q_str.casefold()
        # FTS5 Okapi BM25 (tf + length normalisation) drives the lexical *rank* in the fusion; the IDF-overlap sum
        # stays the score magnitude so memories that match the same terms are not separated by length alone.
        lexical_backend = "fts5_bm25_rank" if fts is not None else "python_idf"
        dense_vals = _dense_cosines(q_str, full_texts)
        dense_backend = "onnx" if dense_vals is not None else "trigram"

        bm25_scores = []
        dense_scores = []
        causal_scores = []
        temporal_scores = []

        for idx, (it, matched) in enumerate(zip(pool, matches)):
            mid = it["id"]
            full_txt = full_texts[idx]
            bm25 = sum(idf[t] for t in matched)
            if phrase in full_txt.casefold():
                bm25 += 2.5
            if dense_vals is not None:
                cos = dense_vals[idx]
            else:
                d_vec = _trigram_vec(full_txt)
                cos = sum(qv * d_vec.get(gk, 0.0) for gk, qv in q_vec.items())
            reranked = memory_rank.soft_rerank_passages({"heading": it["title"], "body": it["body"]}, q_str)
            c_score = reranked[0]["score"] if reranked else 0.0
            acc_n = int((recall_counts.get(mid) or {}).get("count") or 0)
            t_score = float(it.get("updated_ms") or 0) * 1e-12 + 0.35 * math.log1p(acc_n)

            bm25_scores.append(bm25)
            dense_scores.append(cos)
            causal_scores.append(c_score)
            temporal_scores.append(t_score)

        def _ranks(scores):
            ranks = [0] * len(scores)
            for rank, index in enumerate(sorted(range(len(scores)), key=scores.__getitem__, reverse=True), 1):
                ranks[index] = rank
            return ranks

        r_bm25 = _ranks(fts if fts is not None else bm25_scores)
        r_dense = _ranks(dense_scores)
        r_causal = _ranks(causal_scores)
        r_temp = _ranks(temporal_scores)
        rrf_k = 60.0

        scored = []
        for idx, it in enumerate(pool):
            mid = it["id"]
            if bm25_scores[idx] <= 0.0 and dense_scores[idx] < (0.35 if dense_backend == "onnx" else 0.08):
                continue
            rrf = (
                1.0 / (rrf_k + r_bm25[idx])
                + 1.0 / (rrf_k + r_dense[idx])
                + 1.0 / (rrf_k + r_causal[idx])
                + 0.5 / (rrf_k + r_temp[idx])
            )
            neg_boost = 0.25 if it["claim_type"] == "negative_result" else 0.0
            acc_n = int((recall_counts.get(mid) or {}).get("count") or 0)
            # Access weighting: frequently recalled memories win among near-equal matches.
            total_score = round(bm25_scores[idx] + 10.0 * rrf + neg_boost + 0.15 * math.log1p(acc_n), 4)
            scored.append(
                {
                    **it,
                    "score": total_score,
                    "rrfScore": round(rrf, 6),
                    "recallCount": acc_n,
                    "source": f"memory_fabric:{it['claim_type']}",
                    "lexicalBackend": lexical_backend,
                    "denseBackend": dense_backend,
                }
            )

        scored.sort(key=lambda x: (x["score"], x["rrfScore"]), reverse=True)
        top = scored[: max(1, min(int(limit or 8), 32))]
        if record_access and top:
            try:
                self.record_recall_access([r["id"] for r in top[:3]])
            except (sqlite3.Error, OSError):
                pass
        return top
