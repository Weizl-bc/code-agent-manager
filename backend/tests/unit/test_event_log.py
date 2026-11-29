"""Unit tests for the bounded per-instance event log (models/event_log.py)."""

from __future__ import annotations

from app.models.conversation_events import ConversationEvent
from app.models.event_log import EventLog


def _event(seq: int) -> ConversationEvent:
    return ConversationEvent(
        seq=seq, type="assistant", subtype="text", created_at="2024-01-01T00:00:00Z", data={}
    )


def test_query_filters_by_after_and_limit():
    log = EventLog()
    for seq in range(1, 5):
        log.append(_event(seq))
    assert [e.seq for e in log.query(after=2)] == [3, 4]
    assert [e.seq for e in log.query(after=0, limit=2)] == [1, 2]


def test_iter_desc_newest_first():
    log = EventLog()
    for seq in range(1, 4):
        log.append(_event(seq))
    assert [e.seq for e in log.iter_desc()] == [3, 2, 1]


def test_iter_desc_empty_log():
    assert list(EventLog().iter_desc()) == []


def test_iter_desc_snapshot_isolated_from_later_appends():
    log = EventLog()
    log.append(_event(1))
    iterator = log.iter_desc()
    log.append(_event(2))  # 快照之后追加, 不影响已取出的迭代器
    assert [e.seq for e in iterator] == [1]


def test_bounded_drops_oldest_but_seq_keeps_growing():
    log = EventLog(maxlen=2)
    for seq in range(1, 5):
        log.append(_event(seq))
    assert len(log) == 2
    assert [e.seq for e in log.iter_desc()] == [4, 3]
    assert log.last_seq() == 4