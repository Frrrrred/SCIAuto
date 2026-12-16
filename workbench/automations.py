"""Pure-MIT Scheduled Research Automations Engine (`workbench/automations.py`).

Persists recurring and on-demand scientific checks in `<library.root>/.sciauto-control/automations.sqlite3`,
executes real local checks (`Run Now` or in-process server-lifecycle scheduler with zero orphan daemons),
writes verifiable Markdown/JSON run receipts, and posts actionable alerts to Attention Inbox.
"""
from __future__ import annotations

from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from uuid import uuid4
from weakref import WeakValueDictionary

from . import academic_closures, citation_audit, dag_executor, memory_fabric, process_monitor
from .event_log import is_reparse_or_link, open_guarded_sqlite

_DB_LOCKS = WeakValueDictionary()
_DB_LOCKS_GUARD = threading.Lock()
_IN_FLIGHT_RULE_IDS: set[str] = set()
_IN_FLIGHT_GUARD = threading.Lock()
# A running thread owns its scheduler. A stopped scheduler must not retain the library.
_SCHEDULERS = WeakValueDictionary()
_SCHEDULERS_GUARD = threading.Lock()

_MANUSCRIPT_SCAN_LIMIT = 12

AUTOMATION_TEMPLATES: tuple[dict, ...] = (
    {
        "id": "literature_watch",
        "title": "前沿文献定时追踪",
        "description": "定期检索 OpenAlex / arXiv 公开文献索引，生成课题增量论文简报并投递收件箱。",
        "defaultIntervalMinutes": 720,
        "paramSchema": {"query": "检索关键词（如 4D-STEM ptychography）"},
    },
    {
        "id": "environment_doctor",
        "title": "环境与可复现性健康巡检",
        "description": "检测 Python、编译器、后台进程池、零付费 API 计数与工程记忆文档保鲜状态。",
        "defaultIntervalMinutes": 240,
        "paramSchema": {},
    },
    {
        "id": "manuscript_citation_check",
        "title": "手稿引文与学术表达巡检",
        "description": "交叉核验工程内 .tex / .typ / .md 文稿引文键与 .bib 文献库完备性，并扫描学术表达规范。",
        "defaultIntervalMinutes": 60,
        "paramSchema": {"manuscriptPath": f"主文稿相对路径（留空最多扫描 {_MANUSCRIPT_SCAN_LIMIT} 份文稿）"},
    },
    {
        "id": "cluster_experiment_watch",
        "title": "实验工作流巡检",
        "description": "巡检当前工程活跃 DAG 波次、人工门禁断点与复现产物校验清单状态。",
        "defaultIntervalMinutes": 30,
        "paramSchema": {},
    },
    {
        "id": "custom_research_patrol",
        "title": "自定义科研规则巡检",
        "description": "按自定义文件通配符、禁用异常模式（如 NaN/TODO）与必含复现标记定期断言工程产物质量。",
        "defaultIntervalMinutes": 60,
        "paramSchema": {
            "targetGlob": "目标路径通配符（如 results/*.json 或 paper/*.tex）",
            "forbidPattern": "禁止命中正则（如 NaN|Infinity|TODO）",
            "mustContain": "必须包含文本或正则（如 random_seed）",
        },
    },
)

_TEMPLATE_BY_ID = {t["id"]: t for t in AUTOMATION_TEMPLATES}


def _lock_for(db_path: Path) -> threading.RLock:
    key = str(db_path.resolve())
    with _DB_LOCKS_GUARD:
        lock = _DB_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _DB_LOCKS[key] = lock
        return lock


def _db_path_for(library) -> Path:
    ctrl_dir = Path(library.root) / ".sciauto-control"
    ctrl_dir.mkdir(parents=True, exist_ok=True)
    return ctrl_dir / "automations.sqlite3"


def _connect_db(db_path: Path) -> sqlite3.Connection:
    conn = open_guarded_sqlite(db_path, timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS automations (
            id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            title TEXT NOT NULL,
            template TEXT NOT NULL,
            schedule_kind TEXT NOT NULL,
            interval_minutes INTEGER NOT NULL,
            params_json TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            next_run_at REAL,
            last_run_at REAL,
            last_status TEXT DEFAULT '',
            last_summary TEXT DEFAULT '',
            run_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS automation_runs (
            id TEXT PRIMARY KEY,
            automation_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            title TEXT NOT NULL,
            template TEXT NOT NULL,
            started_at REAL NOT NULL,
            finished_at REAL NOT NULL,
            duration_ms INTEGER NOT NULL,
            status TEXT NOT NULL,
            summary TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            artifact_path TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS automation_alerts (
            id TEXT PRIMARY KEY,
            automation_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            severity TEXT NOT NULL,
            title TEXT NOT NULL,
            summary TEXT NOT NULL,
            artifact_path TEXT NOT NULL,
            created_at REAL NOT NULL,
            resolved_at REAL
        )
        """
    )
    return conn


def _schedule_label(kind: str, interval_minutes: int) -> str:
    if kind == "manual":
        return "仅手动运行"
    if kind == "daily" or interval_minutes >= 1440:
        days = max(1, round(interval_minutes / 1440))
        return "每日定时" if days == 1 else f"每 {days} 天"
    if interval_minutes >= 60 and interval_minutes % 60 == 0:
        return f"每 {interval_minutes // 60} 小时"
    return f"每 {interval_minutes} 分钟"


def _row_to_automation(row: sqlite3.Row) -> dict:
    try:
        params = json.loads(row["params_json"] or "{}")
    except Exception:
        params = {}
    interval = int(row["interval_minutes"] or 60)
    kind = str(row["schedule_kind"] or "interval")
    return {
        "id": row["id"],
        "projectId": row["project_id"],
        "title": row["title"],
        "template": row["template"],
        "templateTitle": _TEMPLATE_BY_ID.get(row["template"], {}).get("title", row["template"]),
        "scheduleKind": kind,
        "intervalMinutes": interval,
        "scheduleLabel": _schedule_label(kind, interval),
        "params": params if isinstance(params, dict) else {},
        "enabled": bool(row["enabled"]),
        "createdAt": float(row["created_at"]),
        "updatedAt": float(row["updated_at"]),
        "nextRunAt": float(row["next_run_at"]) if row["next_run_at"] is not None else None,
        "lastRunAt": float(row["last_run_at"]) if row["last_run_at"] is not None else None,
        "lastStatus": row["last_status"] or "",
        "lastSummary": row["last_summary"] or "",
        "runCount": int(row["run_count"] or 0),
    }


def _row_to_run(row: sqlite3.Row) -> dict:
    try:
        metrics = json.loads(row["metrics_json"] or "{}")
    except Exception:
        metrics = {}
    return {
        "id": row["id"],
        "automationId": row["automation_id"],
        "projectId": row["project_id"],
        "title": row["title"],
        "template": row["template"],
        "startedAt": float(row["started_at"]),
        "finishedAt": float(row["finished_at"]),
        "durationMs": int(row["duration_ms"]),
        "status": row["status"],
        "summary": row["summary"],
        "metrics": metrics if isinstance(metrics, dict) else {},
        "artifactPath": row["artifact_path"] or "",
    }


def _resolve_project_workspace(library, project_id: str) -> tuple[str, Path | None]:
    if not project_id:
        projs = library.projects()
        if projs:
            project_id = projs[0]["id"]
            return project_id, Path(projs[0]["workdir"])
        return "", None
    for p in library.projects():
        if p["id"] == project_id:
            return project_id, Path(p["workdir"])
    try:
        return project_id, Path(library.project_path(project_id))
    except Exception:
        return project_id, None


def _require_project_write_lease(library, project_id: str = "") -> tuple[str, Path | None]:
    resolved_pid, ws = _resolve_project_workspace(library, project_id)
    selected_fn = getattr(library, "selected", None)
    if callable(selected_fn):
        home_key_fn = getattr(library, "_home_target_key", None)
        target_key = home_key_fn(resolved_pid or project_id) if callable(home_key_fn) else (resolved_pid or "default")
        with selected_fn(target_key) as (project, lease, _jobs):
            project.check(lease, "write")
            return project.id, project.path
    return resolved_pid, ws


def _has_reparse_between(ws_root: Path, candidate: Path) -> bool:
    if candidate.is_symlink() or is_reparse_or_link(candidate):
        return True
    try:
        rel_parts = candidate.relative_to(ws_root).parts
    except ValueError:
        return True
    cur = ws_root
    for part in rel_parts:
        cur = cur / part
        if cur.is_symlink() or is_reparse_or_link(cur):
            return True
    return False


def _default_openalex_fetcher(query: str) -> list[dict]:
    clean_q = str(query or "scientific automation").strip()[:160]
    url = "https://api.openalex.org/works?" + urllib.parse.urlencode({"search": clean_q, "per-page": "5"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={"User-Agent": "SCIAuto-ResearchWorkbench/1.0 (mailto:local@sciauto.org)"})
    try:
        with opener.open(req, timeout=4.5) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        out = []
        for item in (payload.get("results") or [])[:5]:
            out.append(
                {
                    "title": str(item.get("display_name") or item.get("title") or "未命名文献"),
                    "year": item.get("publication_year") or "",
                    "doi": str(item.get("doi") or ""),
                    "source": "OpenAlex",
                }
            )
        return out
    except Exception:
        return []


def _parse_workspace_bib_entries(ws: Path) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    ws_real = ws.resolve()
    bib_files = sorted(
        p
        for p in ws.rglob("*.bib")
        if ".sciauto" not in p.parts
        and not _has_reparse_between(ws, p)
        and p.resolve().is_relative_to(ws_real)
    )
    entry_head_re = re.compile(r"@(\w+)\s*\{\s*([^,\s}]+)\s*,", re.M)
    field_re = re.compile(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d{4}))", re.S)
    for bf in bib_files:
        try:
            txt = bf.read_text(encoding="utf-8", errors="replace")
            rel_bib = bf.relative_to(ws).as_posix()
        except (OSError, ValueError):
            continue
        matches = list(entry_head_re.finditer(txt))
        for idx, m in enumerate(matches):
            etype = m.group(1).strip().lower()
            key = m.group(2).strip()
            if etype in ("comment", "preamble", "string") or not key:
                continue
            end_pos = matches[idx + 1].start() if idx + 1 < len(matches) else len(txt)
            chunk = txt[m.end() : end_pos]
            fields: dict[str, str] = {}
            for fm in field_re.finditer(chunk):
                fname = fm.group(1).strip().lower()
                fval = fm.group(2) if fm.group(2) is not None else (fm.group(3) if fm.group(3) is not None else fm.group(4))
                fields[fname] = re.sub(r"\s+", " ", str(fval or "").replace("{", "").replace("}", "")).strip()
            raw_doi = fields.get("doi", "")
            clean_doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", raw_doi, flags=re.I).strip()
            year_m = re.search(r"\b(18|19|20)\d{2}\b", fields.get("year", "") or fields.get("date", ""))
            entries[key] = {
                "key": key,
                "entryType": etype,
                "title": fields.get("title", ""),
                "year": int(year_m.group(0)) if year_m else None,
                "doi": clean_doi,
                "author": fields.get("author", ""),
                "bibFile": rel_bib,
            }
    return entries


def _default_citation_metadata_resolver(entry: dict, *, cache_dict: dict | None = None, timeout_sec: float = 2.8) -> dict | None:
    doi = citation_audit.doi(entry.get("doi"))
    title = str(entry.get("title") or "").strip()
    cache_key = f"doi:{doi.lower()}" if doi else (f"title:{title.lower()}" if len(title) >= 10 else "")
    if not cache_key:
        return None
    # Old cache entries copied the requested DOI without checking the returned DOI.
    cache_key = f"v{citation_audit.AUDIT_VERSION}:" + cache_key
    if isinstance(cache_dict, dict) and cache_key in cache_dict:
        cached = cache_dict[cache_key]
        return cached if isinstance(cached, dict) else None

    opener = urllib.request.build_opener()
    result: dict | None = None
    if doi:
        url = f"https://api.openalex.org/works/https://doi.org/{urllib.parse.quote(doi, safe='/')}"
        req = urllib.request.Request(url, headers={"User-Agent": "SCIAuto/1.0 (Academic Citation Verifier)"})
        try:
            with opener.open(req, timeout=timeout_sec) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            result = {
                "found": True,
                "title": str(payload.get("display_name") or payload.get("title") or ""),
                "year": payload.get("publication_year"),
                "doi": str(payload.get("doi") or ""),
                "source": "OpenAlex",
            }
        except urllib.error.HTTPError as http_err:
            http_err.close()
            if http_err.code == 404:
                result = {"found": False, "notFound": True, "source": "OpenAlex", "reason": f"OpenAlex 未收录 DOI {doi}（404），尚未核实"}
        except Exception:
            result = None
    elif len(title) >= 12:
        q = urllib.parse.quote(title[:160])
        url = f"https://api.openalex.org/works?search={q}&per-page=1"
        req = urllib.request.Request(url, headers={"User-Agent": "SCIAuto/1.0 (Academic Citation Verifier)"})
        try:
            with opener.open(req, timeout=timeout_sec) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            top = (payload.get("results") or [None])[0]
            if isinstance(top, dict):
                top_title = str(top.get("display_name") or top.get("title") or "")
                if top_title and citation_audit.norm(title) == citation_audit.norm(top_title):
                    result = {
                        "found": True,
                        "title": top_title,
                        "year": top.get("publication_year"),
                        "doi": str(top.get("doi") or ""),
                        "source": "OpenAlex",
                    }
        except Exception:
            result = None

    if isinstance(cache_dict, dict) and result and result.get("found"):
        cache_dict[cache_key] = result
    return result


def _classify_single_citation(key: str, local_entry: dict | None, ext_meta: dict | None) -> tuple[str, str]:
    if local_entry is None:
        return "missing_key", "工程 .bib 文献库中缺失该引文键"
    if not isinstance(ext_meta, dict):
        return "local_bib_only", f"仅匹配本地 {local_entry.get('bibFile') or '.bib'}（尚未完成外部权威元数据核验）"
    if ext_meta.get("notFound"):
        return "local_bib_only", str(ext_meta.get("reason") or "外部库未返回该 DOI，尚未核实")
    if not ext_meta.get("found"):
        return "local_bib_only", f"仅匹配本地 {local_entry.get('bibFile') or '.bib'}（外部元数据暂未核实）"

    conflicts = citation_audit.identity_conflicts(local_entry, ext_meta)
    if conflicts:
        labels = {"doi": "DOI", "title": "题名", "year": "年份"}
        return "metadata_conflict", "；".join(
            f"{labels[field]}不符（外部记录：{str(ext_meta[field])[:80]}）" for field in conflicts
        )
    if not all(citation_audit.norm(row.get("title")) and citation_audit.publication_years(row.get("year"))
               for row in (local_entry, ext_meta)):
        return "local_bib_only", "题名或年份缺失或无效，尚未核实"
    if local_entry.get("doi") and not citation_audit.doi(ext_meta.get("doi")):
        return "local_bib_only", "外部记录缺少 DOI，尚未核实"
    src_lbl = ext_meta.get("source") or "外部权威库"
    return "external_verified", f"已通过 {src_lbl} 核实题名与年份"


def _resolve_safe_workspace_path(ws: Path, rel_path: str, *, must_exist_file: bool = True) -> Path | None:
    clean = str(rel_path or "").strip().replace("\\", "/")
    if not clean or clean.startswith("/") or ":" in clean or ".." in clean.split("/"):
        return None
    if is_reparse_or_link(ws):
        return None
    ws_real = ws.resolve()
    cur = ws
    for part in clean.split("/"):
        if not part or part in (".", ".."):
            return None
        cur = cur / part
        if cur.exists() or cur.is_symlink() or is_reparse_or_link(cur):
            if cur.is_symlink() or is_reparse_or_link(cur):
                return None
    try:
        resolved = cur.resolve()
        if not resolved.is_relative_to(ws_real) or is_reparse_or_link(resolved):
            return None
    except (OSError, ValueError):
        return None
    if must_exist_file and not resolved.is_file():
        return None
    return resolved


def _resolve_safe_rel_path(ws: Path, rel_path: str) -> Path | None:
    return _resolve_safe_workspace_path(ws, rel_path, must_exist_file=True)


def _automation_project(requested: str, owner: str) -> str:
    if requested and owner and requested != owner:
        raise PermissionError("自动化所属工程与请求工程不符，请刷新后重试")
    return owner or requested


def _boolean(data: dict, key: str, default: bool) -> bool:
    value = data.get(key, default)
    if type(value) is not bool:
        raise ValueError(f"{key} 必须是 JSON 布尔值")
    return value


def _rule_settings(payload, *, interval, title, kind="interval", enabled=True, params=None):
    title = payload.get("title", title)
    if not isinstance(title, str):
        raise ValueError("title 必须是字符串")
    kind = payload.get("scheduleKind", kind)
    if not isinstance(kind, str) or kind.strip() not in ("interval", "daily", "manual"):
        raise ValueError("scheduleKind 必须是 interval、daily 或 manual")
    kind = kind.strip()
    minimum = 1440 if kind == "daily" else 5
    interval = payload.get("intervalMinutes", max(minimum, interval))
    if type(interval) is not int or not minimum <= interval <= 10080:
        raise ValueError(f"intervalMinutes 必须是 {minimum} 至 10080 之间的整数")
    params = payload.get("params", params if params is not None else {})
    if not isinstance(params, dict):
        raise ValueError("params 必须是 JSON 对象")
    if "onlineVerify" in payload:
        raise ValueError("请在 params 中设置 onlineVerify")
    _boolean(params, "onlineVerify", True)
    return title.strip()[:120], kind, interval, _boolean(payload, "enabled", enabled), params


def _validate_automation_params(ws: Path | None, tpl_id: str, params: dict) -> None:
    for name in _TEMPLATE_BY_ID[tpl_id]["paramSchema"]:
        if name in params and not isinstance(params[name], str):
            raise ValueError(f"{name} 必须是字符串")
    if tpl_id == "manuscript_citation_check":
        rel_ms = str(params.get("manuscriptPath") or "").strip()
        if rel_ms:
            clean = rel_ms.replace("\\", "/")
            if clean.startswith("/") or ":" in clean or ".." in clean.split("/"):
                raise PermissionError(f"文稿路径越出工程工作区边界: {rel_ms}")
            if ws is not None and ws.is_dir():
                safe_target = _resolve_safe_workspace_path(ws, rel_ms, must_exist_file=False)
                if safe_target is None:
                    raise PermissionError(f"文稿路径包含重解析点/符号链接或越出工程边界: {rel_ms}")
    elif tpl_id == "custom_research_patrol":
        raw_glob = str(params.get("targetGlob") or "*.tex").strip().replace("\\", "/")
        if not raw_glob or raw_glob.startswith("/") or ":" in raw_glob or ".." in raw_glob.split("/"):
            raise PermissionError(f"自定义巡检路径通配符越出工作区边界: {raw_glob}")
        if ws is not None and ws.is_dir():
            cur = ws
            for part in raw_glob.split("/"):
                if any(ch in part for ch in ("*", "?", "[")):
                    break
                cur = cur / part
                if cur.is_symlink() or is_reparse_or_link(cur):
                    raise PermissionError(f"自定义巡检路径包含符号链接或重解析点: {raw_glob}")


def _gateway_cost_line(today):
    unknown = today.get("unknownCostRequests") or 0
    cost = today.get("costUsd")
    if cost is None or (unknown and not cost and unknown >= (today.get("requests") or 0)):
        return f"- 模型网关今日费用未知（{unknown} 次）" if unknown else "- 模型网关今日费用未知"
    value = f"${float(cost):.9f}".rstrip("0").rstrip(".")
    details = ["含估算"] if today.get("estimatedCostRequests") else []
    if unknown:
        details.append(f"{unknown} 次费用未知")
    return " · ".join([f"- 模型网关今日费用小计 {value}", *details])


def _execute_template(
    library,
    rule: dict,
    run_id: str,
    *,
    literature_fetcher=None,
    citation_metadata_resolver=None,
) -> tuple[str, str, dict, str]:
    tpl = rule["template"]
    params = rule.get("params") or {}
    pid, ws = _resolve_project_workspace(library, rule.get("projectId") or "")
    artifact_rel = ""

    def _write_receipt_md(filename: str, md_body: str) -> str:
        target_base = ws if (ws and ws.is_dir()) else (Path(library.root) / ".sciauto-control")
        out_dir = target_base / ".sciauto" / "automations"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / filename
        out_file.write_text(md_body, encoding="utf-8")
        if ws and ws.is_dir():
            return out_file.relative_to(ws).as_posix()
        return out_file.name

    if tpl == "manuscript_citation_check":
        if not ws or not ws.is_dir():
            return "error", "未找到关联科研工程目录，无法扫描文稿引文。", {"missingCitations": []}, ""
        bib_entries = _parse_workspace_bib_entries(ws)
        bib_keys = set(bib_entries.keys())

        rel_ms = str(params.get("manuscriptPath") or "").strip()
        safe_ms = _resolve_safe_rel_path(ws, rel_ms) if rel_ms else None
        if rel_ms and safe_ms is None:
            raise PermissionError(f"文稿路径无效或越出工程工作区边界: {rel_ms}")
        if safe_ms is not None:
            ms_files = [safe_ms]
        else:
            ws_real = ws.resolve()
            ms_files = sorted(
                p
                for ext in ("*.tex", "*.typ", "*.md")
                for p in ws.rglob(ext)
                if ".sciauto" not in p.parts
                and not _has_reparse_between(ws, p)
                and p.resolve().is_relative_to(ws_real)
                and p.name not in ("AGENTS.md", "Process.md", "HANDOFF.md")
            )
        candidate_count = len(ms_files)
        ms_files = ms_files[:_MANUSCRIPT_SCAN_LIMIT]

        cited_keys: set[str] = set()
        prose_violations = 0
        scanned_names: list[str] = []
        for mf in ms_files:
            scanned_names.append(mf.relative_to(ws.resolve()).as_posix() if mf.is_absolute() else mf.relative_to(ws).as_posix())
            txt = mf.read_text(encoding="utf-8", errors="replace")
            cited_keys.update(academic_closures._extract_citation_keys_from_snippet(txt, file_path=mf.name))
            audit = academic_closures.audit_academic_prose(txt)
            prose_violations += sum(int(v) for v in (audit.get("counts") or {}).values())

        cache_file = ws / ".sciauto" / "automations" / "citation_metadata_cache.json"
        cache_dict: dict = {}
        if cache_file.is_file():
            try:
                cache_dict = json.loads(cache_file.read_text(encoding="utf-8"))
            except Exception:
                cache_dict = {}

        online_verify = _boolean(params, "onlineVerify", True)
        tiers: dict[str, list[str]] = {
            "external_verified": [],
            "local_bib_only": [],
            "metadata_conflict": [],
            "missing_key": [],
        }
        details: list[dict] = []
        for ck in sorted(cited_keys):
            loc_ent = bib_entries.get(ck)
            ext_meta = None
            if online_verify and loc_ent is not None:
                if callable(citation_metadata_resolver):
                    ext_meta = citation_metadata_resolver(loc_ent)
                else:
                    ext_meta = _default_citation_metadata_resolver(loc_ent, cache_dict=cache_dict)
            tier, note = _classify_single_citation(ck, loc_ent, ext_meta)
            tiers[tier].append(ck)
            details.append(
                {
                    "key": ck,
                    "tier": tier,
                    "title": (loc_ent or {}).get("title", ""),
                    "year": (loc_ent or {}).get("year"),
                    "doi": (loc_ent or {}).get("doi", ""),
                    "note": note,
                }
            )

        if cache_dict:
            try:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(json.dumps(cache_dict, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass

        missing = tiers["missing_key"]
        conflicts = tiers["metadata_conflict"]
        ext_verified = tiers["external_verified"]
        local_only = tiers["local_bib_only"]
        partial = candidate_count > len(ms_files)
        status = "attention" if (missing or conflicts or not ms_files or partial or (online_verify and local_only)) else "ok"
        if not ms_files:
            summary = "工程内尚未检出待核验的 .tex / .typ / .md 手稿文件。"
        elif not cited_keys:
            summary = f"扫描 {len(ms_files)} 份文稿，正文尚未包含待核验的引文标签（本地 BibTeX 库 {len(bib_keys)} 条）。"
        else:
            summary = (
                f"核查 {len(cited_keys)} 个引文键，已核对题名与年份 {len(ext_verified)} 条 · "
                f"仅本地匹配（未外核） {len(local_only)} 条 · 元数据冲突 {len(conflicts)} 条 · 缺失键 {len(missing)} 条"
            )
        coverage = f"已扫描 {len(ms_files)}/{candidate_count} 份文稿"
        if partial:
            summary = f"{coverage}，其余文稿尚未检查。{summary}"

        tier_labels = {
            "external_verified": "已核对题名与年份",
            "local_bib_only": "仅本地匹配·未外核",
            "metadata_conflict": "元数据冲突存疑",
            "missing_key": "缺失引文键",
        }
        table_rows = [
            "| 引文键 | 核验层级 | 本地题名 / 年份 | 审计结论 |",
            "| --- | --- | --- | --- |",
        ]
        for row in details:
            t_col = f"{row['title'][:42] or '—'} ({row['year'] or '—'})"
            table_rows.append(f"| `{row['key']}` | {tier_labels.get(row['tier'], row['tier'])} | {t_col} | {row['note']} |")

        md_report = "\n".join(
            [
                f"# 手稿引文四层透明核验与表达巡检回执 ({run_id})",
                f"- {coverage}：{', '.join(scanned_names) or '无'}",
                f"- 本地 BibTeX 总条目：{len(bib_keys)} · 正文引用总键数：{len(cited_keys)}",
                f"- **已核对外部题名与年份**：{len(ext_verified)} 条（{', '.join(ext_verified) or '无'}）",
                f"- **仅本地 BibTeX 键匹配（尚未完成外部权威核验）**：{len(local_only)} 条（{', '.join(local_only) or '无'}）",
                f"- **外部元数据冲突存疑**：{len(conflicts)} 条（{', '.join(conflicts) or '无'}）",
                f"- **缺失引用键**：{len(missing)} 条（{', '.join(missing) or '无'}）",
                f"- 表达规范提示数：{prose_violations}",
                "",
                "## 逐条引文覆盖度核查明细",
                *table_rows,
            ]
        )
        artifact_rel = _write_receipt_md(f"{run_id}-citation-check.md", md_report)
        metrics = {
            "citationAuditVersion": citation_audit.AUDIT_VERSION,
            "manuscriptCount": len(ms_files),
            "candidateManuscriptCount": candidate_count,
            "scanTruncated": partial,
            "bibEntryCount": len(bib_keys),
            "citedKeyCount": len(cited_keys),
            "missingCitations": missing,
            "citationTiers": tiers,
            "citationDetails": details,
            "proseViolationCount": prose_violations,
        }
        return status, summary, metrics, artifact_rel

    if tpl == "literature_watch":
        query = str(params.get("query") or rule["title"] or "scientific computing").strip()
        fetcher = literature_fetcher or _default_openalex_fetcher
        papers = list(fetcher(query) or [])
        local_bib_count = 0
        if ws and ws.is_dir():
            ws_real = ws.resolve()
            for bf in ws.rglob("*.bib"):
                if ".sciauto" not in bf.parts and not _has_reparse_between(ws, bf) and bf.resolve().is_relative_to(ws_real):
                    local_bib_count += len(re.findall(r"@\w+\s*\{", bf.read_text(encoding="utf-8", errors="replace")))
        lines = [
            f"# 前沿文献追踪简报 ({run_id})",
            f"- 检索主题：`{query}`",
            f"- 工程现有 BibTeX 条目：{local_bib_count}",
            f"- 本次检出公开文献：{len(papers)} 篇",
            "",
        ]
        for idx, p in enumerate(papers, 1):
            lines.append(f"{idx}. **{p.get('title', '未命名')}** ({p.get('year', '')}) · {p.get('doi') or p.get('source', 'OA')}")
        artifact_rel = _write_receipt_md(f"{run_id}-literature-digest.md", "\n".join(lines))
        status = "attention" if papers else "ok"
        summary = (
            f"主题「{query}」检出 {len(papers)} 篇公开文献，已生成简报。"
            if papers
            else f"主题「{query}」已完成巡检（本地文献库 {local_bib_count} 篇，当前离线或无新增公开条目）。"
        )
        return status, summary, {"query": query, "paperCount": len(papers), "localBibCount": local_bib_count, "a6apiCount": 0}, artifact_rel

    if tpl == "environment_doctor":
        from . import cc_switch_client

        doc = process_monitor.doctor_check(library)
        pools = process_monitor.snapshot_all_pools(library)
        active_pools = sum(len(v) for v in (pools.get("pools") or {}).values())
        doc_rot_count = 0
        if ws and ws.is_dir():
            try:
                rot = memory_fabric.MemoryFabric(ws).audit_doc_rot()
                doc_rot_count = len(rot.get("staleEntries") or [])
            except Exception:
                doc_rot_count = 0

        cc_snap: dict = {}
        try:
            pair = getattr(library, "_host_pair", None)
            hub = getattr(library, "_provider_hub", None)
            if pair is not None and hasattr(pair, "cc_switch_status"):
                raw_cc = pair.cc_switch_status(live_probe=False)
                cc_snap = raw_cc.get("ccSwitch", raw_cc) if isinstance(raw_cc, dict) else {}
            elif hub is not None and hasattr(hub, "cc_switch_status"):
                cc_snap = hub.cc_switch_status(live_probe=False)
            elif os.environ.get("SCIAUTO_CC_SWITCH_HOME", "").strip():
                cc_snap = cc_switch_client.read_traffic_and_quota_snapshot(live_probe=False)
        except Exception:
            cc_snap = {}

        cc_high_watermarks: list[str] = []
        if isinstance(cc_snap, dict) and cc_snap.get("configured"):
            today_u = (cc_snap.get("today") or {}).get("utilizationPct")
            month_u = (cc_snap.get("month") or {}).get("utilizationPct")
            if isinstance(today_u, (int, float)) and today_u >= 80.0:
                cc_high_watermarks.append(f"模型网关日预算已用 {today_u:.1f}%")
            if isinstance(month_u, (int, float)) and month_u >= 80.0:
                cc_high_watermarks.append(f"模型网关月预算已用 {month_u:.1f}%")
            for tier in cc_snap.get("quotaTiers") or ():
                if isinstance(tier, dict):
                    tpct = tier.get("utilizationPct")
                    if isinstance(tpct, (int, float)) and tpct >= 80.0:
                        cc_high_watermarks.append(f"{tier.get('label') or tier.get('name')}: {tpct:.1f}%")

        bad_checks = [c["label"] for c in doc.get("checks", []) if c.get("status") in ("error", "warn")]
        attention_reasons = [*bad_checks, *cc_high_watermarks]
        if doc_rot_count > 0:
            attention_reasons.append(f"过期记忆引用 {doc_rot_count} 项")
        status = "attention" if attention_reasons else "ok"
        summary = (
            f"环境与套餐巡检发现需关注项：{', '.join(attention_reasons[:3])}"
            if status == "attention"
            else f"Python 与本地科研运行环境正常（活跃进程池 {active_pools} 项，外部未授权付费调用 {doc.get('a6apiCount', 0)} 次）。"
        )
        lines = [
            f"# 科研环境与模型配额水位体检回执 ({run_id})",
            f"- 活跃后台进程项：{active_pools}",
            f"- 未授权外部付费中转计数：{doc.get('a6apiCount', 0)}",
            f"- 记忆引用过期项：{doc_rot_count}",
            *(
                [
                    _gateway_cost_line(cc_snap.get("today") or {}),
                    f"- 模型配额高水位预警（≥80%）：{', '.join(cc_high_watermarks) or '无'}",
                ]
                if cc_snap.get("configured")
                else []
            ),
        ] + [f"- [{c.get('status')}] {c.get('label')}: {c.get('detail')}" for c in doc.get("checks", [])]
        artifact_rel = _write_receipt_md(f"{run_id}-doctor-audit.md", "\n".join(lines))
        return (
            status,
            summary,
            {
                "a6apiCount": int(doc.get("a6apiCount") or 0),
                "activePoolItems": active_pools,
                "staleMemoryRefs": doc_rot_count,
                "gatewayConfigured": bool(cc_snap.get("configured")),
                "gatewayHighWatermarks": cc_high_watermarks,
                "ccSwitchConfigured": bool(cc_snap.get("configured")),
                "ccSwitchHighWatermarks": cc_high_watermarks,
            },
            artifact_rel,
        )

    if tpl == "custom_research_patrol":
        if not ws or not ws.is_dir():
            return "error", "未找到关联科研工程目录，无法执行自定义规则巡检。", {"checkedFiles": 0, "issues": []}, ""
        raw_glob = str(params.get("targetGlob") or "*.tex").strip().replace("\\", "/")
        if raw_glob.startswith("/") or ".." in raw_glob.split("/"):
            raise PermissionError(f"自定义巡检路径通配符越出工作区边界: {raw_glob}")
        forbid_pat = str(params.get("forbidPattern") or "").strip()
        must_pat = str(params.get("mustContain") or "").strip()
        ws_real = ws.resolve()
        matched_files = [
            p
            for p in sorted(ws.glob(raw_glob))
            if p.is_file() and not _has_reparse_between(ws, p) and ".sciauto" not in p.parts and p.resolve().is_relative_to(ws_real)
        ][:24]
        issues: list[str] = []
        forbid_re = re.compile(forbid_pat) if forbid_pat else None
        must_re = re.compile(must_pat) if must_pat else None
        for fp in matched_files:
            rel_name = fp.resolve().relative_to(ws_real).as_posix()
            txt = fp.read_text(encoding="utf-8", errors="replace")
            if forbid_re:
                hit = forbid_re.search(txt)
                if hit:
                    issues.append(f"`{rel_name}` 命中禁用模式 `{hit.group(0)[:40]}`")
            if must_re and not must_re.search(txt):
                issues.append(f"`{rel_name}` 缺少必含科研标记 `{must_pat[:40]}`")
        if not matched_files:
            status = "attention"
            summary = f"通配符 `{raw_glob}` 未匹配到任何工程文件，请核对目标路径。"
        elif issues:
            status = "attention"
            summary = f"检查 {len(matched_files)} 份目标产物，检出 {len(issues)} 项规则违例：{issues[0]}"
        else:
            status = "ok"
            summary = f"检查 {len(matched_files)} 份目标产物，全部满足自定义科研断言规则。"
        md_lines = [
            f"# 自定义科研规则巡检回执 ({run_id})",
            f"- 目标通配符：`{raw_glob}`（匹配 {len(matched_files)} 个文件）",
            f"- 禁用模式：`{forbid_pat or '无'}` · 必含断言：`{must_pat or '无'}`",
            f"- 巡检结论：{summary}",
            "",
            *(["## 检出问题明细", *[f"- {iss}" for iss in issues]] if issues else ["## 校验通过", "- 未发现违例项。"]),
        ]
        artifact_rel = _write_receipt_md(f"{run_id}-custom-patrol.md", "\n".join(md_lines))
        return status, summary, {"checkedFiles": len(matched_files), "issues": issues, "issueCount": len(issues)}, artifact_rel

    # cluster_experiment_watch (or custom)
    wfs = dag_executor.list_active_workflows(ws) if (ws and ws.is_dir()) else []
    gated = [w for w in wfs if w.get("status") == "awaiting_human_gate"]
    pools = process_monitor.snapshot_all_pools(library)
    turns_active = len((pools.get("pools") or {}).get("turnsAndDags") or [])
    status = "attention" if gated else "ok"
    summary = (
        f"检测到 {len(gated)} 个实验工作流节点正等待人工门禁确认（活跃任务 {turns_active} 项）。"
        if gated
        else f"实验工作流平稳（活跃回合/DAG {turns_active} 项，无阻塞断点）。"
    )
    artifact_rel = _write_receipt_md(
        f"{run_id}-experiment-watch.md",
        f"# 实验工作流巡检 ({run_id})\n- 活跃工作流：{len(wfs)}\n- 待确认门禁：{len(gated)}\n- 活跃回合：{turns_active}\n",
    )
    return (
        status,
        summary,
        {"workflowCount": len(wfs), "gatedCount": len(gated), "activeTurns": turns_active},
        artifact_rel,
    )


def run_automation_now(
    library,
    automation_id: str,
    *,
    literature_fetcher=None,
    citation_metadata_resolver=None,
    check_write_lease: bool = False,
    project_id: str = "",
    scheduled: bool = False,
) -> dict:
    db_path = _db_path_for(library)
    lock = _lock_for(db_path)
    with lock, closing(_connect_db(db_path)) as conn:
        row = conn.execute("SELECT * FROM automations WHERE id=?", (str(automation_id),)).fetchone()
        if row is None:
            raise ValueError(f"未找到定时自动化规则: {automation_id}")
        rule = _row_to_automation(row)

        owner = _automation_project(project_id, rule["projectId"])
        if check_write_lease:
            _require_project_write_lease(library, owner)
        # The scheduler may have waited for another rule since collecting its queue.
        if scheduled and (not rule["enabled"] or rule["scheduleKind"] == "manual"
                          or rule["nextRunAt"] is None or rule["nextRunAt"] > time.time()):
            return {"ok": True, "skippedNotDue": True, "automation": rule}
        flight_key = f"{id(library)}:{rule['id']}"
        with _IN_FLIGHT_GUARD:
            if flight_key in _IN_FLIGHT_RULE_IDS:
                return {
                    "ok": True,
                    "skippedInFlight": True,
                    "automation": rule,
                    "message": "该巡检规则正在执行中，已自动跳过并发重复触发。",
                }
            _IN_FLIGHT_RULE_IDS.add(flight_key)

    try:
        t0 = time.time()
        run_id = "run_" + uuid4().hex[:12]
        status, summary, metrics, artifact_path = _execute_template(
            library,
            rule,
            run_id,
            literature_fetcher=literature_fetcher,
            citation_metadata_resolver=citation_metadata_resolver,
        )
        t1 = time.time()
        duration_ms = max(0, int(round((t1 - t0) * 1000)))
        next_run = (
            t1 + max(1, int(rule["intervalMinutes"])) * 60.0
            if rule["enabled"] and rule["scheduleKind"] != "manual"
            else None
        )

        alert_created = None
        with lock, closing(_connect_db(db_path)) as conn:
            # Only advance the schedule that was current when this run started.
            updated = conn.execute(
                """
                UPDATE automations SET last_run_at=?, last_status=?, last_summary=?, run_count=run_count+1,
                    updated_at=?, next_run_at=CASE WHEN enabled=? AND schedule_kind=?
                        AND interval_minutes=? AND next_run_at IS ? THEN ? ELSE next_run_at END
                WHERE id=?
                """,
                (t1, status, summary, t1, int(rule["enabled"]), rule["scheduleKind"], rule["intervalMinutes"],
                 rule["nextRunAt"], next_run, rule["id"]),
            )
            if not updated.rowcount:
                raise ValueError("巡检期间规则已删除，请刷新自动化列表")
            conn.execute(
                """
                INSERT INTO automation_runs (
                    id, automation_id, project_id, title, template,
                    started_at, finished_at, duration_ms, status, summary, metrics_json, artifact_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    rule["id"],
                    rule["projectId"],
                    rule["title"],
                    rule["template"],
                    t0,
                    t1,
                    duration_ms,
                    status,
                    summary,
                    json.dumps(metrics, ensure_ascii=False),
                    artifact_path,
                ),
            )
            if status in ("attention", "error"):
                alert_id = "al_" + uuid4().hex[:12]
                severity = "error" if status == "error" else "action_required"
                conn.execute(
                    """
                    INSERT INTO automation_alerts (
                        id, automation_id, run_id, project_id, severity, title, summary, artifact_path, created_at, resolved_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (alert_id, rule["id"], run_id, rule["projectId"], severity, rule["title"], summary, artifact_path, t1),
                )
                alert_created = {
                    "id": alert_id,
                    "automationId": rule["id"],
                    "runId": run_id,
                    "projectId": rule["projectId"],
                    "severity": severity,
                    "title": rule["title"],
                    "summary": summary,
                    "artifactPath": artifact_path,
                    "createdAt": t1,
                }
            conn.commit()
            updated_row = conn.execute("SELECT * FROM automations WHERE id=?", (rule["id"],)).fetchone()
            run_row = conn.execute("SELECT * FROM automation_runs WHERE id=?", (run_id,)).fetchone()

        if hasattr(library, "_publish_event"):
            library._publish_event("automations", project=rule["projectId"], payload={"runId": run_id, "status": status})
            if alert_created:
                library._publish_event("supervision", project=rule["projectId"], payload={"alertId": alert_created["id"]})

        return {
            "ok": True,
            "automation": _row_to_automation(updated_row),
            "run": _row_to_run(run_row),
            "alert": alert_created,
        }
    finally:
        with _IN_FLIGHT_GUARD:
            _IN_FLIGHT_RULE_IDS.discard(flight_key)


def list_unresolved_alerts(library, project_filter: str = "") -> list[dict]:
    db_path = _db_path_for(library)
    if not db_path.is_file():
        return []
    lock = _lock_for(db_path)
    with lock, closing(_connect_db(db_path)) as conn:
        if project_filter:
            rows = conn.execute(
                "SELECT * FROM automation_alerts WHERE resolved_at IS NULL AND (project_id=? OR project_id='') ORDER BY created_at DESC LIMIT 40",
                (project_filter,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM automation_alerts WHERE resolved_at IS NULL ORDER BY created_at DESC LIMIT 40"
            ).fetchall()
    return [
        {
            "id": r["id"],
            "automationId": r["automation_id"],
            "runId": r["run_id"],
            "projectId": r["project_id"],
            "severity": r["severity"],
            "title": r["title"],
            "summary": r["summary"],
            "artifactPath": r["artifact_path"],
            "createdAt": float(r["created_at"]),
        }
        for r in rows
    ]


def dismiss_alert(library, alert_id: str, project_id: str = "") -> dict:
    db_path = _db_path_for(library)
    lock = _lock_for(db_path)
    now = time.time()
    with lock, closing(_connect_db(db_path)) as conn:
        row = conn.execute("SELECT project_id FROM automation_alerts WHERE id=?", (alert_id,)).fetchone()
        if row is None:
            raise ValueError("未找到自动化提醒")
        owner = _automation_project(project_id, row["project_id"])
        _require_project_write_lease(library, owner)
        conn.execute("UPDATE automation_alerts SET resolved_at=? WHERE id=?", (now, alert_id))
        conn.commit()
    if hasattr(library, "_publish_event"):
        library._publish_event("supervision", project=owner, payload={"dismissedAlertId": str(alert_id)})
    return {"ok": True, "dismissed": True, "alertId": str(alert_id)}


def force_next_run_at_for_test(library, automation_id: str, ts: float) -> None:
    db_path = _db_path_for(library)
    lock = _lock_for(db_path)
    with lock, closing(_connect_db(db_path)) as conn:
        conn.execute("UPDATE automations SET next_run_at=? WHERE id=?", (float(ts), str(automation_id)))
        conn.commit()


def tick_due_automations(library) -> int:
    db_path = _db_path_for(library)
    if not db_path.is_file():
        return 0
    lock = _lock_for(db_path)
    now = time.time()
    with lock, closing(_connect_db(db_path)) as conn:
        due_rows = conn.execute(
            "SELECT id FROM automations WHERE enabled=1 AND schedule_kind!='manual' AND next_run_at IS NOT NULL AND next_run_at<=? ORDER BY next_run_at ASC LIMIT 4",
            (now,),
        ).fetchall()
    executed = 0
    for r in due_rows:
        try:
            res = run_automation_now(library, r["id"], scheduled=True)
            if res.get("run"):
                executed += 1
        except Exception:
            continue
    return executed


class AutomationScheduler:
    """In-process server-lifecycle scheduler waiting on `library.live.closing` (0 orphan processes)."""

    def __init__(self, library, *, poll_seconds: float = 15.0) -> None:
        self._library = library
        self._poll_seconds = max(0.05, float(poll_seconds))
        self._local_stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="sciauto-automations-scheduler", daemon=True)

    def start(self) -> "AutomationScheduler":
        if not self._thread.is_alive():
            self._thread.start()
        return self

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def stop(self, timeout: float = 2.0) -> None:
        self._local_stop.set()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _closing_set(self) -> bool:
        closing_ev = getattr(getattr(self._library, "live", None), "closing", None)
        return self._local_stop.is_set() or (closing_ev is not None and closing_ev.is_set())

    def _loop(self) -> None:
        closing_ev = getattr(getattr(self._library, "live", None), "closing", None)
        while not self._closing_set():
            try:
                tick_due_automations(self._library)
            except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as exc:
                logging.getLogger(__name__).debug("automation scheduler tick failed: %s", exc)
            if self._closing_set():
                break
            if closing_ev is not None:
                if closing_ev.wait(timeout=self._poll_seconds):
                    break
            else:
                if self._local_stop.wait(timeout=self._poll_seconds):
                    break


def start_scheduler(library, *, poll_seconds: float = 15.0) -> AutomationScheduler:
    key = id(library)
    with _SCHEDULERS_GUARD:
        existing = _SCHEDULERS.get(key)
        if existing is not None and existing.is_alive():
            return existing
        sched = AutomationScheduler(library, poll_seconds=poll_seconds).start()
        _SCHEDULERS[key] = sched
        return sched


def handle_automations(library, project_id: str = "", op: str = "list", args: dict | None = None) -> dict:
    safe_op = str(op or "list").strip().lower()
    payload = args if isinstance(args, dict) else {}

    if safe_op == "templates":
        return {"ok": True, "templates": list(AUTOMATION_TEMPLATES)}

    db_path = _db_path_for(library)
    lock = _lock_for(db_path)

    if safe_op == "list":
        with lock, closing(_connect_db(db_path)) as conn:
            rows = conn.execute("SELECT * FROM automations ORDER BY created_at DESC").fetchall()
            runs = conn.execute("SELECT * FROM automation_runs ORDER BY started_at DESC LIMIT 25").fetchall()
        items = [_row_to_automation(r) for r in rows]
        recent_runs = [_row_to_run(r) for r in runs]
        with _SCHEDULERS_GUARD:
            sched = _SCHEDULERS.get(id(library))
        return {
            "ok": True,
            "items": items,
            "recentRuns": recent_runs,
            "alerts": list_unresolved_alerts(library, project_id),
            "schedulerActive": bool(sched and sched.is_alive()),
            "enabledCount": sum(1 for it in items if it["enabled"]),
        }

    scope = payload.get("projectId", "")
    if not isinstance(scope, str):
        raise ValueError("projectId 必须是字符串")
    project_id = _automation_project(project_id, scope.strip())

    if safe_op == "create":
        tpl_id = payload.get("template", "manuscript_citation_check")
        if not isinstance(tpl_id, str):
            raise ValueError("template 必须是字符串")
        tpl_id = tpl_id.strip()
        if tpl_id not in _TEMPLATE_BY_ID:
            raise ValueError(f"不支持的自动化模板: {tpl_id}")
        tpl = _TEMPLATE_BY_ID[tpl_id]
        title, sched_kind, interval, enabled, params = _rule_settings(
            payload, title=tpl["title"], interval=tpl["defaultIntervalMinutes"]
        )
        checked_pid, checked_ws = _require_project_write_lease(library, project_id)
        target_pid = project_id or checked_pid
        _validate_automation_params(checked_ws, tpl_id, params)
        now = time.time()
        next_run = now + interval * 60.0 if enabled and sched_kind != "manual" else None
        auto_id = "auto_" + uuid4().hex[:12]
        with lock, closing(_connect_db(db_path)) as conn:
            conn.execute(
                """
                INSERT INTO automations (
                    id, project_id, title, template, schedule_kind, interval_minutes,
                    params_json, enabled, created_at, updated_at, next_run_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    auto_id,
                    target_pid,
                    title or tpl["title"],
                    tpl_id,
                    sched_kind,
                    interval,
                    json.dumps(params, ensure_ascii=False),
                    int(enabled),
                    now,
                    now,
                    next_run,
                ),
            )
            conn.commit()
            created_row = conn.execute("SELECT * FROM automations WHERE id=?", (auto_id,)).fetchone()
        if hasattr(library, "_publish_event"):
            library._publish_event("automations", project=target_pid, payload={"createdId": auto_id})
        return {"ok": True, "automation": _row_to_automation(created_row)}

    if safe_op in ("toggle", "update"):
        auto_id = str(payload.get("id") or "").strip()
        now = time.time()
        with lock, closing(_connect_db(db_path)) as conn:
            row = conn.execute("SELECT * FROM automations WHERE id=?", (auto_id,)).fetchone()
            if row is None:
                raise ValueError(f"未找到自动化规则: {auto_id}")
            cur = _row_to_automation(row)
            owner = _automation_project(project_id, cur["projectId"])
            _, checked_ws = _require_project_write_lease(library, owner)
            title, sched_kind, interval, enabled, params = _rule_settings(
                payload, title=cur["title"], kind=cur["scheduleKind"], interval=cur["intervalMinutes"],
                enabled=not cur["enabled"] if safe_op == "toggle" else cur["enabled"], params=cur["params"]
            )
            _validate_automation_params(checked_ws, cur["template"], params)
            next_run = cur["nextRunAt"]
            if (enabled, sched_kind, interval) != (cur["enabled"], cur["scheduleKind"], cur["intervalMinutes"]):
                next_run = now + interval * 60.0 if enabled and sched_kind != "manual" else None
            conn.execute(
                """
                UPDATE automations
                SET title=?, schedule_kind=?, interval_minutes=?, params_json=?, enabled=?, next_run_at=?, updated_at=?
                WHERE id=?
                """,
                (title or cur["title"], sched_kind, interval, json.dumps(params, ensure_ascii=False),
                 int(enabled), next_run, now, auto_id),
            )
            conn.commit()
            updated = conn.execute("SELECT * FROM automations WHERE id=?", (auto_id,)).fetchone()
        if hasattr(library, "_publish_event"):
            library._publish_event("automations", project=cur["projectId"], payload={"updatedId": auto_id})
        return {"ok": True, "automation": _row_to_automation(updated)}

    if safe_op == "delete":
        auto_id = str(payload.get("id") or "").strip()
        with lock, closing(_connect_db(db_path)) as conn:
            row = conn.execute("SELECT project_id FROM automations WHERE id=?", (auto_id,)).fetchone()
            if row is None:
                raise ValueError(f"未找到自动化规则: {auto_id}")
            target_pid = _automation_project(project_id, row["project_id"])
            _require_project_write_lease(library, target_pid)
            conn.execute("DELETE FROM automations WHERE id=?", (auto_id,))
            conn.execute("UPDATE automation_alerts SET resolved_at=? WHERE automation_id=? AND resolved_at IS NULL", (time.time(), auto_id))
            conn.commit()
        if hasattr(library, "_publish_event"):
            library._publish_event("automations", project=target_pid, payload={"deletedId": auto_id})
        return {"ok": True, "deleted": True, "id": auto_id}

    if safe_op == "run-now":
        auto_id = str(payload.get("id") or "").strip()
        return run_automation_now(library, auto_id, check_write_lease=True, project_id=project_id)

    if safe_op == "dismiss-alert":
        al_id = str(payload.get("alertId") or payload.get("id") or "")
        return dismiss_alert(library, al_id, project_id)

    if safe_op == "read-receipt":
        run_id = str(payload.get("runId") or "").strip()
        art_hint = str(payload.get("artifactPath") or "").strip()
        with lock, closing(_connect_db(db_path)) as conn:
            if run_id:
                run_row = conn.execute("SELECT * FROM automation_runs WHERE id=?", (run_id,)).fetchone()
            elif art_hint:
                run_row = conn.execute(
                    "SELECT * FROM automation_runs WHERE artifact_path=? ORDER BY started_at DESC LIMIT 1",
                    (art_hint,),
                ).fetchone()
            else:
                run_row = None
        if run_row is None:
            raise ValueError("未找到对应的自动化巡检回执记录")
        run_obj = _row_to_run(run_row)
        _, ws = _resolve_project_workspace(library, _automation_project(project_id, run_obj["projectId"]))
        md_text = ""
        rel_art = str(run_obj.get("artifactPath") or "").strip()
        if rel_art:
            safe_file = _resolve_safe_rel_path(ws, rel_art) if (ws and ws.is_dir()) else None
            if safe_file is None:
                ctrl_base = Path(library.root) / ".sciauto-control" / ".sciauto" / "automations"
                safe_file = _resolve_safe_rel_path(ctrl_base, Path(rel_art).name) if ctrl_base.is_dir() else None
            if safe_file is not None and safe_file.is_file():
                md_text = safe_file.read_text(encoding="utf-8", errors="replace")
        return {"ok": True, "run": run_obj, "markdown": md_text}

    raise ValueError(f"未知的自动化操作: {safe_op}")
