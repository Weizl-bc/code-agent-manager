"""GlobalState 注入 storage 后的写路径落库与恢复测试.

覆盖事件/任务/审批三类写操作通过 _persist_for 落到 store, 以及
restore_from_db 从库中把事件回灌到新进程的内存视图。
"""

from __future__ import annotations

import json

import pytest

from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.models.instance import Instance
from app.models.ndjson_messages import parse_stream_line
from app.services.dispatcher import MessageDispatcher


def make_global(store, registry: InstanceRegistry | None = None) -> GlobalInstanceState:
    gs = GlobalInstanceState(registry=registry, store=store)
    gs.register("i-1")
    return gs


# ---------------------------------------------------------------- write paths

def test_append_event_persists_event_and_balance(sqlite_store):
    gs = make_global(sqlite_store)
    gs.append_event("i-1", "system", "init")
    gs.append_event("i-1", "user", "text", data={"blocks": [{"text": "hi"}]})
    assert sqlite_store.max_event_seq("i-1") == 2
    rows = sqlite_store.query_events("i-1")
    assert len(rows) == 2
    assert rows[0]["type"] == "system"
    # 非 message 事件不占 message_count; user 占 1
    assert gs.message_history("i-1")  # user message 可见
    assert len(gs.message_history("i-1")) == 1


def test_append_event_without_store_keeps_in_memory(store=None):
    gs = make_global(store=None)
    seq = gs.append_event("i-1", "user", "text")
    assert seq == 1
    assert gs.latest_seq("i-1") == 1
    assert len(gs.query_events("i-1")) == 1


def test_upsert_task_persists(sqlite_store):
    gs = make_global(sqlite_store)
    gs.upsert_task("i-1", "t-1", tool_use_id="tu-1", name="research", status="running")
    rows = sqlite_store.list_tasks("i-1")
    assert len(rows) == 1
    assert rows[0]["task_id"] == "t-1"
    assert rows[0]["name"] == "research"  # 自定义字段落入 payload


def test_add_approval_persists(sqlite_store):
    gs = make_global(sqlite_store)
    gs.add_approval(
        "i-1",
        request_id="req-1",
        tool_name="Bash",
        description="run tests",
        input_={"cmd": "pytest"},
        permission_suggestions=[{"label": "yes"}],
    )
    pending = sqlite_store.list_pending_approvals("i-1")
    assert len(pending) == 1
    assert pending[0]["request_id"] == "req-1"
    assert pending[0]["status"] == "pending"


def test_resolve_approval_persists_final_state(sqlite_store):
    gs = make_global(sqlite_store)
    gs.add_approval("i-1", request_id="req-1", tool_name="Bash",
                    description="d", input_={})
    gs.resolve_approval("i-1", "req-1", result="approved")
    # 落库时已标记非 pending, 不再出现在 pending 列表 (历史记录仍在表内)
    assert sqlite_store.list_pending_approvals("i-1") == []


def test_record_result_persists_cost_and_turns(sqlite_store, sqlite_registry):
    """轮次结束的费用必须落到 instances 上, 不能只留在内存 last_result."""
    sqlite_registry.register(Instance(id="i-1", name="n", project_path="p"))
    gs = make_global(sqlite_store, registry=sqlite_registry)

    gs.record_result("i-1", subtype="success", total_cost_usd=0.5, num_turns=3)
    gs.record_result("i-1", subtype="success", total_cost_usd=0.9, num_turns=2)

    row = sqlite_store.get_instance("i-1")
    assert row["total_cost_usd"] == 0.9
    assert row["session_cost_usd"] == 0.9
    assert row["num_turns"] == 5
    assert row["status"] == "idle"
    # 内存运行态与库里的账一致
    assert sqlite_registry.get("i-1").total_cost_usd == 0.9


def test_record_result_survives_reload(sqlite_store, sqlite_registry):
    """重启回载后继续同会话: 基准从库里回来, 只加增量不重复计费."""
    sqlite_registry.register(Instance(id="i-1", name="n", project_path="p"))
    gs = make_global(sqlite_store, registry=sqlite_registry)
    gs.record_result("i-1", subtype="success", total_cost_usd=4.0, num_turns=6)

    reloaded = InstanceRegistry(store=sqlite_store)
    reloaded.load_persisted()
    gs2 = GlobalInstanceState(registry=reloaded, store=sqlite_store)
    gs2.register("i-1")
    gs2.record_result("i-1", subtype="success", total_cost_usd=4.25, num_turns=1)

    assert reloaded.get("i-1").total_cost_usd == 4.25
    assert sqlite_store.get_instance("i-1")["num_turns"] == 7


def test_dispatcher_result_frames_land_cost_in_db(sqlite_store, sqlite_registry):
    """真实缺陷路径: CLI 的 result 帧经 dispatcher 后, 账要落到 instances 上."""
    sqlite_registry.register(Instance(id="i-1", name="n", project_path="p"))
    gs = make_global(sqlite_store, registry=sqlite_registry)
    dispatcher = MessageDispatcher("i-1", gs, approval_queue=object())

    # 会话内累计 0.1 → 0.35, 随后新会话归零重来 0.2: 期望 0.35 + 0.2
    for cost, turns in ((0.1, 1), (0.35, 2), (0.2, 3)):
        message = parse_stream_line(
            json.dumps(
                {"type": "result", "subtype": "success",
                 "total_cost_usd": cost, "num_turns": turns}
            )
        )
        assert message is not None
        dispatcher.handle(message)

    row = sqlite_store.get_instance("i-1")
    assert row["total_cost_usd"] == 0.55
    assert row["num_turns"] == 6


# ---------------------------------------------------------------- restore path

def test_restore_from_db_replays_events_and_messages(sqlite_store):
    writer = make_global(sqlite_store)
    writer.append_event("i-1", "system", "init")
    writer.append_event("i-1", "user", "text", data={"blocks": [{"text": "hi"}]})
    writer.append_event("i-1", "assistant", "text", data={"blocks": [{"text": "ok"}]})

    # 模拟新进程: 全新 GlobalState 复用同一 store
    reader = make_global(sqlite_store)
    restored = reader.restore_from_db("i-1")
    assert restored.last_event_seq == 3
    assert len(reader.query_events("i-1")) == 3
    assert reader.get("i-1").message_count == 2  # user + assistant
    seqs = [e["seq"] for e in reader.query_events("i-1")]
    assert seqs == [1, 2, 3]


def test_restore_is_incremental_idempotent(sqlite_store):
    gs = make_global(sqlite_store)
    gs.append_event("i-1", "user", "text")
    gs.restore_from_db("i-1")
    # 已回灌 seq 不重复追加
    assert len(gs.query_events("i-1")) == 1
    assert gs.latest_seq("i-1") == 1


def test_restore_without_store_is_noop(sqlite_store=None):
    gs = make_global(store=None)
    gs.append_event("i-1", "user", "text")
    result = gs.restore_from_db("i-1")
    assert result is not None
    assert gs.latest_seq("i-1") == 1