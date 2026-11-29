"""CAM 编排控制面 — HTTP MCP 8 个工具 + Bearer capability 鉴权."""

from __future__ import annotations

import contextvars
import logging
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..models.requirement import Requirement
from .requirement_service import RequirementService

logger = logging.getLogger(__name__)

#: 当前 HTTP 请求认证出的需求 id (中间件写入, 工具读取)
_caller_requirement: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "cam_orchestrator_requirement", default=None
)

INSTRUCTIONS = (
    "CAM 需求编排控制面。你只能操作当前需求及其子实例；"
    "工具会校验归属，越权调用会返回错误。"
)


class BearerAuthMiddleware:
    """校验 Authorization: Bearer <capability token>, 并把需求 id 写入 contextvar."""

    def __init__(self, app: ASGIApp, service: RequirementService) -> None:
        self._app = app
        self._service = service

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        authorization = headers.get("authorization", "")
        scheme, _, token = authorization.partition(" ")
        requirement = None
        if scheme.lower() == "bearer" and token.strip():
            requirement = self._service.authenticate_token(token.strip())
        if requirement is None:
            response = JSONResponse(
                {"error": "unauthorized", "detail": "缺少或无效的编排 capability token"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        reset_token = _caller_requirement.set(requirement.id)
        try:
            await self._app(scope, receive, send)
        finally:
            _caller_requirement.reset(reset_token)


def _require_caller(service: RequirementService) -> Requirement:
    requirement_id = _caller_requirement.get()
    if not requirement_id:
        raise ValueError("未认证的编排调用")
    return service.get(requirement_id)


def build_mcp_app(
    service: RequirementService,
) -> tuple[ASGIApp, MCPServer]:
    """构建 MCP Starlette 子应用 (挂载到 /mcp) 与 server (供 lifespan 启动)."""
    server = MCPServer(
        name="cam",
        title="Code Agent Manager Orchestrator",
        instructions=INSTRUCTIONS,
    )

    @server.tool(description="读取当前需求的标题、正文、状态、工作区、计划与默认配置")
    async def get_requirement() -> dict[str, Any]:
        return service.mcp_get_requirement(_require_caller(service))

    @server.tool(description="列出当前需求下的子实例 (id/角色/运行状态/任务状态/成本/审批/最近结果)")
    async def list_children() -> dict[str, Any]:
        return {"children": service.mcp_list_children(_require_caller(service))}

    @server.tool(description="给指定子实例下发任务；mode=queue 时若子实例正忙则排队")
    async def send_task(
        child_id: str,
        task: str,
        mode: str = "queue",
    ) -> dict[str, Any]:
        return service.mcp_send_task(
            _require_caller(service), child_id=child_id, task=task, mode=mode
        )

    @server.tool(
        description=(
            "一次性订阅子实例完成/崩溃事件。注册后请结束本轮；已结束的子实例会直接出现在 ended 中。"
        )
    )
    async def watch_children(
        child_ids: list[str] | None = None,
        timeout_seconds: int = 7200,
    ) -> dict[str, Any]:
        return service.mcp_watch_children(
            _require_caller(service), child_ids, timeout_seconds
        )

    @server.tool(description="读取子实例最近输出、最后 result、任务状态、待审批与 git 摘要")
    async def get_child_output(
        child_id: str,
        max_chars: int = 6000,
    ) -> dict[str, Any]:
        return service.mcp_get_child_output(
            _require_caller(service), child_id=child_id, max_chars=max_chars
        )

    @server.tool(description="更新子任务状态: assigned/done/failed/cancelled")
    async def update_child_task(
        child_id: str,
        task_status: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        return service.mcp_update_child_task(
            _require_caller(service),
            child_id=child_id,
            task_status=task_status,
            note=note,
        )

    @server.tool(description="持久化需求拆解计划 (Markdown)")
    async def update_plan(plan_markdown: str) -> dict[str, Any]:
        return service.mcp_update_plan(_require_caller(service), plan=plan_markdown)

    @server.tool(description="提交验收 (outcome=review) 或判定失败 (outcome=failed)")
    async def finish_requirement(
        summary: str,
        outcome: str = "review",
    ) -> dict[str, Any]:
        return service.mcp_finish_requirement(
            _require_caller(service), summary=summary, outcome=outcome
        )

    app = server.streamable_http_app(
        streamable_http_path="/orchestrator",
        # 本地回环 + capability token 已足够; 关闭 DNS rebinding 校验以免
        # 反向代理/测试客户端 Host 头不一致时被 421 拦截
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
        host="127.0.0.1",
    )
    return BearerAuthMiddleware(app, service), server
