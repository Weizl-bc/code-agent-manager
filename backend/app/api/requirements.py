"""需求编排 API 路由."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status

from ..core.global_state import GlobalInstanceState
from ..core.instance_registry import InstanceNotFoundError
from ..models.instance import Instance
from ..models.requirement import REQUIREMENT_STATUSES
from ..services.plugin_renderer import PluginRenderError
from ..services.requirement_service import (
    ChildOwnershipError,
    RequirementConflictError,
    RequirementNotFoundError,
    RequirementService,
    RequirementValidationError,
)
from ..utils.threading_utils import start_daemon
from .schemas import (
    CreateChildInstanceRequest,
    CreateRequirementRequest,
    InstanceResponse,
    RequirementDetailResponse,
    RequirementResponse,
    RequirementsListResponse,
    RuntimeSnapshot,
    SendMessageRequest,
    UpdateRequirementRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/requirements", tags=["requirements"])

_service: RequirementService | None = None
_global_state: GlobalInstanceState | None = None


def set_requirement_service(service: RequirementService) -> None:
    global _service
    _service = service


def set_global_state(state: GlobalInstanceState | None) -> None:
    global _global_state
    _global_state = state


def _get_service() -> RequirementService:
    if _service is None:
        raise RuntimeError("RequirementService not initialized")
    return _service


def _instance_response(instance: Instance) -> InstanceResponse:
    if _global_state is not None and _global_state.has(instance.id):
        return InstanceResponse.from_instance(
            instance, _global_state.snapshot(instance.id)
        )
    return InstanceResponse.from_instance(instance)


def _requirement_response(requirement) -> RequirementResponse:
    service = _get_service()
    data = requirement.to_dict()
    data.pop("orchestrator_token_hash", None)
    aggregate = service.aggregate(requirement)
    for key in (
        "children_total",
        "children_active",
        "children_done",
        "children_failed",
        "children_cancelled",
        "worker_roles",
        "progress",
        "total_cost_usd",
        "pending_approval_count",
        "needs_resume",
        "orchestrator_running",
    ):
        data[key] = aggregate[key]
    return RequirementResponse(**data)


def _detail_response(requirement) -> RequirementDetailResponse:
    service = _get_service()
    data = requirement.to_dict()
    data.pop("orchestrator_token_hash", None)
    aggregate = service.aggregate(requirement)
    orchestrator = aggregate.pop("orchestrator")
    children = aggregate.pop("children")
    approvals = aggregate.pop("approvals")
    data.update(aggregate)
    # RequirementDetailResponse 通过 extra 字段接收编排/子实例/审批
    return RequirementDetailResponse(
        **data,
        orchestrator=_instance_response(orchestrator) if orchestrator else None,
        children=[_instance_response(child) for child in children],
        approvals=approvals,
    )


def _handle_error(exc: Exception) -> HTTPException:
    if isinstance(exc, RequirementNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, RequirementConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, RequirementValidationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    if isinstance(exc, ChildOwnershipError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return HTTPException(status_code=500, detail=str(exc))


def _require(requirement_id: str):
    try:
        return _get_service().get(requirement_id)
    except RequirementNotFoundError as exc:
        raise _handle_error(exc)


# ------------------------------------------------------------------ CRUD

@router.post("", status_code=status.HTTP_201_CREATED, response_model=RequirementResponse)
async def create_requirement(req: CreateRequirementRequest) -> RequirementResponse:
    try:
        # 多仓库浅克隆是阻塞 I/O, 不能占住事件循环
        requirement = await asyncio.to_thread(
            _get_service().create,
            title=req.title,
            description=req.description,
            project_path=None,
            git_url=None,
            git_branch=None,
            git_repos=[repo.model_dump() for repo in req.git_repos],
            permission_mode=req.permission_mode,
            model=req.model,
            provider_id=req.provider_id,
            skills=req.skills,
            max_children=req.max_children,
            auto_start=req.auto_start,
            background=req.background,
        )
    except Exception as exc:
        raise _handle_error(exc) from exc
    if req.background:
        start_daemon(
            name=f"cam-req-provision-{requirement.id[:8]}",
            target=_get_service().provision,
            args=(requirement.id,),
            kwargs={"auto_start": req.auto_start},
        )
    return _requirement_response(requirement)


@router.post("/{requirement_id}/provision", response_model=RequirementResponse)
async def retry_provision(requirement_id: str) -> RequirementResponse:
    """重试后台准备需求工作区 (克隆失败/服务重启后使用)."""
    try:
        requirement = await asyncio.to_thread(
            _get_service().retry_provision, requirement_id
        )
    except Exception as exc:
        raise _handle_error(exc) from exc
    start_daemon(
        name=f"cam-req-provision-{requirement.id[:8]}",
        target=_get_service().provision,
        args=(requirement.id,),
    )
    return _requirement_response(requirement)


@router.get("", response_model=RequirementsListResponse)
async def list_requirements(
    q: str | None = Query(default=None, max_length=100),
    req_status: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> RequirementsListResponse:
    if req_status is not None and req_status not in REQUIREMENT_STATUSES:
        raise HTTPException(status_code=422, detail=f"非法需求状态: {req_status}")
    items = _get_service().list()
    needle = (q or "").strip().lower()
    if needle:
        items = [
            item
            for item in items
            if needle in item.title.lower()
            or needle in item.id.lower()
            or needle in (item.description or "").lower()
        ]
    if req_status:
        items = [item for item in items if item.status == req_status]
    items.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
    total = len(items)
    start = (page - 1) * page_size
    window = items[start : start + page_size]
    return RequirementsListResponse(
        items=[_requirement_response(item) for item in window],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{requirement_id}", response_model=RequirementDetailResponse)
async def get_requirement(requirement_id: str) -> RequirementDetailResponse:
    requirement = _require(requirement_id)
    return _detail_response(requirement)


@router.patch("/{requirement_id}", response_model=RequirementResponse)
async def patch_requirement(
    requirement_id: str, req: UpdateRequirementRequest
) -> RequirementResponse:
    try:
        requirement = _get_service().update(
            requirement_id, title=req.title, description=req.description
        )
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _requirement_response(requirement)


@router.patch("/{requirement_id}", response_model=RequirementResponse)
async def update_requirement(
    requirement_id: str, req: UpdateRequirementRequest
) -> RequirementResponse:
    try:
        requirement = _get_service().update(
            requirement_id, title=req.title, description=req.description
        )
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _requirement_response(requirement)


# -------------------------------------------------------------- lifecycle

@router.post("/{requirement_id}/start", response_model=RequirementResponse)
async def start_requirement(requirement_id: str) -> RequirementResponse:
    try:
        requirement = await asyncio.to_thread(_get_service().start, requirement_id)
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _requirement_response(requirement)


@router.post("/{requirement_id}/resume", response_model=RequirementResponse)
async def resume_requirement(requirement_id: str) -> RequirementResponse:
    try:
        requirement = await asyncio.to_thread(_get_service().resume, requirement_id)
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _requirement_response(requirement)


@router.post("/{requirement_id}/cancel", response_model=RequirementResponse)
async def cancel_requirement(requirement_id: str) -> RequirementResponse:
    try:
        requirement = await asyncio.to_thread(_get_service().cancel, requirement_id)
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _requirement_response(requirement)


@router.post("/{requirement_id}/complete", response_model=RequirementResponse)
async def complete_requirement(requirement_id: str) -> RequirementResponse:
    try:
        requirement = await asyncio.to_thread(_get_service().complete, requirement_id)
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _requirement_response(requirement)


@router.post("/{requirement_id}/reopen", response_model=RequirementResponse)
async def reopen_requirement(requirement_id: str) -> RequirementResponse:
    try:
        requirement = await asyncio.to_thread(_get_service().reopen, requirement_id)
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _requirement_response(requirement)


@router.delete("/{requirement_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_requirement(
    requirement_id: str, cascade: bool = Query(default=False)
) -> None:
    try:
        await asyncio.to_thread(
            _get_service().delete, requirement_id, cascade=cascade
        )
    except Exception as exc:
        raise _handle_error(exc) from exc


# --------------------------------------------------------------- children

@router.post(
    "/{requirement_id}/children",
    status_code=status.HTTP_201_CREATED,
    response_model=InstanceResponse,
)
async def create_child(
    requirement_id: str, req: CreateChildInstanceRequest
) -> InstanceResponse:
    try:
        instance = await asyncio.to_thread(
            _get_service().create_child,
            requirement_id,
            name=req.name,
            project_path=req.project_path,
            git_url=req.git_url,
            git_branch=req.git_branch,
            permission_mode=req.permission_mode,
            model=req.model,
            skills=req.skills,
            provider_id=req.provider_id,
            worker_role=req.worker_role,
            task_brief=req.task_brief,
        )
    except PluginRenderError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise _handle_error(exc) from exc
    return _instance_response(instance)


@router.get("/{requirement_id}/children", response_model=list[InstanceResponse])
async def list_children(requirement_id: str) -> list[InstanceResponse]:
    requirement = _require(requirement_id)
    return [_instance_response(child) for child in _get_service().list_children(requirement.id)]


# ---------------------------------------------------------- runtime views

@router.get("/{requirement_id}/approvals")
async def list_approvals(requirement_id: str) -> list[dict[str, Any]]:
    requirement = _require(requirement_id)
    return _get_service().aggregate(requirement)["approvals"]


@router.get("/{requirement_id}/events")
async def list_events(
    requirement_id: str,
    after: int = Query(default=0, ge=0),
    limit: int | None = Query(default=None, ge=1, le=500),
) -> list[dict[str, Any]]:
    return _get_service().query_events(requirement_id, after=after, limit=limit)


@router.post("/{requirement_id}/messages", response_model=RuntimeSnapshot)
async def send_orchestrator_message(
    requirement_id: str, req: SendMessageRequest
) -> RuntimeSnapshot:
    requirement = _require(requirement_id)
    images = [img.model_dump() for img in req.images] if req.images else None
    try:
        snapshot = _get_service().send_orchestrator_message(
            requirement_id, text=req.text, mode=req.mode, images=images
        )
    except Exception as exc:
        raise _handle_error(exc) from exc
    orchestrator = _get_service().aggregate(requirement)["orchestrator"]
    instance_status = orchestrator.status.value if orchestrator else "stopped"
    return RuntimeSnapshot(
        instance_id=orchestrator.id if orchestrator else "",
        status=instance_status,
        **snapshot,
    )


@router.get("/{requirement_id}/messages")
async def list_orchestrator_messages(
    requirement_id: str,
    after: int = Query(default=0, ge=0),
    limit: int | None = Query(default=None, ge=1, le=1000),
    tail: int | None = Query(default=None, ge=1, le=1000),
) -> list[dict[str, Any]]:
    _require(requirement_id)
    return _get_service().read_orchestrator_messages(
        requirement_id, after=after, limit=limit, tail=tail
    )
