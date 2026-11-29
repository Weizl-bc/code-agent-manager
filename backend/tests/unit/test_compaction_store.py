"""compactions 存储层直测 (SQLite): 生命周期/幂等/摘要挂接/清理."""

from __future__ import annotations

import pytest

from app.storage.base import create_storage
from app.storage.sqlite_store import SQLiteStore


@pytest.fixture
def store(tmp_path) -> SQLiteStore:
    s = create_storage("sqlite", db_path=str(tmp_path / "cam.db"))
    s.connect()
    s.migrate()
    yield s
    s.close()


def _boundary(**meta):
    base = {
        "trigger": "auto",
        "pre_tokens": 120000,
        "post_tokens": 8000,
        "cumulative_dropped_tokens": 112000,
        "duration_ms": 4200,
        "messages_summarized": 30,
        "precomputed": False,
    }
    base.update(meta)
    return {
        "type": "system",
        "subtype": "compact_boundary",
        "compact_metadata": base,
    }


def test_start_and_list_running(store):
    record_id = store.start_compaction("i1", started_at="t1")
    record = store.get_compaction(record_id)
    assert record is not None
    assert record["status"] == "running"
    assert record["started_at"] == "t1"
    assert store.count_compactions("i1") == 1
    assert store.list_compactions("i1")[0]["id"] == record_id


def test_start_finalizes_previous_running(store):
    first = store.start_compaction("i1", started_at="t1")
    second = store.start_compaction("i1", started_at="t2")
    assert first != second
    records = {r["id"]: r for r in store.list_compactions("i1")}
    assert records[first]["status"] == "interrupted"
    assert records[first]["completed_at"] == "t2"
    assert records[second]["status"] == "running"


def test_boundary_fills_metadata_and_is_idempotent(store):
    record_id = store.start_compaction("i1", started_at="t1")
    record, applied = store.apply_compaction_boundary(
        "i1", completed_at="t2", data=_boundary(), compaction_id=record_id
    )
    assert applied is True
    assert record["status"] == "success"
    assert record["trigger"] == "auto"
    assert record["pre_tokens"] == 120000
    assert record["post_tokens"] == 8000
    assert record["dropped_tokens"] == 112000
    assert record["duration_ms"] == 4200
    assert record["messages_summarized"] == 30
    assert record["precomputed"] is False
    assert record["metadata"]["boundary"]["subtype"] == "compact_boundary"

    duplicate, applied_again = store.apply_compaction_boundary(
        "i1", completed_at="t3", data=_boundary(), compaction_id=record_id
    )
    assert applied_again is False
    assert duplicate["completed_at"] == "t2"  # COALESCE 保留首次完成时间


def test_summary_attached_to_active_then_status(store):
    record_id = store.start_compaction("i1", started_at="t1")
    summary = store.attach_compaction_summary(
        "i1", summary="long summary", summary_seq=7, repeats=False,
        received_at="t1b", data={"isCompactSummary": True},
    )
    assert summary["id"] == record_id
    store.apply_compaction_boundary(
        "i1", completed_at="t2", data=_boundary(), compaction_id=record_id
    )
    record = store.record_compaction_status(
        record_id, status="success", completed_at="t2b",
        data={"status": None, "compact_result": "success"},
    )
    assert record["summary"] == "long summary"
    assert record["summary_seq"] == 7
    assert record["metadata"]["status"]["compact_result"] == "success"


def test_summary_after_boundary_attaches_to_latest(store):
    record_id = store.start_compaction("i1", started_at="t1")
    store.apply_compaction_boundary(
        "i1", completed_at="t2", data=_boundary(), compaction_id=record_id
    )
    record = store.attach_compaction_summary(
        "i1", summary="late summary", summary_seq=9, repeats=True, received_at="t3",
    )
    assert record["id"] == record_id
    assert record["summary"] == "late summary"
    assert record["summary_repeats"] is True


def test_repeated_summary_marks_existing_record_without_new_row(store):
    record_id = store.start_compaction("i1", started_at="t1")
    first = store.attach_compaction_summary(
        "i1", summary="same summary", summary_seq=3, repeats=False, received_at="t2"
    )
    repeated = store.attach_compaction_summary(
        "i1", summary="same summary", summary_seq=9, repeats=True, received_at="t4",
        data={"isCompactSummary": True, "repeatsCompactSummary": True},
    )
    assert repeated["id"] == record_id == first["id"]
    assert repeated["summary"] == "same summary"
    assert repeated["summary_seq"] == 3  # 保留首次摘要的 seq
    assert repeated["summary_repeats"] is True
    assert len(repeated["metadata"]["summary_repeats"]) == 1
    assert store.count_compactions("i1") == 1


def test_summary_without_record_creates_one(store):
    record = store.attach_compaction_summary(
        "i1", summary="orphan summary", summary_seq=3, repeats=False,
        received_at="t1",
    )
    assert record["status"] == "success"
    assert record["summary"] == "orphan summary"
    assert store.count_compactions("i1") == 1


def test_failed_status_and_stale_cleanup(store):
    record_id = store.start_compaction("i1", started_at="t1")
    record = store.record_compaction_status(
        record_id, status="failed", completed_at="t2", error="context too large",
        data={"status": None, "compact_result": "failed"},
    )
    assert record["status"] == "failed"
    assert record["error"] == "context too large"

    store.start_compaction("i1", started_at="t3")
    assert store.finalize_stale_compactions("i1", completed_at="t4") == 1
    latest = store.latest_compaction("i1")
    assert latest["status"] == "interrupted"
    assert latest["completed_at"] == "t4"


def test_delete_instance_history_removes_compactions(store):
    store.attach_compaction_summary(
        "i1", summary="s", summary_seq=1, repeats=False, received_at="t1"
    )
    store.delete_instance_history("i1")
    assert store.count_compactions("i1") == 0
