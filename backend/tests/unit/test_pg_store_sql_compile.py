"""PgStore 离线 SQL 编译校验 (不连库).

PG 无法在测试环境真正起实例, 因此这里的策略是把 `_execute` 替换为记录器,
对每个写方法断言: 发出的 SQL 符合预期形状 (正确表名 / 占位符 / ON CONFLICT
主键), 且参数已被正确序列化 (JSON 字段预编码)。这约束了 upsert 幂等性与
跨方言一致性, 防止库间行为分叉。
"""

from __future__ import annotations

import json

import pytest

from app.storage.base import create_storage
from app.storage.pg_store import PgStore


@pytest.fixture
def recorder(monkeypatch):
    """返回 (store, calls): calls 为 [(sql, params)] 列表."""
    store = create_storage("pgsql", pg_conninfo={
        "host": "127.0.0.1", "port": 5432, "dbname": "cam_test",
        "user": "u", "password": "x",
    })
    calls: list[tuple[str, tuple]] = []

    class _FakeCursor:
        """读方法依赖 fetchone/fetchall 的返回值; 提供最小桩避免空指针."""

        def fetchone(self):
            return {"m": 0, "c": 0}

        def fetchall(self):
            return []

    def _fake_execute(self, sql, params=()):
        calls.append((sql, params))
        return _FakeCursor()

    monkeypatch.setattr(PgStore, "_execute", _fake_execute)
    return store, calls


def test_factory_returns_pg_store():
    store = create_storage("pgsql", pg_conninfo={"host": "h"})
    assert isinstance(store, PgStore)
    assert store.dialect == "pgsql"


def test_upsert_instance_sql_shape(recorder):
    store, calls = recorder
    store.upsert_instance({"id": "i-1", "name": "n", "project_path": "/p",
                           "permission_mode": "default", "status": "idle",
                           "model": None, "session_id": None,
                           "created_at": "t1", "updated_at": "t1"})
    assert len(calls) == 1
    sql, params = calls[0]
    assert "INSERT INTO instances" in sql
    assert "ON CONFLICT (id) DO UPDATE" in sql
    assert params[0] == "i-1"


def test_append_event_sql_shape_and_json_encoding(recorder):
    store, calls = recorder
    store.append_event("i-1", {"seq": 3, "type": "assistant", "subtype": "text",
                               "created_at": "t1", "data": {"blocks": [{"t": "text", "x": "hi"}]}})
    sql, params = calls[0]
    assert "INSERT INTO events" in sql
    assert "ON CONFLICT (instance_id, seq) DO NOTHING" in sql
    # data 需在 PG 侧编码为 JSON 字符串
    data_param = params[-1]
    assert isinstance(data_param, str)
    decoded = json.loads(data_param)
    assert decoded["blocks"] == [{"t": "text", "x": "hi"}]
    # 事件键完整, 顺序稳定 (实例 id 在前, seq 紧随)
    assert params[0] == "i-1" and params[1] == 3


def _payload_param(params: tuple) -> dict:
    """从参数里找出 JSON 序列化后的 payload 并解码."""
    for p in params:
        if isinstance(p, str):
            try:
                decoded = json.loads(p)
            except json.JSONDecodeError:
                continue
            if isinstance(decoded, dict):
                return decoded
    raise AssertionError("未找到 JSON payload 参数")


def test_upsert_task_sql_shape(recorder):
    store, calls = recorder
    store.upsert_task({"instance_id": "i-1", "task_id": "t-1", "tool_use_id": "tu-1",
                       "status": "running", "started_at": "s", "updated_at": "u",
                       "name": "research"})
    sql, params = calls[0]
    assert "INSERT INTO tasks" in sql
    assert "ON CONFLICT (instance_id, task_id) DO UPDATE" in sql
    assert params[0] == "i-1" and params[1] == "t-1"
    # 自定义字段存入 payload, 参数序列化
    assert _payload_param(params)["name"] == "research"


def test_upsert_approval_sql_shape(recorder):
    store, calls = recorder
    store.upsert_approval({"instance_id": "i-1", "request_id": "req-1",
                           "tool_name": "Bash", "description": "d",
                           "input": {}, "permission_suggestions": [],
                           "received_at": "r", "status": "pending"})
    sql, params = calls[0]
    assert "INSERT INTO approvals" in sql
    assert "ON CONFLICT (instance_id, request_id) DO UPDATE" in sql
    assert params[0] == "i-1" and params[1] == "req-1"
    # input / permission_suggestions 独立序列化 (非 payload 表)
    assert "{}" in params or json.dumps({}) in params  # input 为空对象编码
    assert "[]" in params  # permission_suggestions 编码为空数组


def test_queries_use_instances_events_computed_values(recorder):
    store, calls = recorder
    # 读方法和写方法共用 _execute; 逐条清空调用记录后再断言
    calls.clear()
    store.get_instance("i-1")
    assert "FROM instances" in calls[0][0]
    assert calls[0][1] == ("i-1",)

    calls.clear()
    store.max_event_seq("i-1")
    assert "MAX(seq)" in calls[0][0]
    assert calls[0][1] == ("i-1",)

    calls.clear()
    store.list_pending_approvals("i-1")
    assert "approvals" in calls[0][0]
    assert "status" in calls[0][0]


def test_ping_returns_false_without_connect():
    store = PgStore({"host": "127.0.0.1"})
    assert store.ping() is False
    store.close()  # 未连接时 close 幂等


def test_close_is_idempotent():
    store = PgStore({"host": "127.0.0.1"})
    store.close()
    store.close()