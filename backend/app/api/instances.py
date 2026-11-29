"""Instance CRUD API routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from ..config.model_settings import get_model_settings
from ..core.global_state import GlobalInstanceState
from ..core.instance_registry import InstanceNotFoundError
from ..core.process_manager import ProcessManager
from ..models.instance_status import InstanceStatus
from ..services.plugin_renderer import PluginRenderError
from ..utils.threading_utils import start_daemon
from .schemas import (
    CreateInstanceRequest,
    InstanceResponse,
    InstancesListResponse,
    SetProviderRequest,
    SetSkillsRequest,
)

# 生命周期状态的合法取值, 推导自单一事实来源 (InstanceStatus)
_STATUS_PATTERN = "^(?:" + "|".join(s.value for s in InstanceStatus) + ")$"

router = APIRouter(prefix="/api/instances", tags=["instances"])

# Singletons — initialized in app lifespan
_process_manager: ProcessManager | None = None
_global_state: GlobalInstanceState | None = None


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


def _with_runtime(instance) -> InstanceResponse:
    """Build a response merged with the instance's live runtime state (if any)."""
    if _global_state is not None and _global_state.has(instance.id):
        return InstanceResponse.from_instance(instance, _global_state.snapshot(instance.id))
    return InstanceResponse.from_instance(instance)


def _matches_filter(instance, q: str | None, lifecycle_status: str | None) -> bool:
    """判断实例是否同时满足查询条件: q(名称/ID 模糊, 大小写不敏感) + 生命周期状态精确."""
    if lifecycle_status is not None and instance.status.value != lifecycle_status:
        return False
    needle = (q or "").strip().lower()
    if not needle:
        return True
    return needle in instance.name.lower() or needle in instance.id.lower()


def _sort_key(instance):
    """分页排序键: created_at 倒序 (新在前), 同时间以 id 倒序兜底, 保证跨页稳定."""
    return (instance.created_at, instance.id)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=InstanceResponse)
def create_instance(req: CreateInstanceRequest) -> InstanceResponse:
    """Create a new Claude CLI instance.

    同步 def (内部无 await): FastAPI 放入线程池执行。创建要写库, 若 PG 连接
    恰好断开, 重连/重试期间只阻塞本请求, 不会卡死事件循环上的其他接口。
    """
    import os

    # 项目路径解析: git_url 优先 → 后端克隆到 data/repos/<repo>-<shortid>;
    # 否则取本地 project_path (须已存在)。两者互斥由 schema 校验, 这里只解其一。
    if req.background:
        # 后台路径: 先返回 starting 占位, 克隆与进程启动放到后台线程
        if not req.git_url:
            project_path = req.project_path or ""
            if not os.path.isdir(project_path):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"项目路径不存在: {project_path}",
                )
        else:
            project_path = ""
        try:
            model = get_model_settings().resolve_request_model(req.model)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            )
        pm = _get_pm()
        instance = pm.create_pending(
            name=req.name,
            project_path=project_path,
            permission_mode=req.permission_mode,
            model=model,
            skills=req.skills,
            git_url=req.git_url,
            git_branch=req.git_branch,
            provider_id=req.provider_id,
        )
        start_daemon(
            name=f"cam-provision-{instance.id[:8]}",
            target=pm.provision_pending,
            args=(instance.id,),
            kwargs={
                "name": req.name,
                "project_path": project_path,
                "permission_mode": req.permission_mode,
                "model": model,
                "skills": req.skills,
                "git_url": req.git_url,
                "git_branch": req.git_branch,
                "provider_id": req.provider_id,
            },
        )
        return _with_runtime(instance)

    if req.git_url:
        from ..utils.git_utils import clone_repo

        try:
            project_path = clone_repo(req.git_url, req.git_branch)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
            )
    else:
        project_path = req.project_path or ""
        if not os.path.isdir(project_path):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"项目路径不存在: {project_path}",
            )

    # 模型解析: 显式传入需在系统设置可用清单内; 缺省取默认模型
    try:
        model = get_model_settings().resolve_request_model(req.model)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )

    pm = _get_pm()
    try:
        instance = pm.create(
            name=req.name,
            project_path=project_path,
            permission_mode=req.permission_mode,
            model=model,
            skills=req.skills,
            git_url=req.git_url,
            git_branch=req.git_branch,
            provider_id=req.provider_id,
        )
    except PluginRenderError as exc:
        # 校验与渲染都在 Popen 之前, 挂错 skill 时不会留下半启动的实例
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    except ValueError as exc:
        # Provider 解析失败同样在 Popen 之前, 不会留下半启动的实例
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return _with_runtime(instance)


@router.get("", response_model=InstancesListResponse)
async def list_instances(
    q: str | None = Query(
        default=None,
        max_length=100,
        description="按名称或 ID 模糊查询 (大小写不敏感)",
    ),
    lifecycle_status: str | None = Query(
        default=None,
        alias="status",
        pattern=_STATUS_PATTERN,
        description="按生命周期状态精确过滤",
    ),
    page: int = Query(
        default=1,
        ge=1,
        description="页码, 从 1 开始",
    ),
    page_size: int = Query(
        default=20,
        ge=1,
        le=100,
        description="每页条数 (1-100)",
    ),
) -> InstancesListResponse:
    """List instances with optional filters and pagination.

    顺序: 过滤 (q/status) → 按 created_at 倒序稳定排序 → 切页。
    total 为过滤后的总数。
    """
    pm = _get_pm()
    filtered = [
        i for i in pm.list_instances()
        if _matches_filter(i, q, lifecycle_status)
    ]
    filtered.sort(key=_sort_key, reverse=True)
    total = len(filtered)
    start = (page - 1) * page_size
    items = [_with_runtime(i) for i in filtered[start : start + page_size]]
    return InstancesListResponse(items=items, total=total, page=page, page_size=page_size)


@router.get("/{instance_id}", response_model=InstanceResponse)
async def get_instance(instance_id: str) -> InstanceResponse:
    """Get a single instance by ID."""
    pm = _get_pm()
    try:
        instance = pm.get_instance(instance_id)
    except InstanceNotFoundError:
        raise HTTPException(status_code=404, detail=f"实例不存在: {instance_id}")
    return _with_runtime(instance)


@router.delete("/{instance_id}", response_model=InstanceResponse)
async def terminate_instance(instance_id: str) -> InstanceResponse:
    """Terminate an instance."""
    pm = _get_pm()
    try:
        instance = pm.terminate(instance_id)
    except InstanceNotFoundError:
        raise HTTPException(status_code=404, detail=f"实例不存在: {instance_id}")
    return _with_runtime(instance)


@router.delete("/{instance_id}/purge", status_code=status.HTTP_204_NO_CONTENT)
async def purge_instance(instance_id: str) -> None:
    """彻底删除实例: 停进程 → 清登记(含库内行与事件/任务/审批历史) → 删插件目录.

    与 terminate 不同: terminate 只停止(记录与历史保留), purge 是不可恢复的清除。
    """
    pm = _get_pm()
    try:
        pm.purge(instance_id)
    except InstanceNotFoundError:
        raise HTTPException(status_code=404, detail=f"实例不存在: {instance_id}")


@router.patch("/{instance_id}/skills", response_model=InstanceResponse)
async def set_instance_skills(
    instance_id: str, req: SetSkillsRequest
) -> InstanceResponse:
    """整集替换实例挂载的 skill 集合 (不是增量: 传谁就是谁)。

    进程正在跑就就地重启让新配置生效 (挂载集变了, 只有新进程会读插件目录)。渲染在
    停止之前完成 —— slug 拼错时抛 422 而挂载集"保持原样", 不会把跑着的会话停掉再报错。

    响应里的 ``skills_mount`` 是意图与 init 实报的对照; 刚重启完还没 init 时为 None
    (前端显示"待确认"), init 到达后才有结论, 客户端重新拉一次即可。
    """
    pm = _get_pm()
    try:
        instance = pm.set_skills(instance_id, req.skills)
    except InstanceNotFoundError:
        raise HTTPException(status_code=404, detail=f"实例不存在: {instance_id}")
    except PluginRenderError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return _with_runtime(instance)


@router.patch("/{instance_id}/provider", response_model=InstanceResponse)
async def set_instance_provider(
    instance_id: str, req: SetProviderRequest
) -> InstanceResponse:
    """切换实例绑定的 Claude Code Provider (连接配置)。

    进程正在跑就就地重启让新环境变量生效 (id 与会话不变, 前端事件流不用换订阅);
    没在跑则只改记录。provider_id=null 解除绑定, 之后沿用后端进程环境。未知 id
    在停机之前就会被拒绝 (422), 正在跑的会话保持原样。
    """
    pm = _get_pm()
    try:
        instance = pm.set_provider(instance_id, req.provider_id)
    except InstanceNotFoundError:
        raise HTTPException(status_code=404, detail=f"实例不存在: {instance_id}")
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return _with_runtime(instance)


@router.post("/{instance_id}/restart", response_model=InstanceResponse)
async def restart_instance(instance_id: str) -> InstanceResponse:
    """就地重启实例 (同一个 id, 同一个项目路径, 重新渲染当前挂载集)。

    先按登记里的挂载集渲染插件目录 (校验) → 停旧进程 → 起新进程。渲染在停止之前,
    所以挂载集里引用的 slug 已从库中删除时抛 422 而**不影响正在跑的进程**。skill 库
    改动后重启一次即可生效, 不必重建实例 (id 不变, 前端会话与事件流不用换订阅)。

    对已停止的实例也成立: 没有活进程可停, 直接按记录起一个新的。
    """
    pm = _get_pm()
    try:
        instance = pm.restart(instance_id)
    except InstanceNotFoundError:
        raise HTTPException(status_code=404, detail=f"实例不存在: {instance_id}")
    except PluginRenderError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return _with_runtime(instance)
