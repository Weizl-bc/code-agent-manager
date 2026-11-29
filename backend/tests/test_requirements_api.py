"""需求 API 路由测试 (隔离 service/global_state, 不依赖真实 app 单例)."""

from __future__ import annotations

import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import requirements as requirements_api
from app.core.global_state import GlobalInstanceState
from app.services.requirement_service import RequirementService
from tests.requirement_fakes import FakeMessaging, FakePM


@pytest.fixture
def client(sqlite_store, tmp_path):
    pm = FakePM(sqlite_store)
    messaging = FakeMessaging()
    state = GlobalInstanceState()
    service = RequirementService(
        store=sqlite_store,
        process_manager=pm,
        state=state,
        mcp_config_dir=str(tmp_path / "mcp"),
        mcp_url="http://127.0.0.1:8000/mcp/orchestrator",
        messaging=messaging,
        model_resolver=lambda raw: raw or "model-default",
        repos_dir=str(tmp_path / "repos"),
    )
    pm.set_launch_options_resolver(service.launch_options_for)
    requirements_api.set_requirement_service(service)
    requirements_api.set_global_state(state)

    app = FastAPI()
    app.include_router(requirements_api.router)
    return TestClient(app), service, pm, messaging, tmp_path


def _make_git_repo(tmp_path, name: str) -> str:
    repo = tmp_path / name
    repo.mkdir(exist_ok=True)
    (repo / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=test@example.com", "-c", "user.name=test",
         "commit", "-q", "-m", "init"],
        cwd=repo,
        check=True,
    )
    return str(repo)


def _create(client, tmp_path, repo_count: int = 1):
    repos = [
        {"url": _make_git_repo(tmp_path, f"repo{i}"), "branch": "main"}
        for i in range(repo_count)
    ]
    response = client.post(
        "/api/requirements",
        json={
            "title": "API 需求",
            "description": "描述",
            "git_repos": repos,
            "permission_mode": "default",
            "model": "model-x",
            "max_children": 4,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_list_detail_start_and_messages(client, tmp_path):
    http, service, pm, messaging, _ = client
    requirement = _create(http, tmp_path, repo_count=2)
    assert requirement["status"] == "draft"
    assert requirement["default_model"] == "model-x"
    assert len(requirement["git_repos"]) == 2
    assert all(repo["path"] for repo in requirement["git_repos"])

    listing = http.get("/api/requirements").json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == requirement["id"]

    started = http.post(f"/api/requirements/{requirement['id']}/start")
    assert started.status_code == 200, started.text
    detail = http.get(f"/api/requirements/{requirement['id']}").json()
    assert detail["status"] == "planning"
    assert detail["orchestrator"]["instance_role"] == "orchestrator"
    assert detail["orchestrator_running"] is True

    sent = http.post(
        f"/api/requirements/{requirement['id']}/messages",
        json={"text": "请继续", "mode": "queue"},
    )
    assert sent.status_code == 200, sent.text
    assert sent.json()["instance_id"] == detail["orchestrator"]["id"]
    assert messaging.sent[-1]["text"] == "请继续"

    messages = http.get(f"/api/requirements/{requirement['id']}/messages")
    assert messages.status_code == 200 and messages.json() == []

    events = http.get(f"/api/requirements/{requirement['id']}/events").json()
    assert [event["type"] for event in events][:2] == ["created", "orchestrator_spawned"]


def test_child_creation_and_filters(client, tmp_path):
    http, service, pm, messaging, _ = client
    requirement = _create(http, tmp_path)
    http.post(f"/api/requirements/{requirement['id']}/start")

    frontend = tmp_path / "fe"
    frontend.mkdir()
    response = http.post(
        f"/api/requirements/{requirement['id']}/children",
        json={
            "name": "前端",
            "project_path": str(frontend),
            "permission_mode": "default",
            "model": "model-x",
            "worker_role": "frontend",
        },
    )
    assert response.status_code == 201, response.text
    child = response.json()
    assert child["requirement_id"] == requirement["id"]
    assert child["worker_role"] == "frontend"
    assert child["task_status"] == "pending"

    children = http.get(f"/api/requirements/{requirement['id']}/children").json()
    assert [item["id"] for item in children] == [child["id"]]

    detail = http.get(f"/api/requirements/{requirement['id']}").json()
    assert detail["children_total"] == 1
    assert detail["children_active"] == 1
    assert detail["worker_roles"] == ["frontend"]
    assert detail["status"] == "running"

    filtered = http.get("/api/requirements", params={"status": "running"}).json()
    assert filtered["total"] == 1
    none = http.get("/api/requirements", params={"q": "不存在的需求"}).json()
    assert none["total"] == 0


def test_conflicts_and_delete(client, tmp_path):
    http, service, pm, messaging, _ = client
    requirement = _create(http, tmp_path)
    http.post(f"/api/requirements/{requirement['id']}/start")

    frontend = tmp_path / "fe"
    frontend.mkdir()
    payload = {
        "name": "前端",
        "project_path": str(frontend),
        "permission_mode": "default",
        "model": "model-x",
        "worker_role": "frontend",
    }
    assert http.post(
        f"/api/requirements/{requirement['id']}/children", json=payload
    ).status_code == 201

    conflict = http.post(f"/api/requirements/{requirement['id']}/children", json=payload)
    assert conflict.status_code == 422

    assert http.delete(f"/api/requirements/{requirement['id']}").status_code == 409
    assert http.delete(
        f"/api/requirements/{requirement['id']}", params={"cascade": True}
    ).status_code == 204
    assert http.get(f"/api/requirements/{requirement['id']}").status_code == 404


def test_async_requirement_create_returns_and_provisions(client, tmp_path):
    import time

    http, service, pm, messaging, _ = client
    repo = _make_git_repo(tmp_path, "async-repo")
    response = http.post(
        "/api/requirements",
        json={
            "title": "异步 API 需求",
            "git_repos": [{"url": repo, "branch": "main"}],
            "permission_mode": "default",
            "model": "model-x",
            "background": True,
        },
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["provisioning"] is True
    assert created["workspace_path"] == ""

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        detail = http.get(f"/api/requirements/{created['id']}").json()
        if not detail["provisioning"]:
            break
        time.sleep(0.05)
    assert detail["provisioning"] is False
    assert detail["provision_error"] is None
    assert detail["workspace_path"]
    assert detail["git_repos"][0]["path"]


def test_requirement_requires_git_repos(client, tmp_path):
    http, service, pm, messaging, _ = client
    response = http.post(
        "/api/requirements",
        json={"title": "no repo", "permission_mode": "default"},
    )
    assert response.status_code == 422
    empty = http.post(
        "/api/requirements",
        json={"title": "empty", "git_repos": [], "permission_mode": "default"},
    )
    assert empty.status_code == 422


def test_complete_requires_review_or_running(client, tmp_path):
    http, service, pm, messaging, _ = client
    requirement = _create(http, tmp_path)
    conflict = http.post(f"/api/requirements/{requirement['id']}/complete")
    assert conflict.status_code == 409
