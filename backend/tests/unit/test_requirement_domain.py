"""需求模型与 Store (SQLite) 的序列化/事件/迁移测试."""

from __future__ import annotations

import json

from app.models.instance import Instance
from app.models.requirement import Requirement


def test_requirement_model_defaults_and_roundtrip():
    requirement = Requirement(title="用户中心", description="前后端联调")
    assert requirement.status == "draft"
    assert requirement.default_permission_mode == "default"
    assert requirement.max_children == 8
    assert requirement.default_skills == []
    assert requirement.brief_sent_at is None

    data = requirement.to_dict()
    restored = Requirement.from_dict(data)
    assert restored.id == requirement.id
    assert restored.title == "用户中心"
    assert restored.created_at == requirement.created_at
    assert restored.default_skills == []


def test_requirement_from_dict_defaults_for_old_rows():
    restored = Requirement.from_dict(
        {
            "id": "r1",
            "title": "旧需求",
            "created_at": "2026-01-01T00:00:00+00:00",
            "updated_at": "2026-01-01T00:00:00+00:00",
        }
    )
    assert restored.status == "draft"
    assert restored.default_permission_mode == "default"
    assert restored.max_children == 8
    assert restored.default_skills == []


def test_instance_requirement_fields_roundtrip():
    instance = Instance(
        name="backend",
        project_path="/tmp/be",
        requirement_id="r1",
        parent_instance_id="o1",
        instance_role="worker",
        worker_role="backend",
        task_status="assigned",
        task_brief="实现接口",
    )
    restored = Instance.from_dict(instance.to_dict())
    assert restored.requirement_id == "r1"
    assert restored.parent_instance_id == "o1"
    assert restored.instance_role == "worker"
    assert restored.worker_role == "backend"
    assert restored.task_status == "assigned"
    assert restored.task_brief == "实现接口"


def test_instance_from_old_dict_defaults():
    restored = Instance.from_dict(
        {"id": "i1", "name": "legacy", "project_path": "/p", "status": "idle",
         "created_at": "2026-01-01T00:00:00+00:00"}
    )
    assert restored.requirement_id is None
    assert restored.instance_role == "standalone"
    assert restored.task_status == "none"


def test_sqlite_requirement_store_crud_and_events(sqlite_store):
    requirement = Requirement(title="需求 A", workspace_path="/tmp/a")
    sqlite_store.upsert_requirement(requirement.to_dict())

    row = sqlite_store.get_requirement(requirement.id)
    assert row is not None
    assert row["title"] == "需求 A"
    assert row["default_skills"] == []

    requirement.plan = "## 计划"
    requirement.touch()
    sqlite_store.upsert_requirement(requirement.to_dict())
    assert sqlite_store.get_requirement(requirement.id)["plan"] == "## 计划"

    assert sqlite_store.append_requirement_event(
        requirement.id, "created", {"title": "需求 A"}, "2026-01-01T00:00:00+00:00"
    ) == 1
    assert sqlite_store.append_requirement_event(
        requirement.id, "plan_updated", {"chars": 5}, "2026-01-01T00:00:01+00:00"
    ) == 2
    events = sqlite_store.query_requirement_events(requirement.id)
    assert [event["type"] for event in events] == ["created", "plan_updated"]
    assert events[0]["title"] == "需求 A"
    assert sqlite_store.max_requirement_event_seq(requirement.id) == 2

    all_rows = sqlite_store.list_requirements()
    assert [item["id"] for item in all_rows] == [requirement.id]
    sqlite_store.delete_requirement_events(requirement.id)
    assert sqlite_store.query_requirement_events(requirement.id) == []
    sqlite_store.delete_requirement(requirement.id)
    assert sqlite_store.get_requirement(requirement.id) is None


def test_sqlite_instance_new_columns_roundtrip(sqlite_store):
    instance = Instance(
        name="worker",
        project_path="/tmp/w",
        requirement_id="r1",
        parent_instance_id="o1",
        instance_role="worker",
        worker_role="frontend",
        task_status="pending",
        task_brief="实现页面",
    )
    sqlite_store.upsert_instance(instance.to_dict())
    row = sqlite_store.get_instance(instance.id)
    assert row["requirement_id"] == "r1"
    assert row["parent_instance_id"] == "o1"
    assert row["instance_role"] == "worker"
    assert row["worker_role"] == "frontend"
    assert row["task_status"] == "pending"
    assert row["task_brief"] == "实现页面"


def test_requirement_token_lookup(sqlite_store):
    requirement = Requirement(title="token", orchestrator_token_hash="abc123")
    sqlite_store.upsert_requirement(requirement.to_dict())
    row = sqlite_store.get_requirement_by_token_hash("abc123")
    assert row is not None and row["id"] == requirement.id
    assert sqlite_store.get_requirement_by_token_hash("nope") is None


def test_requirement_git_repos_roundtrip(sqlite_store):
    repos = [{"url": "https://example.com/a.git", "branch": "main", "name": "a", "path": "/tmp/a"}]
    requirement = Requirement(title="multi-repo", git_repos=repos)
    sqlite_store.upsert_requirement(requirement.to_dict())
    row = sqlite_store.get_requirement(requirement.id)
    assert row["git_repos"] == repos
    assert Requirement.from_dict(row).git_repos == repos


def test_requirement_default_skills_stored_as_json(sqlite_store):
    requirement = Requirement(title="skills", default_skills=["a", "b"])
    sqlite_store.upsert_requirement(requirement.to_dict())
    # 直接验证落库为 JSON 文本
    row = sqlite_store._execute(
        "SELECT default_skills FROM requirements WHERE id = ?", (requirement.id,)
    ).fetchone()
    assert json.loads(row["default_skills"]) == ["a", "b"]
