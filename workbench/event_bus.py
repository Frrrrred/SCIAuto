"""Thread-safe monotonic revision event bus for `/local/events` SSE streaming."""
from __future__ import annotations

import json
import uuid
import threading
import time
from collections import deque
from typing import Any

MAX_HISTORY = 512


class EventBus:
    """Bounded in-memory revision stream keyed by monotonic sequence numbers."""

    def __init__(self, max_history: int = MAX_HISTORY) -> None:
        self._cond = threading.Condition()
        self.generation = uuid.uuid4().hex
        self._seq = 0
        self._history: deque[dict[str, Any]] = deque(maxlen=max(32, int(max_history)))

    @property
    def current_seq(self) -> int:
        with self._cond:
            return self._seq

    def publish(
        self,
        topic: str,
        *,
        project: str = "",
        chat: str = "",
        actor: str = "",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_topic = str(topic or "state").strip()[:64] or "state"
        with self._cond:
            self._seq += 1
            event: dict[str, Any] = {
                "seq": self._seq,
                "topic": clean_topic,
                "generation": self.generation,
                "project": str(project or ""),
                "chat": str(chat or ""),
                "ts": int(time.time() * 1000),
            }
            if actor:
                event["actor"] = str(actor)
            if isinstance(payload, dict) and payload:
                event["payload"] = dict(payload)
            self._history.append(event)
            self._cond.notify_all()
            return dict(event)

    def wake(self):
        with self._cond:
            self._cond.notify_all()

    def wait_since(
        self,
        cursor: int,
        *,
        timeout_sec: float = 12.0,
        actor: str = "",
        project: str = "",
        closing=None,
    ) -> tuple[int, list[dict[str, Any]]]:
        last_seen = max(0, int(cursor or 0))
        deadline = time.monotonic() + max(0.0, float(timeout_sec))
        with self._cond:
            while True:
                matched = self._collect_locked(last_seen, actor=actor, project=project)
                if matched:
                    return self._seq, matched
                remaining = deadline - time.monotonic()
                if remaining <= 0 or closing is not None and closing.is_set():
                    return self._seq, []
                self._cond.wait(timeout=remaining)

    def _collect_locked(self, cursor: int, *, actor: str, project: str) -> list[dict[str, Any]]:
        if cursor > self._seq or self._history and cursor < self._history[0]["seq"] - 1:
            return [
                {
                    "seq": self._seq,
                    "topic": "resync",
                    "generation": self.generation,
                    "project": str(project or ""),
                    "chat": "",
                    "ts": int(time.time() * 1000),
                }
            ]
        out: list[dict[str, Any]] = []
        for item in self._history:
            if item["seq"] <= cursor:
                continue
            ev_actor = item.get("actor")
            if ev_actor and actor and ev_actor != actor:
                continue
            ev_proj = item.get("project")
            if project and ev_proj and ev_proj != project:
                continue
            public_ev = {k: v for k, v in item.items() if k != "actor"}
            out.append(public_ev)
        return out


def format_sse_frame(event: dict[str, Any]) -> bytes:
    seq = int(event.get("seq") or 0)
    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return f"id: {seq}\nevent: revision\ndata: {data}\n\n".encode("utf-8")


def format_sse_keepalive(seq: int) -> bytes:
    return f": keepalive {int(seq)}\n\n".encode("utf-8")
