"""MessageDispatcher 压缩链路: status / compact_boundary / isCompactSummary."""

from __future__ import annotations

import json

import pytest

from app.core.global_state import GlobalInstanceState
from app.models.ndjson_messages import parse_stream_line
from app.services.dispatcher import MessageDispatcher
from app.storage.base import create_storage


class _NoopApprovals:
    def register(self, **kwargs) -> None:  # noqa: D401 - dispatcher 用不到
        return None


@pytest.fixture
def env(tmp_path):
    store = create_storage("sqlite", db_path=str(tmp_path / "cam.db"))
    store.connect()
    store.migrate()
    state = GlobalInstanceState(store=store)
    state.register("i1")
    dispatcher = MessageDispatcher("i1", state, _NoopApprovals())
    yield store, state, dispatcher
    store.close()


def _send(dispatcher: MessageDispatcher, payload: dict) -> None:
    message = parse_stream_line(json.dumps(payload))
    assert message is not None
    dispatcher.handle(message)


def _compacting() -> dict:
    return {"type": "system", "subtype": "status", "status": "compacting"}


def _result(result: str, error: str | None = None) -> dict:
    return {
        "type": "system",
        "subtype": "status",
        "status": None,
        "compact_result": result,
        "compact_error": error,
        "compact_output_chars": 1234,
    }


def _boundary() -> dict:
    return {
        "type": "system",
        "subtype": "compact_boundary",
        "compact_metadata": {
            "trigger": "auto",
            "pre_tokens": 120000,
            "post_tokens": 8000,
            "cumulative_dropped_tokens": 112000,
            "duration_ms": 4200,
            "messages_summarized": 30,
            "precomputed": False,
            "user_context": "auto compact",
        },
    }


def _summary(text: str = "the compacted summary", repeats: bool = False) -> dict:
    return {
        "type": "user",
        "isCompactSummary": True,
        "repeatsCompactSummary": repeats,
        "message": {"role": "user", "content": [{"type": "text", "text": text}]},
    }


def test_compacting_heartbeat_is_idempotent(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    first = state.get("i1")
    assert first.compacting is True
    assert first.compaction_started_at is not None
    assert first.compaction_count == 1
    started_at = first.compaction_started_at

    _send(dispatcher, _compacting())  # CLI 约 30s 复报一次
    second = state.get("i1")
    assert second.compaction_started_at == started_at
    assert second.compaction_count == 1
    assert len(store.list_compactions("i1")) == 1


def test_boundary_persists_all_metadata(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    _send(dispatcher, _boundary())

    snapshot = state.get("i1")
    assert snapshot.compacting is False
    assert snapshot.compaction_count == 1
    record = store.latest_compaction("i1")
    assert record["status"] == "success"
    assert record["trigger"] == "auto"
    assert record["pre_tokens"] == 120000
    assert record["post_tokens"] == 8000
    assert record["metadata"]["boundary"]["compact_metadata"]["user_context"] == "auto compact"
    assert snapshot.last_compaction["id"] == record["id"]
    # boundary 也进事件流, 供审计
    events = store.query_events("i1")
    assert any(e["subtype"] == "compact_boundary" for e in events)


def test_summary_marks_message_and_persists_text(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    _send(dispatcher, _summary("## 摘要\n历史上下文已压缩", repeats=True))
    _send(dispatcher, _boundary())

    record = store.latest_compaction("i1")
    assert record["summary"] == "## 摘要\n历史上下文已压缩"
    assert record["summary_repeats"] is True
    assert record["summary_seq"] == 1
    assert record["metadata"]["summary_message"]["isCompactSummary"] is True

    messages = state.message_history("i1")
    assert messages[0]["is_compact_summary"] is True
    assert state.get("i1").message_count == 1


def test_repeated_summary_does_not_add_compaction(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    _send(dispatcher, _boundary())
    _send(dispatcher, _summary("same summary"))
    _send(dispatcher, _summary("same summary", repeats=True))

    assert store.count_compactions("i1") == 1
    record = store.latest_compaction("i1")
    assert record["summary"] == "same summary"
    assert record["summary_seq"] == 2  # boundary 事件占 1, 首次摘要帧为 2
    assert record["summary_repeats"] is True
    assert len(record["metadata"]["summary_repeats"]) == 1
    assert state.get("i1").message_count == 2  # 重复帧仍保留在对话流


def test_success_status_after_boundary_does_not_create_extra_row(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    _send(dispatcher, _boundary())
    _send(dispatcher, _result("success"))

    assert store.count_compactions("i1") == 1
    record = store.latest_compaction("i1")
    assert record["status"] == "success"
    assert record["metadata"]["status"]["compact_result"] == "success"
    assert state.get("i1").compacting is False


def test_success_status_before_boundary_reuses_row(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    _send(dispatcher, _result("success"))
    assert state.get("i1").compacting is False
    # boundary 尚未到达: 保留 active id, 不新建记录
    _send(dispatcher, _boundary())
    assert store.count_compactions("i1") == 1
    record = store.latest_compaction("i1")
    assert record["trigger"] == "auto"
    assert record["metadata"]["status"]["compact_result"] == "success"


def test_failed_compaction_records_error(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    _send(dispatcher, _result("failed", error="context length exceeded"))

    assert state.get("i1").compacting is False
    record = store.latest_compaction("i1")
    assert record["status"] == "failed"
    assert record["error"] == "context length exceeded"
    assert record["metadata"]["status"]["compact_output_chars"] == 1234


def test_restore_interrupts_abandoned_running_then_new_compaction(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())  # 没有 boundary / 结束 status
    state.unregister("i1")
    state.register("i1")
    state.restore_from_db("i1")  # 进程重启: 残留 running 收为 interrupted

    assert store.latest_compaction("i1")["status"] == "interrupted"
    _send(dispatcher, _compacting())
    records = store.list_compactions("i1")
    assert len(records) == 2
    assert {r["status"] for r in records} == {"interrupted", "running"}
    assert state.get("i1").compacting is True


def test_restore_loads_history_and_clears_compacting(env):
    store, state, dispatcher = env
    _send(dispatcher, _compacting())
    _send(dispatcher, _boundary())
    state.unregister("i1")
    state.register("i1")
    state.restore_from_db("i1")

    restored = state.get("i1")
    assert restored.compacting is False
    assert restored.compaction_count == 1
    assert restored.last_compaction["trigger"] == "auto"
