"""Unit tests for the global runtime-state store (core/global_state.py)."""

from __future__ import annotations

import pytest

from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceNotFoundError, InstanceRegistry
from app.models.instance import Instance
from app.models.instance_status import InstanceStatus
from app.models.states import PermissionMode, TurnActivity


@pytest.fixture
def state_store() -> GlobalInstanceState:
    return GlobalInstanceState()


def test_register_and_get_runtime_defaults(state_store):
    state_store.register("i1", permission_mode="plan")
    state = state_store.get("i1")
    assert state_store.has("i1")
    assert state.permission_mode == "plan"
    assert state.lifecycle is InstanceStatus.IDLE
    assert state.turn_activity is TurnActivity.IDLE
    assert not state.conversation_active
    assert state.pending_approvals == []
    assert state.last_event_seq == 0
    assert state.message_count == 0


def test_get_missing_raises(state_store):
    with pytest.raises(InstanceNotFoundError):
        state_store.get("missing")


def test_unregister(state_store):
    state_store.register("i1")
    state_store.unregister("i1")
    assert not state_store.has("i1")
    with pytest.raises(InstanceNotFoundError):
        state_store.unregister("i1")


def test_list_all(state_store):
    state_store.register("a")
    state_store.register("b")
    assert {s.instance_id for s in state_store.list_all()} == {"a", "b"}


def test_snapshot_shape(state_store):
    state_store.register("i1")
    snap = state_store.snapshot("i1")
    for key in (
        "conversation_active",
        "turn_activity",
        "pending_approvals",
        "current_request_ids",
        "last_event_seq",
        "last_result",
        "message_count",
        "last_active_at",
    ):
        assert key in snap


def test_start_turn_and_activity(state_store):
    state_store.register("i1")
    state_store.start_turn("i1")
    s = state_store.get("i1")
    assert s.lifecycle is InstanceStatus.RUNNING
    assert s.turn_activity is TurnActivity.THINKING
    assert s.conversation_active
    state_store.set_turn_activity("i1", TurnActivity.EXECUTING)
    assert state_store.get("i1").turn_activity is TurnActivity.EXECUTING


def test_approval_queue_flow(state_store):
    state_store.register("i1")
    state_store.start_turn("i1")
    state_store.add_approval(
        "i1",
        request_id="req-1",
        tool_name="Bash",
        description="run tests",
        input_={"command": "pytest"},
        permission_suggestions=[{"type": "allow", "value": "Bash(pytest:*)"}],
    )
    s = state_store.get("i1")
    assert s.lifecycle is InstanceStatus.WAITING_APPROVAL
    assert s.turn_activity is TurnActivity.WAITING_APPROVAL
    assert len(s.pending_approvals) == 1
    assert s.pending_approvals[0]["tool_name"] == "Bash"
    assert s.pending_approvals[0]["status"] == "pending"
    assert s.current_request_ids == ["req-1"]

    state_store.resolve_approval("i1", "req-1", result="allow")
    s = state_store.get("i1")
    assert s.pending_approvals == []
    assert s.current_request_ids == []
    assert s.lifecycle is InstanceStatus.RUNNING
    assert s.turn_activity is TurnActivity.EXECUTING


def test_multiple_approvals_queue(state_store):
    state_store.register("i1")
    state_store.add_approval("i1", request_id="req-1", tool_name="Edit", description="a")
    state_store.add_approval("i1", request_id="req-2", tool_name="Bash", description="b")
    assert state_store.get("i1").current_request_ids == ["req-1", "req-2"]

    state_store.resolve_approval("i1", "req-1", result="allow")
    s = state_store.get("i1")
    assert s.current_request_ids == ["req-2"]
    assert s.pending_approvals[0]["request_id"] == "req-2"
    # 仍有挂起审批 → 保持 WAITING_APPROVAL
    assert s.lifecycle is InstanceStatus.WAITING_APPROVAL

    state_store.resolve_approval("i1", "req-2", result="deny", message="no")
    assert state_store.get("i1").current_request_ids == []


def test_record_result_returns_idle(state_store):
    state_store.register("i1")
    state_store.start_turn("i1")
    state_store.record_result("i1", subtype="success", total_cost_usd=0.5, num_turns=3)
    s = state_store.get("i1")
    assert s.lifecycle is InstanceStatus.IDLE
    assert not s.conversation_active
    assert s.turn_activity is TurnActivity.IDLE
    assert s.current_request_ids == []
    assert s.last_result["subtype"] == "success"
    assert s.last_result["total_cost_usd"] == 0.5
    assert s.last_result["num_turns"] == 3


def test_event_seq_monotonic(state_store):
    state_store.register("i1")
    assert state_store.next_event_seq("i1") == 1
    assert state_store.next_event_seq("i1") == 2
    assert state_store.get("i1").last_event_seq == 2


def test_set_permission_mode(state_store):
    state_store.register("i1")
    state_store.set_permission_mode("i1", PermissionMode.ACCEPT_EDITS.value)
    assert state_store.get("i1").permission_mode == "acceptEdits"


def test_lifecycle_mark_helpers(state_store):
    state_store.register("i1")
    state_store.mark_starting("i1")
    assert state_store.get("i1").lifecycle is InstanceStatus.STARTING
    state_store.mark_stopped("i1")
    assert state_store.get("i1").lifecycle is InstanceStatus.STOPPED
    state_store.mark_crashed("i1")
    assert state_store.get("i1").lifecycle is InstanceStatus.CRASHED


def test_lifecycle_syncs_registry():
    registry = InstanceRegistry()
    instance = Instance(id="i1", name="n", project_path="p")
    registry.register(instance)
    store = GlobalInstanceState(registry=registry)
    store.register("i1")

    store.start_turn("i1")
    assert registry.get("i1").status is InstanceStatus.RUNNING

    store.mark_crashed("i1")
    assert registry.get("i1").status is InstanceStatus.CRASHED

    store.record_result("i1", subtype="error", total_cost_usd=0.1, num_turns=1)
    assert registry.get("i1").status is InstanceStatus.IDLE


# ------------------------------------------------------- message_history tail 窗口


def _seed_messages(state_store, instance_id: str, count: int) -> list[int]:
    """追加 count 组 (system / user / assistant) 事件, 返回消息类事件的 seq."""
    seqs: list[int] = []
    for index in range(count):
        state_store.append_event(instance_id, "system", "init")
        seqs.append(state_store.append_event(instance_id, "user", "text", data={"blocks": [{"type": "text", "text": f"q{index}"}]}))
        seqs.append(state_store.append_event(instance_id, "assistant", "text", data={"blocks": [{"type": "text", "text": f"a{index}"}]}))
    return seqs


def test_message_history_tail_counts_messages_not_events(state_store):
    state_store.register("i1")
    seqs = _seed_messages(state_store, "i1", 5)

    # 15 条事件里 10 条消息类; tail=3 只回最近 3 条消息 (system 不占配额)
    tail = state_store.message_history("i1", tail=3)
    assert [m["seq"] for m in tail] == seqs[-3:]
    assert [m["type"] for m in tail] == ["assistant", "user", "assistant"]
    # 升序返回, 与全量视图的尾部一致
    assert tail == state_store.message_history("i1")[-3:]


def test_message_history_tail_larger_than_history_returns_all(state_store):
    state_store.register("i1")
    _seed_messages(state_store, "i1", 2)
    assert state_store.message_history("i1", tail=99) == state_store.message_history("i1")


def test_message_history_after_wins_over_tail(state_store):
    state_store.register("i1")
    seqs = _seed_messages(state_store, "i1", 3)

    # 增量语义: after>0 时 tail 被忽略, 只回 seq > after 的消息
    assert [m["seq"] for m in state_store.message_history("i1", after=seqs[2], tail=1)] == seqs[3:]


def test_message_history_tail_unknown_instance_raises(state_store):
    with pytest.raises(InstanceNotFoundError):
        state_store.message_history("missing", tail=5)