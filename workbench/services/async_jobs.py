"""Asynchronous job bus for long-running engines (submit -> receipt -> completion wakeup -> status).

A long engine run (e.g. deep literature research across many sources) should not hold a model turn open.
`submit` starts the work on a small bounded thread pool and immediately returns a receipt with a job id.
Status, results and completion wakeups are persisted per project under `.sciauto/async_jobs/`, so they survive
the turn and notify listeners or the next turn when finished. Jobs never run model calls: model connections are turn-bound.
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import hashlib
import json
import logging
from pathlib import Path
import threading
import time
import traceback
import uuid

from sciauto import fs_atomic
from workbench.event_log import host_control_write_scope, record_host_file_digest

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="sciauto-async")
_LOCK = threading.Lock()
_RUNNERS: dict[str, object] = {}
_FUTURES: dict[str, Future] = {}
_LISTENERS: list = []
_LOG = logging.getLogger(__name__)


def register_runner(kind: str, fn) -> None:
    """`fn(project_path: Path, args: dict) -> dict` runs in a worker thread."""
    _RUNNERS[str(kind)] = fn


def register_wakeup_listener(fn) -> None:
    """Register `fn(project_path: Path, wakeup: dict) -> None` invoked when an async job finishes."""
    with _LOCK:
        if fn not in _LISTENERS:
            _LISTENERS.append(fn)


def unregister_wakeup_listener(fn) -> None:
    with _LOCK:
        if fn in _LISTENERS:
            _LISTENERS.remove(fn)


def _jobs_dir(project_path) -> Path:
    return Path(project_path).resolve() / ".sciauto" / "async_jobs"


def _job_file(project_path, job_id: str) -> Path:
    return _jobs_dir(project_path) / f"{job_id}.json"


def _wakeups_file(project_path) -> Path:
    return _jobs_dir(project_path) / "_wakeups.json"


def _record_digest(dest: Path, raw: bytes) -> None:
    record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)


def _write_json_scoped(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with host_control_write_scope(path), _LOCK:
        fs_atomic.atomic_write_json(path, payload, on_written=_record_digest)


def _write(project_path, job: dict) -> None:
    clean = {k: v for k, v in job.items() if not str(k).startswith("_")}
    _write_json_scoped(_job_file(project_path, clean["jobId"]), clean)


def _enqueue_wakeup(project_path: Path, wakeup: dict) -> None:
    wfile = _wakeups_file(project_path)
    wfile.parent.mkdir(parents=True, exist_ok=True)
    with host_control_write_scope(wfile), _LOCK:
        existing: list[dict] = []
        if wfile.is_file():
            try:
                loaded = json.loads(wfile.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    existing = loaded
            except (OSError, ValueError):
                existing = []
        existing.append(wakeup)
        existing = existing[-64:]
        fs_atomic.atomic_write_json(wfile, existing, on_written=_record_digest)
        listeners = list(_LISTENERS)
    for fn in listeners:
        try:
            fn(project_path, dict(wakeup))
        except Exception as exc:  # silent-ok: wakeup observer errors must not corrupt finished job state
            _LOG.warning("async wakeup listener failed: %s", exc)


def pop_wakeups(project_path, *, consume: bool = True) -> dict:
    if project_path is None:
        raise ValueError("异步任务需要绑定实际工程")
    root = Path(project_path).resolve()
    wfile = _wakeups_file(root)
    with host_control_write_scope(wfile), _LOCK:
        if not wfile.is_file():
            return {"ok": True, "wakeups": [], "count": 0}
        try:
            items = json.loads(wfile.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                items = []
        except (OSError, ValueError):
            items = []
        if consume and items:
            fs_atomic.atomic_write_json(wfile, [], on_written=_record_digest)
    return {"ok": True, "wakeups": items, "count": len(items)}


def submit(project_path, kind: str, args: dict | None = None, *, operation=None) -> dict:
    if project_path is None:
        raise ValueError("异步任务需要绑定实际工程")
    fn = _RUNNERS.get(str(kind))
    if fn is None:
        raise ValueError(f"未知的异步任务类型 `{kind}`；可用：{sorted(_RUNNERS)}")
    root = Path(project_path).resolve()
    from workbench.identity import current_process
    job_id = hashlib.sha256(operation.encode()).hexdigest() if operation else uuid.uuid4().hex[:16]
    job = {
        "jobId": job_id,
        "kind": str(kind),
        "args": dict(args or {}),
        "status": "queued",
        "submittedAt": round(time.time(), 3),
        "operation": operation, "process": current_process(),
        "startedAt": None,
        "finishedAt": None,
        "result": None,
        "error": "",
    }
    if operation:
        path=_job_file(root,job_id)
        with fs_atomic.cross_process_lock(path.with_suffix(".submit")):
            if path.exists():
                prior=status(root,job_id)
                if prior.get("operation")!=operation or prior.get("kind")!=kind or prior.get("args")!=job["args"]:
                    raise ValueError("异步执行键和负载冲突")
                return prior
            _write(root,job)
    else:
        _write(root,job)

    def _run():
        job.update(status="running", startedAt=round(time.time(), 3))
        _write(root, job)
        try:
            job.update(status="succeeded", result=fn(root, dict(job["args"])))
        except Exception as exc:  # silent-ok: the failure is persisted on the job record and returned by status()
            job.update(status="failed", error=f"{type(exc).__name__}: {exc}", traceback=traceback.format_exc()[-2000:])
            _LOG.warning("async job %s failed: %s", job_id, exc)
        job["finishedAt"] = round(time.time(), 3)
        _write(root, job)
        _enqueue_wakeup(
            root,
            {
                "jobId": job_id,
                "kind": job["kind"],
                "status": job["status"],
                "finishedAt": job["finishedAt"],
                "error": job["error"],
                "statusPath": _job_file(root, job_id).relative_to(root).as_posix(),
            },
        )

    fut = _POOL.submit(_run)
    with _LOCK:
        _FUTURES[job_id] = fut
        if len(_FUTURES) > 128:
            for k in list(_FUTURES)[:32]:
                if _FUTURES[k].done():
                    _FUTURES.pop(k, None)
    return {
        "ok": True,
        "jobId": job_id,
        "kind": job["kind"],
        "status": "queued",
        "statusPath": _job_file(root, job_id).relative_to(root).as_posix(),
    }


def wait_for_job(project_path, job_id: str, timeout: float = 10.0) -> dict:
    with _LOCK:
        fut = _FUTURES.get(str(job_id))
    if fut is not None:
        fut.result(timeout=timeout)
    return status(project_path, job_id)


def status(project_path, job_id: str) -> dict:
    if project_path is None:
        raise ValueError("异步任务需要绑定实际工程")
    if not str(job_id or "").isalnum():
        raise ValueError("job_id 无效")
    path = _job_file(project_path, job_id)
    if not path.is_file():
        return {"ok": False, "error": f"没有找到异步任务 {job_id}"}
    return {"ok": True, **json.loads(path.read_text(encoding="utf-8"))}


def list_jobs(project_path, limit: int = 20) -> dict:
    if project_path is None:
        raise ValueError("异步任务需要绑定实际工程")
    folder = _jobs_dir(project_path)
    rows = []
    for p in sorted(folder.glob("*.json"), key=lambda q: q.stat().st_mtime, reverse=True) if folder.is_dir() else ():
        if p.name.startswith("_"):
            continue
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows.append({k: j.get(k) for k in ("jobId", "kind", "status", "submittedAt", "finishedAt", "error")})
        if len(rows) >= limit:
            break
    return {"ok": True, "jobs": rows}


def _deep_research_runner(project_path: Path, args: dict) -> dict:
    from workbench import deep_research_pipeline

    return deep_research_pipeline.run_deep_research_synthesis(
        project_path,
        topic=str(args.get("topic") or ""),
        sources=args.get("sources") or "default",
    )


register_runner("deep_research", _deep_research_runner)
