"""InstanceRegistry 注入 store 后的读写同步测试.

覆盖注册/状态更新写入库、unregister 仅清内存而 purge 连库删除的语义,
以及未注入 store 时的纯内存行为保持不变。
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.core.instance_registry import InstanceNotFoundError, InstanceRegistry
from app.models.instance_status import InstanceStatus
from app.models.instance import Instance


def make_instance(instance_id: str = "i-1") -> Instance:
    return Instance(
        id=instance_id,
        name="demo",
        project_path="/tmp/proj",
        permission_mode="default",
        model=None,
        session_id=None,
        created_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        status=InstanceStatus.IDLE,
    )


def test_register_persists_to_store(sqlite_registry, sqlite_store):
    sqlite_registry.register(make_instance())
    row = sqlite_store.get_instance("i-1")
    assert row is not None
    assert row["id"] == "i-1"
    assert row["status"] == "idle"
    assert row["name"] == "demo"


def test_register_without_store_is_memory_only(registry):
    registry.register(make_instance())
    assert registry.count() == 1
    # 无 store 注入时单写代码路径与旧行为等价
    assert registry.get("i-1").name == "demo"


def test_update_status_persists(sqlite_registry, sqlite_store):
    sqlite_registry.register(make_instance())
    sqlite_registry.update_status("i-1", InstanceStatus.RUNNING)
    assert sqlite_registry.get("i-1").status == InstanceStatus.RUNNING
    row = sqlite_store.get_instance("i-1")
    assert row["status"] == "running"


def test_update_persists_custom_mutation(sqlite_registry, sqlite_store):
    sqlite_registry.register(make_instance())
    updated = sqlite_registry.update("i-1", lambda i: setattr(i, "model", "claude-sonnet-5"))
    assert updated.model == "claude-sonnet-5"
    assert sqlite_store.get_instance("i-1")["model"] == "claude-sonnet-5"


def test_unregister_keeps_db_record(sqlite_registry, sqlite_store):
    sqlite_registry.register(make_instance())
    sqlite_registry.unregister("i-1")
    assert sqlite_registry.count() == 0
    with pytest.raises(InstanceNotFoundError):
        sqlite_registry.get("i-1")
    # DB 记录保留 (供历史审计)
    assert sqlite_store.get_instance("i-1") is not None


def test_purge_deletes_db_record(sqlite_registry, sqlite_store):
    sqlite_registry.register(make_instance())
    sqlite_registry.purge("i-1")
    assert sqlite_store.get_instance("i-1") is None
    with pytest.raises(InstanceNotFoundError):
        sqlite_registry.purge("i-1")


def test_register_same_id_overwrites_db_row(sqlite_registry, sqlite_store):
    sqlite_registry.register(make_instance("i-1"))
    sqlite_registry.register(make_instance("i-1"))
    assert sqlite_registry.count() == 1
    rows = sqlite_store.list_instances()
    assert len(rows) == 1


def test_list_by_status_uses_in_memory_view(sqlite_registry):
    a = make_instance("i-1")
    b = make_instance("i-2")
    sqlite_registry.register(a)
    sqlite_registry.register(b)
    sqlite_registry.update_status("i-2", InstanceStatus.RUNNING)
    running = sqlite_registry.list_by_status(InstanceStatus.RUNNING)
    assert [i.id for i in running] == ["i-2"]


def test_register_persists_skills(sqlite_registry, sqlite_store):
    instance = make_instance()
    instance.skills = ["code-review", "cam-demo"]
    sqlite_registry.register(instance)
    assert sqlite_store.get_instance("i-1")["skills"] == ["code-review", "cam-demo"]


def test_status_update_keeps_skills(sqlite_registry, sqlite_store):
    """状态流转走整行 upsert, 挂载集不能被顺手清掉 (挂载与运行状态正交)."""
    instance = make_instance()
    instance.skills = ["code-review"]
    sqlite_registry.register(instance)

    sqlite_registry.update_status("i-1", InstanceStatus.RUNNING)
    sqlite_registry.update("i-1", lambda i: setattr(i, "session_id", "s-1"))

    assert sqlite_store.get_instance("i-1")["skills"] == ["code-review"]