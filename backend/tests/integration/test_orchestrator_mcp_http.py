"""HTTP MCP 端到端: uvicorn + Claude 同款 streamable HTTP 客户端.

验证 Bearer 鉴权中间件、contextvar 调用方传递、session manager 生命周期与工具调用。
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from contextlib import asynccontextmanager

import pytest
import uvicorn
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app.core.global_state import GlobalInstanceState
from app.services.orchestrator_mcp import build_mcp_app
from app.services.requirement_service import RequirementService
from tests.requirement_fakes import FakeMessaging, FakePM


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _wait_started(server: uvicorn.Server, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.started:
            return
        if server.should_exit:
            raise RuntimeError("uvicorn 启动失败")
        time.sleep(0.05)
    raise TimeoutError("uvicorn 启动超时")


@pytest.mark.integration
def test_mcp_http_roundtrip(sqlite_store, tmp_path):
    pm = FakePM(sqlite_store)
    messaging = FakeMessaging()
    state = GlobalInstanceState()
    service = RequirementService(
        store=sqlite_store,
        process_manager=pm,
        state=state,
        mcp_config_dir=str(tmp_path / "mcp"),
        mcp_url="http://127.0.0.1:1/mcp/orchestrator",
        messaging=messaging,
        model_resolver=lambda raw: raw or "model-default",
        repos_dir=str(tmp_path / "repos"),
    )
    pm.set_launch_options_resolver(service.launch_options_for)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    requirement = service.create(
        title="HTTP MCP",
        description="",
        project_path=str(workspace),
        git_url=None,
        git_branch=None,
        permission_mode="default",
        model=None,
        provider_id=None,
        skills=[],
        max_children=2,
    )
    requirement = service.start(requirement.id)
    config_path = pm.created[0]["launch_extras"]["mcp_config"]
    token = json.loads(open(config_path, encoding="utf-8").read())["mcpServers"]["cam"]["headers"]["Authorization"].split(" ")[1]

    mcp_app, mcp_server = build_mcp_app(service)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        cm = mcp_server.session_manager.run()
        await cm.__aenter__()
        try:
            yield
        finally:
            await cm.__aexit__(None, None, None)

    app = FastAPI(lifespan=lifespan)
    app.mount("/mcp", mcp_app)

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_started(server)

    async def run_client():
        http_client = create_mcp_http_client(
            headers={"Authorization": f"Bearer {token}"}
        )
        async with http_client:
            async with streamable_http_client(
                f"http://127.0.0.1:{port}/mcp/orchestrator",
                http_client=http_client,
            ) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    names = {tool.name for tool in tools.tools}
                    assert {
                        "get_requirement",
                        "list_children",
                        "send_task",
                        "watch_children",
                        "get_child_output",
                        "update_child_task",
                        "update_plan",
                        "finish_requirement",
                    } <= names
                    result = await session.call_tool("get_requirement", {})
                    assert result.is_error is not True
                    payload = result.structured_content or json.loads(
                        result.content[0].text
                    )
                    assert payload["title"] == "HTTP MCP"
                    assert payload["status"] == "planning"

    try:
        asyncio.run(run_client())
    finally:
        server.should_exit = True
        thread.join(timeout=10)
