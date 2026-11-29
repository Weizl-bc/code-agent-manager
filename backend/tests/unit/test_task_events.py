"""任务管线单元测试: task_events 归一化 + global_state 任务视图 + Dispatcher 解析链路.

纯模型层 (不启动进程) + 内存管道伪 CLI (FakeCli) 覆盖:
  - task_started/task_progress/task_updated/task_notification 的字段投影
  - tool_use_result / subagent_stats 兜底归一化
  - global_state.upsert_task 的合并语义 + tasks_snapshot 读视图
  - Dispatcher 把各式 task 事件打进 RuntimeState.tasks 的完整链路
"""

from __future__ import annotations

import pytest

from app.core.global_state import GlobalInstanceState
from app.core.instance_registry import InstanceRegistry
from app.models.instance import Instance
from app.models.task_events import (
    is_terminal,
    normalize_task_status,
    task_fields_from_notification,
    task_fields_from_progress,
    task_fields_from_started,
    task_fields_from_tool_result,
    task_fields_from_updated,
)
from test_comm_service import FakeCli, _wait_until


# ------------------------------------------------------------ 归一化函数


def test_is_terminal():
    assert is_terminal("completed")
    assert is_terminal("failed")
    assert not is_terminal("running")
    assert not is_terminal(None)


def test_normalize_task_status_aliases():
    assert normalize_task_status("success") == "completed"
    assert normalize_task_status("aborted") == "killed"
    assert normalize_task_status("skipped") == "refused"
    assert normalize_task_status("cancelled") == "failed"
    assert normalize_task_status(None) == "running"
    assert normalize_task_status("weird-status") == "weird-status"


def test_fields_from_started_projects_prompt():
    fields = task_fields_from_started(
        {
            "tool_use_id": "t-1",
            "subagent_type": "general-purpose",
            "description": "review",
            "is_backgrounded": True,
            "spawn_depth": 1,
            "prompt": "  ",
        }
    )
    assert fields["status"] == "running"
    assert fields["tool_use_id"] == "t-1"
    assert fields["subagent_type"] == "general-purpose"
    assert fields["description"] == "review"
    assert fields["is_backgrounded"] is True
    # 空白 prompt 剥离
    assert "prompt" not in fields


def test_fields_from_progress_snapshots_tool_and_usage():
    fields = task_fields_from_progress(
        {"status": "running", "last_tool_name": "Grep", "usage": {"duration_ms": 12, "total_tokens": 34}}
    )
    assert fields["status"] == "running"
    assert fields["current_tool"] == "Grep"
    assert fields["duration_ms"] == 12
    assert fields["total_tokens"] == 34


def test_fields_from_updated_uses_patch():
    fields = task_fields_from_updated({"patch": {"status": "success", "end_time": 123}})
    assert fields["status"] == "completed"
    assert fields["completed_at"] == 123
    # 没有 patch → 空合并
    assert task_fields_from_updated({"status": "completed"}) == {}


def test_fields_from_notification_terminal():
    fields = task_fields_from_notification(
        {"status": "success", "summary": "done", "output_file": "out.md", "usage": {"tool_uses": 3}}
    )
    assert fields["status"] == "completed"
    assert fields["summary"] == "done"
    assert fields["output_file"] == "out.md"
    assert fields["tool_uses"] == 3


def test_fields_from_tool_result_flags_error():
    fields = task_fields_from_tool_result(
        {"status": "completed", "is_error": True, "error": "boom", "totalDurationMs": 5.0, "agentType": "skills"}
    )
    assert fields["status"] == "failed"
    assert fields["error"] == "boom"
    assert fields["duration_ms"] == 5
    assert fields["subagent_type"] == "skills"


# ------------------------------------------------------------ global_state 视图


@pytest.fixture
def task_store() -> GlobalInstanceState:
    registry = InstanceRegistry()
    registry.register(Instance(name="t", project_path=".", permission_mode="plan", id="i1"))
    gs = GlobalInstanceState(registry=registry)
    gs.register("i1", permission_mode="plan")
    return gs


def test_upsert_task_merges_and_keeps_lifecycle(task_store):
    gs = task_store
    gs.upsert_task(
        "i1", "task-a",
        tool_use_id="t-1", subagent_type="general-purpose",
        description="review commit",
        status="running",
    )
    gs.upsert_task("i1", "task-a", current_tool="Grep", duration_ms=42)
    snap = gs.tasks_snapshot("i1")
    assert snap["active_count"] == 1
    record = snap["tasks"][0]
    assert record["task_id"] == "task-a"
    assert record["tool_use_id"] == "t-1"
    assert record["subagent_type"] == "general-purpose"
    assert record["description"] == "review commit"
    assert record["current_tool"] == "Grep"
    assert record["duration_ms"] == 42
    assert "started_at" in record
    # 终态仍未触发 → 没有 completed_at
    assert "completed_at" not in record
    assert gs.get("i1").lifecycle is not None  # 任务视图不干扰生命周期


def test_upsert_task_backfills_terminal_completed_at(task_store):
    gs = task_store
    gs.upsert_task("i1", "task-b", status="running")
    gs.upsert_task("i1", "task-b", status="completed", summary="ok")
    record = gs.tasks_snapshot("i1")["tasks"][0]
    assert record["status"] == "completed"
    assert "completed_at" in record  # 终态自动补时间戳


def test_tasks_snapshot_counts_active_and_orders(task_store):
    gs = task_store
    gs.upsert_task("i1", "done-1", status="completed")
    gs.upsert_task("i1", "live-1", status="running")
    gs.upsert_task("i1", "live-2", status="pending")
    snap = gs.tasks_snapshot("i1")
    assert snap["active_count"] == 2
    statuses = {t["task_id"]: t["status"] for t in snap["tasks"]}
    assert statuses == {"done-1": "completed", "live-1": "running", "live-2": "pending"}


def test_record_subagent_stats_latest_round(task_store):
    gs = task_store
    gs.record_subagent_stats("i1", {"total_cost_usd": 1.2, "count": 2})
    snap = gs.tasks_snapshot("i1")
    assert snap["stats"] == {"total_cost_usd": 1.2, "count": 2}
    # 下一轮为空 → 回退 None
    gs.record_subagent_stats("i1", None)
    assert gs.tasks_snapshot("i1")["stats"] is None


def test_tasks_snapshot_missing_instance_raises(task_store):
    with pytest.raises(Exception):
        task_store.tasks_snapshot("nope")


# ------------------------------------------------------------ Dispatcher 完整链路


def _feed(cli: FakeCli, gs: GlobalInstanceState):
    from app.services.communicator import InstanceCommunicator

    return InstanceCommunicator("i1", cli, gs).start()


def test_dispatcher_records_task_events_full_lifecycle(task_store):
    """task_started → progress → tool_use_result, 任务在 global_state 中建档并走向终态."""
    gs = task_store
    cli = FakeCli()
    cli.start(
        [
            {"type": "system", "subtype": "init", "session_id": "s1", "model": "model-x"},
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "spawning subagent"}],
                },
            },
            {
                "type": "system",
                "subtype": "task_started",
                "task_id": "t-1",
                "tool_use_id": "tool-1",
                "subagent_type": "general-purpose",
                "description": "review the diff",
                "prompt": "review D:\diff",
            },
            {
                "type": "system",
                "subtype": "task_progress",
                "task_id": "t-1",
                "status": "running",
                "last_tool_name": "Grep",
                "usage": {"duration_ms": 150, "total_tokens": 200},
            },
            {
                "type": "user",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "tool-1", "content": "wrote files"},
                    ],
                },
                "tool_use_result": {
                    "agentId": "t-1",
                    "status": "completed",
                    "totalDurationMs": 900,
                    "totalTokens": 1234,
                    "totalToolUseCount": 7,
                    "subagentType": "general-purpose",
                },
            },
            {"type": "result", "subtype": "success", "total_cost_usd": 0.01, "num_turns": 1},
        ]
    )
    comm = _feed(cli, gs)
    try:
        comm.send_message("start review")
        assert _wait_until(lambda: gs.get("i1").last_result is not None)

        snap = comm.tasks()
        assert snap["active_count"] == 0, snap
        assert snap["tasks"], "应有 1 条任务记录"
        record = snap["tasks"][0]
        assert record["task_id"] == "t-1"
        assert record["tool_use_id"] == "tool-1"
        assert record["subagent_type"] == "general-purpose"
        # progress 快照保留工具名与用量
        assert record["current_tool"] == "Grep"
        assert record["duration_ms"] == 900  # tool_use_result 覆盖
        assert record["total_tokens"] == 1234
        assert record["tool_uses"] == 7
        # 终态 + 补全 completed_at
        assert record["status"] == "completed"
        assert "completed_at" in record
    finally:
        comm.close()
        cli.close_pipes()


def test_dispatcher_records_task_notification_terminal(task_store):
    """纯 task_notification 收口 (无 tool_use_result) 也能落到终态."""
    gs = task_store
    cli = FakeCli()
    cli.start(
        [
            {"type": "system", "subtype": "init", "session_id": "s1", "model": "model-x"},
            {
                "type": "system",
                "subtype": "task_started",
                "task_id": "t-2",
                "tool_use_id": "tool-2",
                "subagent_type": "skills",
            },
            {
                "type": "system",
                "subtype": "task_notification",
                "task_id": "t-2",
                "status": "success",
                "summary": "two files updated",
                "usage": {"tool_uses": 2},
            },
            {"type": "result", "subtype": "success", "total_cost_usd": 0.0, "num_turns": 1},
        ]
    )
    comm = _feed(cli, gs)
    try:
        comm.send_message("run skill")
        assert _wait_until(lambda: gs.get("i1").last_result is not None)
        record = comm.tasks()["tasks"][0]
        assert record["status"] == "completed"
        assert record["summary"] == "two files updated"
        assert record["tool_uses"] == 2
        assert "completed_at" in record
    finally:
        comm.close()
        cli.close_pipes()

def test_fields_from_tool_result_defaults_completed_when_status_missing():
    # 回执缺 status (代理链路兜底场景) → 不再永久卡在 running
    fields = task_fields_from_tool_result({"durationMs": 12, "agentType": "skills"})
    assert fields["status"] == "completed"
    assert fields["subagent_type"] == "skills"


def test_finalize_active_tasks_harvests_running_keep_terminal(task_store):
    gs = task_store
    gs.upsert_task("i1", "t1", status="running")
    gs.upsert_task("i1", "t2", status="completed")

    changed = gs.finalize_active_tasks("i1", reason="process-exited")

    assert [c["task_id"] for c in changed] == ["t1"]
    by_id = {r["task_id"]: r for r in gs.tasks_snapshot("i1")["tasks"]}
    assert by_id["t1"]["status"] == "killed"
    assert by_id["t1"]["close_reason"] == "process-exited"
    assert "completed_at" in by_id["t1"]
    assert by_id["t2"]["status"] == "completed"  # 终态任务不被覆盖
    assert gs.tasks_snapshot("i1")["active_count"] == 0
