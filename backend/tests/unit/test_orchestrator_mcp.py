"""MCP 控制面: capability 鉴权、工具调用与归属校验."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.routing import Mount

from app.core.global_state import GlobalInstanceState
from app.models.instance_status import InstanceStatus
from app.services import orchestrator_mcp
from app.services.orchestrator_mcp import build_mcp_app
from app.services.requirement_service import RequirementService
from tests.requirement_fakes import FakeMessaging, FakePM


def _call(server, name: str, arguments: dict):
    return _tool_payload(asyncio.run(server.call_tool(name, arguments)))


def _tool_payload(result):
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


@pytest.fixture
def setup(sqlite_store, tmp_path):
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
    workspace = tmp_path / "ws"
    workspace.mkdir()
    frontend = tmp_path / "fe"
    frontend.mkdir()
    requirement = service.create(
        title="MCP 测试",
        description="拆成前端",
        project_path=str(workspace),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=4,
    )
    requirement = service.start(requirement.id)
    child = service.create_child(
        requirement.id,
        name="前端",
        project_path=str(frontend),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        skills=[],
        provider_id=None,
        worker_role="frontend",
        task_brief=None,
    )
    config_path = pm.created[0]["launch_extras"]["mcp_config"]
    token = json.loads(open(config_path, encoding="utf-8").read())["mcpServers"]["cam"]["headers"]["Authorization"].split(" ")[1]
    _, server = build_mcp_app(service)
    return service, server, pm, messaging, requirement, child, token


def test_authenticate_token_accepts_only_live_orchestrator(setup):
    service, server, pm, messaging, requirement, child, token = setup
    assert service.authenticate_token(token).id == requirement.id
    assert service.authenticate_token("bad-token") is None

    orchestrator = pm.get_instance(requirement.orchestrator_instance_id)
    orchestrator.status = InstanceStatus.STOPPED
    assert service.authenticate_token(token) is None


def test_mcp_tools_operate_on_owned_children(setup):
    service, server, pm, messaging, requirement, child, token = setup
    token_var = orchestrator_mcp._caller_requirement.set(requirement.id)
    try:
        got = _call(server, "get_requirement", {})
        assert got["title"] == "MCP 测试"

        children = _call(server, "list_children", {})["children"]
        assert children[0]["id"] == child.id

        plan = _call(server, "update_plan", {"plan_markdown": "# 计划"})
        assert plan["ok"] is True
        assert service.get(requirement.id).plan == "# 计划"

        sent = _call(
            server,
            "send_task",
            {"child_id": child.id, "task": "实现登录页", "mode": "queue"},
        )
        assert sent["task_status"] == "assigned"
        assert pm.get_instance(child.id).task_status == "assigned"
        assert messaging.sent[-1]["text"] == "实现登录页"

        output = _call(
            server, "get_child_output", {"child_id": child.id, "max_chars": 1000}
        )
        assert output["last_assistant"] == "已完成后端接口"

        updated = _call(
            server,
            "update_child_task",
            {"child_id": child.id, "task_status": "done"},
        )
        assert updated["task_status"] == "done"

        finished = _call(
            server,
            "finish_requirement",
            {"summary": "完成", "outcome": "review"},
        )
        assert finished["status"] == "review"
    finally:
        orchestrator_mcp._caller_requirement.reset(token_var)


def test_mcp_rejects_cross_requirement_child(setup, tmp_path):
    service, server, pm, messaging, requirement, child, token = setup
    workspace2 = tmp_path / "ws2"
    workspace2.mkdir()
    other = service.create(
        title="另一个需求",
        description="",
        project_path=str(workspace2),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=4,
    )
    service.start(other.id)
    other_be = tmp_path / "other-be"
    other_be.mkdir()
    other_child = service.create_child(
        other.id,
        name="后端",
        project_path=str(other_be),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        skills=[],
        provider_id=None,
        worker_role="backend",
        task_brief=None,
    )
    token_var = orchestrator_mcp._caller_requirement.set(requirement.id)
    try:
        with pytest.raises(Exception):
            _call(
                server,
                "update_child_task",
                {"child_id": other_child.id, "task_status": "done"},
            )
    finally:
        orchestrator_mcp._caller_requirement.reset(token_var)


def test_mcp_http_requires_bearer(setup):
    service, server, pm, messaging, requirement, child, token = setup
    mcp_app, _ = build_mcp_app(service)
    app = Starlette(routes=[Mount("/mcp", app=mcp_app)])
    client = TestClient(app)
    response = client.post(
        "/mcp/orchestrator",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert response.status_code == 401
