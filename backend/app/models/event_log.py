"""事件日志 — 每实例一份的有界追加日志 (线程安全).

Communication 层所有事件经 GlobalInstanceState.append_event 落盘到这里;
API 的 /events 与 /messages 是它的读视图。为避免内存无限增长, 采用有界队列
(默认 5000 条, 超限丢弃最旧), seq 不随丢弃回退, 仍全局递增。
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Iterator
from typing import Any

from .conversation_events import ConversationEvent

DEFAULT_MAX_EVENTS = 5000


class EventLog:
    """有界、线程安全的追加型事件日志."""

    def __init__(self, maxlen: int = DEFAULT_MAX_EVENTS) -> None:
        self._events: deque[ConversationEvent] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def append(self, event: ConversationEvent) -> None:
        """追加一条事件 (按 seq 递增序, 无需排序)."""
        with self._lock:
            self._events.append(event)

    def last_seq(self) -> int:
        """当前最大 seq (空日志返回 0)."""
        with self._lock:
            return self._events[-1].seq if self._events else 0

    def query(self, after: int = 0, limit: int | None = None) -> list[ConversationEvent]:
        """按 seq 升序返回 seq > after 的事件, 最多 limit 条."""
        with self._lock:
            matched = [e for e in self._events if e.seq > after]
            if limit is not None:
                matched = matched[:limit]
            return list(matched)

    def iter_desc(self) -> Iterator[ConversationEvent]:
        """按 seq 降序迭代 (最近优先), 供尾部窗口读取 (首屏只要最近 N 条).

        先在锁内快照再返回迭代器: 调用方过滤时不必持锁, 也不受并发 append 影响。
        """
        with self._lock:
            snapshot = list(self._events)
        return iter(reversed(snapshot))

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()