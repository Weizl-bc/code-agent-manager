"""RequirementService 生命周期 / 子实例 / token 轮换 (假 ProcessManager)."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from app.models.instance_status import InstanceStatus
from app.services.requirement_service import (
    RequirementConflictError,
    RequirementService,
    RequirementValidationError,
)
from tests.requirement_fakes import FakeMessaging, FakePM


@pytest.fixture
def service(sqlite_store, tmp_path):
    pm = FakePM(sqlite_store)
    messaging = FakeMessaging()
    svc = RequirementService(
        store=sqlite_store,
        process_manager=pm,
        state=object(),  # 服务路径不直接读运行态
        mcp_config_dir=str(tmp_path / "mcp"),
        mcp_url="http://127.0.0.1:8000/mcp/orchestrator",
        messaging=messaging,
        model_resolver=lambda raw: raw or "model-default",
        repos_dir=str(tmp_path / "repos"),
    )
    pm.launch_resolver = svc.launch_options_for
    svc.test_pm = pm  # type: ignore[attr-defined]
    svc.test_messaging = messaging  # type: ignore[attr-defined]
    return svc


def _make_workspaces(tmp_path):
    root = tmp_path / "req"
    root.mkdir(exist_ok=True)
    frontend = tmp_path / "frontend"
    backend = tmp_path / "backend"
    frontend.mkdir(exist_ok=True)
    backend.mkdir(exist_ok=True)
    return root, frontend, backend


def _create(svc, tmp_path, **overrides):
    root, _, _ = _make_workspaces(tmp_path)
    params = dict(
        title="用户中心",
        description="前后端联调",
        project_path=str(root),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        provider_id="p1",
        skills=["demo"],
        max_children=8,
    )
    params.update(overrides)
    return svc.create(**params)


def test_start_creates_orchestrator_and_is_idempotent(service, tmp_path):
    requirement = _create(service, tmp_path)
    started = service.start(requirement.id)

    assert started.status == "planning"
    assert started.orchestrator_instance_id
    assert started.brief_sent_at is not None
    assert len(service.test_pm.created) == 1  # type: ignore[attr-defined]
    created = service.test_pm.created[0]  # type: ignore[attr-defined]
    assert created["instance_role"] == "orchestrator"
    assert created["requirement_id"] == requirement.id
    assert created["launch_extras"]["strict_mcp_config"] is True
    assert "mcp__cam__get_requirement" in created["launch_extras"]["allowed_tools"]
    assert "CAM_REQUIREMENT_START" in service.test_messaging.sent[0]["text"]  # type: ignore[attr-defined]

    # token 只存 hash, 明文只在 0600 config 中
    row = service._store.get_requirement(requirement.id)
    assert row["orchestrator_token_hash"]
    config_path = service.test_pm.created[0]["launch_extras"]["mcp_config"]  # type: ignore[attr-defined]
    config = json.loads(open(config_path, encoding="utf-8").read())
    token = config["mcpServers"]["cam"]["headers"]["Authorization"].split(" ")[1]
    assert token not in json.dumps(row, ensure_ascii=False)
    assert service.authenticate_token(token).id == requirement.id  # type: ignore[union-attr]

    # 幂等: 再次 start 不重复建实例/发 brief
    service.start(requirement.id)
    assert len(service.test_pm.created) == 1  # type: ignore[attr-defined]
    assert len(service.test_messaging.sent) == 1  # type: ignore[attr-defined]


def test_resume_rotates_token_and_sends_recovery_brief(service, tmp_path):
    requirement = _create(service, tmp_path)
    started = service.start(requirement.id)
    first_hash = service.get(requirement.id).orchestrator_token_hash
    first_config = service.test_pm.created[0]["launch_extras"]["mcp_config"]  # type: ignore[attr-defined]
    first_token = json.loads(open(first_config, encoding="utf-8").read())["mcpServers"]["cam"]["headers"]["Authorization"]

    orchestrator = service.test_pm.get_instance(started.orchestrator_instance_id)  # type: ignore[attr-defined]
    orchestrator.status = InstanceStatus.STOPPED
    service.test_pm.store.upsert_instance(orchestrator.to_dict())  # type: ignore[attr-defined]

    resumed = service.resume(requirement.id)
    assert resumed.orchestrator_instance_id == started.orchestrator_instance_id
    assert service.get(requirement.id).orchestrator_token_hash != first_hash
    assert "CAM_REQUIREMENT_RESUME" in service.test_messaging.sent[-1]["text"]  # type: ignore[attr-defined]
    new_config = service.test_pm.created[0]["launch_extras"]["mcp_config"]  # type: ignore[attr-defined]
    new_token = json.loads(open(new_config, encoding="utf-8").read())["mcpServers"]["cam"]["headers"]["Authorization"]
    assert new_token != first_token


def test_create_child_inherits_and_updates_requirement(service, tmp_path):
    requirement = _create(service, tmp_path)
    requirement = service.start(requirement.id)
    _, frontend, _ = _make_workspaces(tmp_path)

    child = service.create_child(
        requirement.id,
        name="前端",
        project_path=str(frontend),
        git_url=None,
        git_branch=None,
        permission_mode=None,
        model=None,
        skills=None,
        provider_id=None,
        worker_role="frontend",
        task_brief="实现页面",
    )
    assert child.requirement_id == requirement.id
    assert child.parent_instance_id == requirement.orchestrator_instance_id
    assert child.worker_role == "frontend"
    assert child.task_status == "assigned"  # 指定了初始 brief, 已直接发送
    assert child.model == "model-default"
    assert child.provider_id == "p1"
    assert child.skills == ["demo"]
    assert service.get(requirement.id).status == "running"
    assert any("CAM_CHILD_ADDED" in item["text"] for item in service.test_messaging.sent)  # type: ignore[attr-defined]


def test_same_repo_conflict_and_max_children(service, tmp_path):
    requirement = _create(service, tmp_path, max_children=1)
    service.start(requirement.id)
    _, frontend, backend = _make_workspaces(tmp_path)
    service.create_child(
        requirement.id, name="前端", project_path=str(frontend), git_url=None,
        git_branch=None, permission_mode=None, model=None, skills=None,
        provider_id=None, worker_role="frontend", task_brief=None,
    )
    with pytest.raises(RequirementConflictError):
        service.create_child(
            requirement.id, name="后端", project_path=str(backend), git_url=None,
            git_branch=None, permission_mode=None, model=None, skills=None,
            provider_id=None, worker_role="backend", task_brief=None,
        )

    requirement2 = _create(service, tmp_path, title="冲突需求", max_children=8)
    service.start(requirement2.id)
    service.create_child(
        requirement2.id, name="前端", project_path=str(frontend), git_url=None,
        git_branch=None, permission_mode=None, model=None, skills=None,
        provider_id=None, worker_role="frontend", task_brief=None,
    )
    with pytest.raises(RequirementValidationError):
        service.create_child(
            requirement2.id, name="后端", project_path=str(frontend), git_url=None,
            git_branch=None, permission_mode=None, model=None, skills=None,
            provider_id=None, worker_role="backend", task_brief=None,
        )


def test_cancel_complete_reopen(service, tmp_path):
    requirement = _create(service, tmp_path)
    service.start(requirement.id)
    _, frontend, _ = _make_workspaces(tmp_path)
    service.create_child(
        requirement.id, name="前端", project_path=str(frontend), git_url=None,
        git_branch=None, permission_mode=None, model=None, skills=None,
        provider_id=None, worker_role="frontend", task_brief=None,
    )

    service.mcp_finish_requirement(service.get(requirement.id), summary="完成", outcome="review")
    assert service.get(requirement.id).status == "review"
    service.complete(requirement.id)
    assert service.get(requirement.id).status == "completed"

    service.reopen(requirement.id)
    assert service.get(requirement.id).status == "running"

    service.cancel(requirement.id)
    assert service.get(requirement.id).status == "cancelled"
    assert len(service.test_pm.terminated) >= 2  # type: ignore[attr-defined]


def _make_repo(tmp_path, name: str) -> str:
    repo = tmp_path / name
    repo.mkdir()
    (repo / "README.md").write_text(name, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        ["git", "-c", "user.email=t@e.com", "-c", "user.name=t", "commit", "-q", "-m", "i"],
        cwd=repo,
        check=True,
    )
    return str(repo)


def test_multi_git_repos_workspace_and_delete_cleanup(service, tmp_path):
    repo_fe = _make_repo(tmp_path, "fe-repo")
    repo_be = _make_repo(tmp_path, "be-repo")
    requirement = service.create(
        title="多仓库需求",
        description="",
        project_path=None,
        git_url=None,
        git_branch=None,
        git_repos=[
            {"url": repo_fe, "branch": "main"},
            {"url": repo_be, "branch": "main"},
        ],
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=4,
    )
    assert len(requirement.git_repos) == 2
    paths = [repo["path"] for repo in requirement.git_repos]
    assert all(os.path.isdir(path) for path in paths)
    assert all(os.path.isdir(os.path.join(path, ".git")) for path in paths)
    assert os.path.commonpath([requirement.workspace_path, str(tmp_path / "repos")]) == os.path.abspath(str(tmp_path / "repos"))
    assert requirement.git_url == repo_fe

    service.delete(requirement.id, cascade=True)
    assert not os.path.exists(requirement.workspace_path)


def test_multi_git_repo_clone_failure_cleans_workspace(service, tmp_path):
    with pytest.raises(RequirementValidationError):
        service.create(
            title="坏仓库",
            description="",
            project_path=None,
            git_url=None,
            git_branch=None,
            git_repos=[{"url": str(tmp_path / "does-not-exist"), "branch": None}],
            permission_mode="default",
            model=None,
            provider_id=None,
            skills=[],
            max_children=4,
        )
    root = tmp_path / "repos" / "requirements"
    assert not root.exists() or list(root.iterdir()) == []


def test_async_requirement_provisioning(service, tmp_path):
    repo_fe = _make_repo(tmp_path, "fe-async")
    requirement = service.create(
        title="异步需求",
        description="",
        project_path=None,
        git_url=None,
        git_branch=None,
        git_repos=[{"url": repo_fe, "branch": "main"}],
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=4,
        background=True,
    )
    assert requirement.provisioning is True
    assert requirement.workspace_path == ""
    assert requirement.git_repos[0]["path"] is None

    # 准备中禁止启动/创建子实例
    with pytest.raises(RequirementConflictError):
        service.start(requirement.id)

    service.provision(requirement.id)
    ready = service.get(requirement.id)
    assert ready.provisioning is False
    assert ready.provision_error is None
    assert os.path.isdir(ready.workspace_path)
    assert os.path.isdir(ready.git_repos[0]["path"])
    assert any(event["type"] == "provisioned" for event in service.query_events(requirement.id))


def test_async_provision_failure_and_retry(service, tmp_path):
    requirement = service.create(
        title="坏仓库异步",
        description="",
        project_path=None,
        git_url=None,
        git_branch=None,
        git_repos=[{"url": str(tmp_path / "missing-repo"), "branch": None}],
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=4,
        background=True,
    )
    service.provision(requirement.id)
    failed = service.get(requirement.id)
    assert failed.provisioning is False
    assert failed.provision_error
    assert any(event["type"] == "provision_failed" for event in service.query_events(requirement.id))
    with pytest.raises(RequirementConflictError):
        service.start(requirement.id)

    retried = service.retry_provision(requirement.id)
    assert retried.provisioning is True
    assert retried.provision_error is None


def test_recover_interrupted_provisioning(service, tmp_path):
    requirement = service.create(
        title="中断准备",
        description="",
        project_path=None,
        git_url=None,
        git_branch=None,
        git_repos=[{"url": _make_repo(tmp_path, "recover-repo"), "branch": "main"}],
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=4,
        background=True,
    )
    assert service.recover_interrupted_provisioning() == 1
    recovered = service.get(requirement.id)
    assert recovered.provisioning is False
    assert "服务重启" in (recovered.provision_error or "")


def test_complete_rejects_draft(service, tmp_path):
    requirement = _create(service, tmp_path)
    with pytest.raises(RequirementConflictError):
        service.complete(requirement.id)


def test_delete_requires_cascade(service, tmp_path):
    requirement = _create(service, tmp_path)
    requirement = service.start(requirement.id)
    orchestrator_id = requirement.orchestrator_instance_id
    _, frontend, _ = _make_workspaces(tmp_path)
    service.create_child(
        requirement.id, name="前端", project_path=str(frontend), git_url=None,
        git_branch=None, permission_mode=None, model=None, skills=None,
        provider_id=None, worker_role="frontend", task_brief=None,
    )
    with pytest.raises(RequirementConflictError):
        service.delete(requirement.id)
    service.delete(requirement.id, cascade=True)
    with pytest.raises(Exception):
        service.get(requirement.id)
    assert len(service.test_pm.purged) == 2  # type: ignore[attr-defined]
    assert not os.path.exists(os.path.join(str(tmp_path / "mcp"), f"{orchestrator_id}.json"))
