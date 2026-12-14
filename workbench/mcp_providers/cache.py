"""Bounded TTL Query Cache with `Retry-After` Backoff (`workbench/mcp_providers/cache.py`)."""
from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
from pathlib import Path
from threading import RLock
import time
import weakref
from uuid import uuid4
from typing import Any

from sciauto import fs_atomic


class McpTtlCache:
    def __init__(self, *, max_entries: int = 512, default_ttl_sec: float = 900.0) -> None:
        self._lock = RLock()
        self._last_start = 0
        self._fetchers = weakref.WeakKeyDictionary()
        self._max = max(32, int(max_entries))
        self._ttl = float(default_ttl_sec)
        self._ram: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def start_search(self):
        # Wall clocks can report the same tick to two overlapping callers.
        with self._lock:
            self._last_start = max(time.time_ns(), self._last_start + 1)
            return self._last_start

    def fetcher_tag(self,fetcher):
        if fetcher is None:
            return "live"
        with self._lock:
            try:
                tag=self._fetchers.get(fetcher)
                if tag is None:
                    tag=uuid4().hex
                    self._fetchers[fetcher]=tag
                return tag
            except TypeError:
                return uuid4().hex

    @staticmethod
    def make_key(namespace: str, payload: dict[str, Any], fetcher_tag: str = "live") -> str:
        raw = json.dumps([namespace, fetcher_tag, payload], ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str, *, workspace_path: str | Path | None = None) -> Any | None:
        now = time.time()
        if workspace_path:
            p = Path(workspace_path).resolve() / ".sciauto" / "mcp_cache.json"
            data = fs_atomic.read_json_safe(p, default={}) if p.is_file() else {}
            rec = data.get("entries",{}).get(key) if isinstance(data,dict) else None
            if rec and rec.get("exp",0)>now:
                return rec.get("val")
        with self._lock:
            hit = self._ram.get(key)
            if hit is not None:
                exp_ts, val = hit
                if exp_ts > now:
                    self._ram.move_to_end(key)
                    return val
                self._ram.pop(key, None)
        return None

    @staticmethod
    def _newer(old,new):
        def generation(value):
            return value.get("coverage",{}).get("startedNs",0) if isinstance(value,dict) else 0
        return generation(old)>generation(new)

    def put(self, key: str, value: Any, *, ttl_sec: float | None = None, workspace_path: str | Path | None = None) -> None:
        exp = time.time() + float(ttl_sec if ttl_sec is not None else self._ttl)
        with self._lock:
            prev = self._ram.get(key)
            if prev and self._newer(prev[1],value):
                return
            self._ram[key] = (exp, value)
            self._ram.move_to_end(key)
            while len(self._ram) > self._max:
                self._ram.popitem(last=False)
        if workspace_path:
            try:
                from workbench.event_log import host_control_write_scope, record_host_file_digest

                p = Path(workspace_path).resolve() / ".sciauto" / "mcp_cache.json"

                def _mut(cur: dict) -> dict:
                    nxt = dict(cur) if isinstance(cur, dict) else {}
                    entries = dict(nxt.get("entries") or {})
                    now_t = time.time()
                    entries = {k: v for k, v in list(entries.items())[-120:] if isinstance(v, dict) and float(v.get("exp") or 0) > now_t}
                    if self._newer(entries.get(key,{}).get("val"),value):
                        return nxt
                    entries[key] = {"exp": round(exp, 2), "val": value}
                    nxt["entries"] = entries
                    return nxt

                def _rec(dest: Path, raw: bytes) -> None:
                    record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)

                with host_control_write_scope(p):
                    fs_atomic.locked_json_update(p, _mut, default_factory=dict, on_written=_rec)
            except OSError:
                pass


GLOBAL_MCP_CACHE = McpTtlCache()
