"""SQLiteStore 持久化直测: 实例/事件/任务/审批的写读与幂等语义.

覆盖 Store 抽象在 sqlite 实现上的完整行为; 测试不使用 registry/global_state
高层封装, 直接对存储层断言, 为上层同步测试提供可信底座。
"""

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


# ------------------------------------------------------------------ instances

def test_upsert_and_get_instance_roundtrip(store):
    data = {
        "id": "i-1",
        "name": "demo",
        "project_path": "/tmp/proj",
        "permission_mode": "default",
        "status": "idle",
        "model": "claude-sonnet-5",
        "session_id": None,
        "created_at": "2025-01-01T00:00:00Z",
        "updated_at": "2025-01-01T00:00:00Z",
    }
    store.upsert_instance(data)
    row = store.get_instance("i-1")
    assert row is not None
    assert row["id"] == "i-1"
    assert row["status"] == "idle"
    assert row["model"] == "claude-sonnet-5"


def test_upsert_instance_is_idempotent(store):
    store.upsert_instance({"id": "i-1", "name": "a", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t1", "updated_at": "t1"})
    store.upsert_instance({"id": "i-1", "name": "b", "project_path": "/p",
                           "permission_mode": "default", "status": "running",
                           "created_at": "t1", "updated_at": "t2"})
    rows = store.list_instances()
    assert len(rows) == 1
    assert rows[0]["name"] == "b"
    assert rows[0]["status"] == "running"


def test_get_instance_missing_returns_none(store):
    assert store.get_instance("nope") is None


# --------------------------------------------------------- instances.skills

def test_instance_skills_roundtrip_as_list(store):
    """skills 列存 JSON 文本, 但读路径必须还原成 list —— 与 Instance.to_dict() 同构.

    上层 (registry.get_response / API) 直接消费 store 返回的 dict, 若这里漏字
    符串化处理, 前端会收到 `"[\"a\"]"` 而不是 `["a"]`。
    """
    store.upsert_instance({"id": "i-1", "name": "a", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t1", "skills": ["code-review", "cam-demo"]})
    row = store.get_instance("i-1")
    assert row["skills"] == ["code-review", "cam-demo"]
    assert store.list_instances()[0]["skills"] == ["code-review", "cam-demo"]


def test_instance_skills_default_to_empty_list(store):
    """老调用方 (不带 skills 键) 落库为 '[]', 读出来是 [] 而非 None."""
    store.upsert_instance({"id": "i-1", "name": "a", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t1"})
    assert store.get_instance("i-1")["skills"] == []


def test_instance_skills_unknown_slug_survives_store(store):
    """存储层不校验 slug 是否存在于 skill 库 —— 库目录可被手工删掉,
    此时挂载集仍要如实返回, 由 API 层算 missing/extra 给前端告警。"""
    store.upsert_instance({"id": "i-1", "name": "a", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t1", "skills": ["ghost"]})
    assert store.get_instance("i-1")["skills"] == ["ghost"]


def test_upsert_is_whole_row_skills_follow_last_write(store):
    """upsert 是整行覆盖: 后续调用不带 skills 即视为清空挂载.

    这是有意为之 (Registry._persist 每次都传 Instance.to_dict() 全量行);
    记下来是因为它容易被读成"增量更新"。
    """
    store.upsert_instance({"id": "i-1", "name": "a", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t1", "skills": ["keep"]})
    store.upsert_instance({"id": "i-1", "name": "a", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t2"})
    assert store.get_instance("i-1")["skills"] == []


def test_delete_instance_keeps_related_history(store):
    store.upsert_instance({"id": "i-1", "name": "a", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "created_at": "t1", "updated_at": "t1"})
    store.append_event("i-1", {"seq": 1, "type": "init", "subtype": None,
                               "created_at": "t1", "data": {}})
    store.delete_instance("i-1")
    assert store.get_instance("i-1") is None
    # 关联事件保留 (历史审计)
    assert store.query_events("i-1")  # 仍可查到


# ------------------------------------------------------------------ events

def test_append_and_query_events_roundtrip(store):
    store.append_event("i-1", {"seq": 2, "type": "assistant",
                               "subtype": "text",
                               "created_at": "2025-01-01T00:00:00Z",
                               "data": {"blocks": [{"type": "text", "text": "hi"}]}})
    store.append_event("i-1", {"seq": 1, "type": "init", "subtype": None,
                               "created_at": "2025-01-01T00:00:00Z", "data": {}})
    events = store.query_events("i-1")
    assert [e["seq"] for e in events] == [1, 2]
    assert events[1]["type"] == "assistant"
    # data 展开到顶层
    assert events[1]["blocks"] == [{"type": "text", "text": "hi"}]


def test_append_event_idempotent_by_seq(store):
    ev = {"seq": 1, "type": "init", "subtype": None,
          "created_at": "t1", "data": {"a": 1}}
    store.append_event("i-1", ev)
    store.append_event("i-1", ev)  # 同 instance+seq 重放不重复
    events = store.query_events("i-1")
    assert len(events) == 1


def test_query_events_after_limit(store):
    for seq in range(1, 6):
        store.append_event("i-1", {"seq": seq, "type": "user", "subtype": "text",
                                   "created_at": f"t{seq}", "data": {"n": seq}})
    assert [e["seq"] for e in store.query_events("i-1", after=2)] == [3, 4, 5]
    assert [e["seq"] for e in store.query_events("i-1", after=0, limit=3)] == [1, 2, 3]
    assert store.query_events("i-1", after=5) == []


def test_max_event_seq_and_count(store):
    assert store.max_event_seq("i-1") == 0
    store.append_event("i-1", {"seq": 1, "type": "init", "subtype": None,
                               "created_at": "t1", "data": {}})
    store.append_event("i-1", {"seq": 2, "type": "assistant", "subtype": "text",
                               "created_at": "t2", "data": {}})
    store.append_event("i-1", {"seq": 3, "type": "user", "subtype": "text",
                               "created_at": "t3", "data": {}})
    assert store.max_event_seq("i-1") == 3
    assert store.count_message_events("i-1") == 2  # assistant + user


def test_last_events(store):
    for seq in range(1, 5):
        store.append_event("i-1", {"seq": seq, "type": "assistant", "subtype": "text",
                                   "created_at": f"t{seq}", "data": {"n": seq}})
    events = store.last_events("i-1", limit=2)
    assert [e["seq"] for e in events] == [3, 4]


# ------------------------------------------------------------------ tasks

def test_upsert_task_and_list(store):
    store.upsert_task({"instance_id": "i-1", "task_id": "t-1",
                       "tool_use_id": "tu-1", "status": "running",
                       "started_at": "s1", "updated_at": "u1",
                       "name": "research", "result": {"ok": True}})
    store.upsert_task({"instance_id": "i-1", "task_id": "t-1",
                       "tool_use_id": "tu-1", "status": "success",
                       "started_at": "s1", "updated_at": "u2",
                       "completed_at": "done", "name": "research",
                       "result": {"ok": True}})
    tasks = store.list_tasks("i-1")
    assert len(tasks) == 1
    task = tasks[0]
    assert task["task_id"] == "t-1"
    assert task["status"] == "success"
    assert task["result"] == {"ok": True}  # 自定义字段随 payload 保留
    assert "started_at" in task and "completed_at" in task


def test_list_tasks_empty(store):
    assert store.list_tasks("i-1") == []


# ---------------------------------------------------------------- approvals

def test_upsert_approval_and_list_pending(store):
    store.upsert_approval({"instance_id": "i-1", "request_id": "req-1",
                           "tool_name": "Bash", "description": "run cmd",
                           "input": {"command": "ls"}, "permission_suggestions": [],
                           "received_at": "r1", "status": "pending"})
    store.upsert_approval({"instance_id": "i-1", "request_id": "req-2",
                           "tool_name": "Edit", "description": "edit",
                           "input": {}, "permission_suggestions": [],
                           "received_at": "r2", "status": "pending"})
    store.upsert_approval({"instance_id": "i-1", "request_id": "req-1",
                           "tool_name": "Bash", "description": "run cmd",
                           "input": {"command": "ls"}, "permission_suggestions": [],
                           "received_at": "r1", "status": "allow"})
    pending = store.list_pending_approvals("i-1")
    assert [p["request_id"] for p in pending] == ["req-2"]
    # 幂等覆盖后旧审批仍在历史 (req-1 已为非 pending)
    assert pending[0]["tool_name"] == "Edit"


# ---------------------------------------------------------------- lifecycle

def test_ping_before_and_after_connect(tmp_path):
    s = create_storage("sqlite", db_path=str(tmp_path / "a.db"))
    assert s.ping() is False
    s.connect()
    s.migrate()
    assert s.ping() is True
    s.close()

def test_migrations_are_recorded(store):
    versions = store.list_applied_versions()
    assert versions  # 至少有初始版本
    assert max(versions) >= 1  # 初始 schema 迁移已应用
    # migrate 重跑幂等: 已应用版本不重复执行
    replayed = store.migrate()
    assert replayed == []