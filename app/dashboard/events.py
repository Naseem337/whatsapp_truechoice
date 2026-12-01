"""In-process Server-Sent Events (SSE) broker for real-time dashboard synchronization."""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Callable
from threading import Lock
from typing import Any

MAX_HISTORY = 250
MAX_QUEUE = 128


def _sse_frame(event: str, data: dict[str, Any], event_id: int | None = None) -> str:
    prefix = f"id: {event_id}\n" if event_id is not None else ""
    body = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return f"{prefix}event: {event}\ndata: {body}\n\n"


class EventBus:
    """Thread-safe pub/sub bridge from synchronous repository/webhook writes to async SSE clients."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._seq = 0
        self._history: deque[tuple[int, str, str, dict[str, Any]]] = deque(maxlen=MAX_HISTORY)
        self._subscribers: dict[str, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}

    @property
    def current_seq(self) -> int:
        with self._lock:
            return self._seq

    def publish(self, client_id: str, event: str, payload: dict[str, Any]) -> int:
        with self._lock:
            self._seq += 1
            seq = self._seq
            item = (seq, event, dict(payload))
            self._history.append((seq, client_id, event, dict(payload)))
            subs = list(self._subscribers.get(client_id, ()))

        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(self._enqueue, queue, item)
            except RuntimeError:
                continue  # event loop closed
        return seq

    @staticmethod
    def _enqueue(queue: asyncio.Queue, item: tuple[int, str, dict[str, Any]]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            item = (item[0], "resync", {"seq": item[0]})
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    async def stream(
        self,
        client_id: str,
        *,
        last_event_id: int | None = None,
        is_disconnected: Callable[[], Any] | None = None,
        once: bool = False,
        heartbeat_s: float = 15.0,
    ) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[tuple[int, str, dict[str, Any]]] = asyncio.Queue(maxsize=MAX_QUEUE)
        sub = (loop, queue)

        missed: list[tuple[int, str, dict[str, Any]]] = []
        need_resync = False
        with self._lock:
            self._subscribers.setdefault(client_id, set()).add(sub)
            seq_now = self._seq
            if last_event_id is not None and last_event_id < seq_now:
                oldest = self._history[0][0] if self._history else seq_now + 1
                if last_event_id < oldest - 1:
                    need_resync = True
                else:
                    missed = [
                        (s, ev, data)
                        for s, cid, ev, data in self._history
                        if cid == client_id and s > last_event_id
                    ]

        try:
            yield "retry: 2500\n\n"
            yield _sse_frame("connected", {"seq": seq_now}, event_id=seq_now)
            if need_resync:
                yield _sse_frame("resync", {"seq": seq_now}, event_id=seq_now)
            else:
                for s, ev, data in missed:
                    yield _sse_frame(ev, data, event_id=s)
            if once:
                return

            while True:
                if is_disconnected is not None and await is_disconnected():
                    break
                try:
                    s, ev, data = await asyncio.wait_for(queue.get(), timeout=heartbeat_s)
                    yield _sse_frame(ev, data, event_id=s)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            with self._lock:
                bucket = self._subscribers.get(client_id)
                if bucket is not None:
                    bucket.discard(sub)
                    if not bucket:
                        del self._subscribers[client_id]
