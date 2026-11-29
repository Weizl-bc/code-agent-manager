"""对话通信 API 路由: 发送消息 / 审批处理 / 历史读取 / 权限切换 / 模型切换."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Query, status

from ..config.model_settings import get_model_settings
from ..core.global_state import GlobalInstanceState
from ..core.instance_registry import InstanceNotFoundError
from ..core.process_manager import ProcessManager
from ..services.approval_queue import ApprovalNotFoundError, DuplicateDecisionError
from ..services.communicator import (
    BusyError,
    ClosedCommunicatorError,
    InstanceCommunicator,
    QueuedMessageNotFoundError,
    SendingError,
    SteerTimeoutError,
    create_communicator,
    get_communicator_or_none,
)
from ..services.context_usage import ContextUsageRejectedError, ContextUsageTimeoutError
from ..services.messaging import MessagingService
from ..services.model_switch import ModelSwitchPendingError, ModelSwitchRejectedError
from .schemas import (
    CompactionsSnapshot,
    ContextUsageResponse,
    ResolveApprovalRequest,
    RuntimeSnapshot,
    SendMessageRequest,
    SetModelRequest,
    SetModelResponse,
    SetPermissionModeRequest,
    TaskSnapshot,
)

router = APIRouter(prefix="/api/instances", tags=["conversation"])

# Singletons — initialized in app lifespan (与 instances.py 同一套注入)
_process_manager: ProcessManager | None = None
_global_state: GlobalInstanceState | None = None
_messaging: MessagingService | None = None


def set_messaging(service: MessagingService | None) -> None:
    global _messaging
    _messaging = service


def set_process_manager(pm: ProcessManager) -> None:
    """Set the process manager instance (called on app startup)."""
    global _process_manager
    _process_manager = pm


def set_global_state(gs: GlobalInstanceState | None) -> None:
    """Set the global runtime-state store (called on app startup)."""
    global _global_state
    _global_state = gs


def _get_pm() -> ProcessManager:
    if _process_manager is None:
        raise RuntimeError("ProcessManager not initialized")
    return _process_manager


def _get_gs() -> GlobalInstanceState:
    if _global_state is None:
        raise RuntimeError("GlobalInstanceState not initialized")
    return _global_state


def _require_instance(instance_id: str):
    """实例必须存在, 否则 404."""
    try:
        return _get_pm().get_instance(instance_id)
    except InstanceNotFoundError:
        raise HTTPException(status_code=404, detail=f"实例不存在: {instance_id}")


def _ensure_communicator(instance_id: str) -> InstanceCommunicator:
    """取回既有通信器; 没有或已陈旧则基于存活进程惰性创建 (启动 reader/dispatcher).

    先校验进程仍在运行: 已终止/已停止的实例直接拒绝通信, 避免返回
    因 terminate 清理 (state 注销) 而失效的陈旧通信器。

    即便进程活着也要比对同一性: restart 只换了底层 Popen, 旧的 InstanceCommunicator
    仍残留在注册表里且绑着上代 (stdin 已被 _close_pipes 关掉的) 进程 —— 直接复用会
    触发"stdio 已关闭"。``is_bound_to`` 不一致即说明是上代通信器, 交给
    ``create_communicator`` 重建 (它内部会 close 掉旧的并登记新的)。
    """
    pm = _get_pm()
    proc = pm.get_process(instance_id)
    if proc is None or proc.poll() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="实例未在运行, 无法通信")
    comm = get_communicator_or_none(instance_id)
    if comm is not None and comm.is_bound_to(proc):
        return comm
    return create_communicator(instance_id, proc, _get_gs())


def _snapshot(instance_id: str, status_value: str) -> RuntimeSnapshot:
    """从全局运行态构造响应快照."""
    runtime = _get_gs().snapshot(instance_id)
    return RuntimeSnapshot(instance_id=instance_id, status=status_value, **runtime)


# ---------------------------------------------------------------- 指令下发

@router.post("/{instance_id}/messages", response_model=RuntimeSnapshot)
async def send_message(instance_id: str, req: SendMessageRequest) -> RuntimeSnapshot:
    """向指定实例发送一条用户消息 (send / queue / steer).

    steer 需要先中断当前轮再发送, 阻塞等 result (默认 15s), 必须搬出事件循环。
    """
    instance = _require_instance(instance_id)
    comm = _ensure_communicator(instance_id)
    images = [img.model_dump() for img in req.images] if req.images else None
    try:
        if req.mode == "steer":
            await asyncio.to_thread(comm.steer, req.text, images=images)
        else:
            await asyncio.to_thread(comm.send_message, req.text, mode=req.mode, images=images)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except BusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except SteerTimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc))
    except ClosedCommunicatorError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    except SendingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return _snapshot(instance_id, instance.status.value)


@router.post("/{instance_id}/interrupt", response_model=RuntimeSnapshot)
async def interrupt_turn(instance_id: str) -> RuntimeSnapshot:
    """中止当前对话轮次 (停止按钮).

    只结束本轮 (CLI 以 result/error_during_execution 收尾), 不结束进程;
    挂起审批与进行中的工具调用一并作废, 会话可继续发送新消息。
    """
    instance = _require_instance(instance_id)
    comm = _ensure_communicator(instance_id)
    try:
        comm.interrupt()
    except ClosedCommunicatorError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    except SendingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return _snapshot(instance_id, instance.status.value)


@router.delete("/{instance_id}/queue/{message_id}", response_model=RuntimeSnapshot)
async def cancel_queued_message(instance_id: str, message_id: str) -> RuntimeSnapshot:
    """取消一条尚未发送的排队消息."""
    instance = _require_instance(instance_id)
    comm = _ensure_communicator(instance_id)
    try:
        comm.cancel_queued_message(message_id)
    except QueuedMessageNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ClosedCommunicatorError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    return _snapshot(instance_id, instance.status.value)


@router.post("/{instance_id}/approvals/{request_id}/resolve", response_model=RuntimeSnapshot)
async def resolve_approval(
    instance_id: str, request_id: str, req: ResolveApprovalRequest
) -> RuntimeSnapshot:
    """对一个挂起审批做出 allow/deny 决定并回写 CLI."""
    instance = _require_instance(instance_id)
    comm = _ensure_communicator(instance_id)
    try:
        comm.resolve_approval(
            request_id,
            req.behavior,
            updated_input=req.updated_input if req.updated_input is not None else {},
            message=req.message,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ApprovalNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except DuplicateDecisionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ClosedCommunicatorError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    except SendingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return _snapshot(instance_id, instance.status.value)


@router.patch("/{instance_id}/permission", response_model=RuntimeSnapshot)
async def set_permission_mode(instance_id: str, req: SetPermissionModeRequest) -> RuntimeSnapshot:
    """主动切换实例的权限模式 (plan/default/auto/acceptEdits/bypass)."""
    instance = _require_instance(instance_id)
    comm = _ensure_communicator(instance_id)
    try:
        comm.set_permission_mode(req.mode)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ClosedCommunicatorError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    except SendingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    # 持久化到实例登记表, 保证实例视图 (GET /instances/{id}) 与运行态一致
    _get_pm().registry.update(
        instance_id, lambda inst: setattr(inst, "permission_mode", req.mode)
    )
    return _snapshot(instance_id, instance.status.value)


@router.patch("/{instance_id}/model", response_model=SetModelResponse)
async def set_model(instance_id: str, req: SetModelRequest) -> SetModelResponse:
    """运行时切换实例的会话模型档位 (不重启、保上下文).

    校验复用创建实例的同一入口 (可用模型清单), 坏值 422 直接拦下, 不发 CLI。
    真值在收到 success 裁决后才落 Instance.model (协调器负责, 这里不重复写);
    超时返回 504 且保留在途登记 —— 迟到的裁决到达时照样落账, 前端轮询自然跟上。
    """
    instance = _require_instance(instance_id)
    comm = _ensure_communicator(instance_id)
    try:
        model = get_model_settings().resolve_request_model(req.model)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    try:
        # 阻塞等 CLI 裁决 (默认 15s), 必须搬出事件循环, 否则拖死整个服务
        result = await asyncio.to_thread(comm.set_model, model)
    except ModelSwitchRejectedError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except ModelSwitchPendingError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc))
    except ClosedCommunicatorError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    except SendingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    snapshot = _snapshot(instance_id, instance.status.value)
    return SetModelResponse(status=result["status"], model=result["model"], instance=snapshot)


@router.get("/{instance_id}/model")
async def get_instance_model(instance_id: str) -> dict:
    """实例当前模型 (服务端真值).

    ``Instance.model`` 在切换成功与 CLI 重发 init 佐证时都会被精修成 CLI 实报的
    网关模型名 (见 model_switch.confirm_from_init), 因此这个值就是界面应对齐的
    当前模型; 不必再向 CLI 发 get_settings 往返。
    """
    instance = _require_instance(instance_id)
    return {"model": instance.model, "available_models": get_model_settings().get_state()["available_models"]}


# ---------------------------------------------------------------- 历史读取

@router.get("/{instance_id}/messages")
async def list_messages(
    instance_id: str,
    after: int = 0,
    limit: int | None = None,
    tail: int | None = Query(
        default=None,
        ge=1,
        le=1000,
        description="首屏窗口: 只回最近 N 条消息 (仅 after=0 时生效, 增量轮询请用 after)",
    ),
) -> list[dict]:
    """对话消息视图 (按 seq 升序, after 为增量游标).

    首屏建议 ``?tail=N`` 只取最近 N 条 — 没有窗口时会把整段历史 (内存日志上限
    5000 条事件, 单条可含大体积工具输出) 一次性下发; ``after>0`` 时按增量语义
    处理, ``tail`` 被忽略。
    """
    _require_instance(instance_id)
    gs = _get_gs()
    if gs.has(instance_id):
        return gs.message_history(instance_id, after=after, limit=limit, tail=tail)
    if _messaging is not None:
        # 停止/崩溃后运行态不在册, MessagingService 回退到 Store 历史
        return _messaging.read_messages(instance_id, after=after, limit=limit, tail=tail)
    return gs.message_history(instance_id, after=after, limit=limit, tail=tail)


@router.get("/{instance_id}/events")
async def list_events(
    instance_id: str, after: int = 0, limit: int | None = None
) -> list[dict]:
    """增量事件日志 (seq > after), 供前端轮询/详情页使用."""
    _require_instance(instance_id)
    return _get_gs().query_events(instance_id, after=after, limit=limit)


@router.get("/{instance_id}/approvals")
async def list_approvals(instance_id: str) -> list[dict]:
    """当前挂起的审批列表."""
    _require_instance(instance_id)
    return list(_get_gs().get(instance_id).pending_approvals)


@router.get("/{instance_id}/tasks")
async def list_tasks(instance_id: str) -> TaskSnapshot:
    """当前轮子 agent 任务视图 (任务列表 + 活跃数 + 轮次聚合)."""
    _require_instance(instance_id)
    return TaskSnapshot(instance_id=instance_id, **_get_gs().tasks_snapshot(instance_id))


@router.get("/{instance_id}/compactions")
async def list_compactions(
    instance_id: str,
    limit: int = Query(default=100, ge=1, le=500),
) -> CompactionsSnapshot:
    """上下文压缩历史 (每次 compact 的元数据 + 摘要), 新的在前.

    实例已停止/崩溃时运行态可能不在册, 但持久化历史仍可读 —— 不依赖实时状态。
    """
    _require_instance(instance_id)
    return CompactionsSnapshot(
        **_get_gs().compactions_snapshot(instance_id, limit=limit)
    )


# ---------------------------------------------------------------- 上下文用量

@router.get("/{instance_id}/context", response_model=ContextUsageResponse)
async def get_context_usage(
    instance_id: str,
    detail: str = Query(default="summary", pattern="^(summary|full)$"),
) -> ContextUsageResponse:
    """查询实例当前上下文窗口占用 (CLI get_context_usage 控制请求).

    只读且不消耗模型 token; 实例必须在运行 (未运行 409), CLI 约 1s 回执。
    detail=full 额外返回 memoryFiles / skills / messageBreakdown 等明细。
    """
    _require_instance(instance_id)
    comm = _ensure_communicator(instance_id)
    try:
        # 阻塞等 CLI 回执 (默认 10s), 必须搬出事件循环
        usage = await asyncio.to_thread(comm.get_context_usage, detail)
    except ContextUsageRejectedError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except ContextUsageTimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc))
    except ClosedCommunicatorError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc))
    except SendingError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return ContextUsageResponse.from_cli(instance_id, detail, usage)