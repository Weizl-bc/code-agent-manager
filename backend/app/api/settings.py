"""系统设置 API — Claude 可用模型配置 + 托管 skill 库 + Claude Code Provider.

    GET    /api/settings/models        读取当前配置
    PUT    /api/settings/models        整单更新并持久化

    GET    /api/settings/skills        库列表 (不含正文)
    GET    /api/settings/skills/{slug} 详情 (含正文)
    POST   /api/settings/skills        新建 (201)
    PUT    /api/settings/skills/{slug} 改 description/正文/kind (不支持改名)
    DELETE /api/settings/skills/{slug} 删除 (仍被实例挂载 → 409)

    GET    /api/settings/providers         Provider 列表 + 活动项
    POST   /api/settings/providers         新建 (201, 首条自动设为活动)
    PUT    /api/settings/providers/active  切换全局默认 Provider
    PUT    /api/settings/providers/{id}    整条更新
    DELETE /api/settings/providers/{id}    删除 (仍被实例绑定 → 409)

    GET    /api/settings/notify        钉钉通知配置
    PUT    /api/settings/notify        整单更新
    POST   /api/settings/notify/test   发送测试消息 (同步, 失败 → 502)

语义校验在 ModelSettings / SkillLibrary / ProviderSettings / NotifySettings
内完成 (中文 ValueError → 422); slug / provider_id 不存在 → 404。
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any, Callable, Sequence

from fastapi import APIRouter, HTTPException, status

from ..config.model_settings import get_model_settings as model_settings
from ..config.notify_settings import get_notify_settings as notify_settings
from ..config.project_settings import ProjectNotFound
from ..config.project_settings import get_project_settings as projects
from ..config.provider_settings import ProviderNotFound
from ..config.provider_settings import get_provider_settings as providers
from ..config.skill_library import SkillNotFound
from ..config.skill_library import get_skill_library as skill_library
from ..services.notifier import DingTalkError, DingTalkNotifier
from .schemas import (
    CreateSkillRequest,
    ModelSettingsResponse,
    NotifySettingsPayload,
    NotifySettingsResponse,
    NotifyTestRequest,
    ProjectListResponse,
    ProjectPayload,
    ProjectProfile,
    ProviderListResponse,
    ProviderPayload,
    ProviderProfile,
    SetActiveProviderRequest,
    SkillDetail,
    SkillListResponse,
    UpdateModelSettingsRequest,
    UpdateSkillRequest,
)

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _to_response(state: dict) -> ModelSettingsResponse:
    """把 ModelSettings 状态 dict 组装为响应模型."""
    return ModelSettingsResponse(
        available_models=list(state["available_models"]),
        default_model=state["default_model"],
        updated_at=state["updated_at"],
        model_pricing=state.get("model_pricing", {}),
    )


@router.get("/models", response_model=ModelSettingsResponse)
async def get_model_settings() -> ModelSettingsResponse:
    """读取可用模型清单与默认模型."""
    state = model_settings().get_state()
    return _to_response(state)


@router.put("/models", response_model=ModelSettingsResponse)
async def update_model_settings(req: UpdateModelSettingsRequest) -> ModelSettingsResponse:
    """整单更新可用模型清单与默认模型, 立即持久化."""
    pricing = (
        None
        if req.model_pricing is None
        else {k: v.model_dump(exclude_none=True) for k, v in req.model_pricing.items()}
    )
    try:
        state = model_settings().update(req.available_models, req.default_model, pricing)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return _to_response(state)


# ------------------------------------------------------------------ skill 库

#: "列出全部实例"的取值函数, 由 app 启动时装配 (见 app/main.py)。
#: skill 库模块不认识实例与持久层, 挂载关系属于库外知识 —— 这里用注入点隔开。
_instance_lister: Callable[[], Sequence[Any]] | None = None


def set_instance_lister(lister: Callable[[], Sequence[Any]]) -> None:
    """注入实例取值函数 (装配为 ProcessManager.list_instances)."""
    global _instance_lister
    _instance_lister = lister


def _field(inst: Any, key: str) -> Any:
    """兼容 Instance 模型与 dict 两种形态地取字段."""
    if isinstance(inst, dict):
        return inst.get(key)
    return getattr(inst, key, None)


def mounted_by(slug: str) -> list[str]:
    """返回挂载了 slug 的实例名列表 (库外知识: 挂载集落在 instances.skills)。

    Phase 5 (迁移 0002) 之前 instances 记录还没有 skills 键 → 一律视为空挂载集,
    不会误报 409; 列存在后同一段代码自动开始拦截。
    """
    if _instance_lister is None:
        return []
    out: list[str] = []
    for inst in _instance_lister():
        skills = _field(inst, "skills")
        if isinstance(skills, list) and slug in skills:
            out.append(str(_field(inst, "name") or _field(inst, "id") or ""))
    return out


def provider_used_by(provider_id: str) -> list[str]:
    """返回绑定了 provider_id 的实例名列表 (绑定关系落在 instances.provider_id)."""
    if _instance_lister is None:
        return []
    out: list[str] = []
    for inst in _instance_lister():
        if _field(inst, "provider_id") == provider_id:
            out.append(str(_field(inst, "name") or _field(inst, "id") or ""))
    return out


def _skill_error(exc: Exception) -> HTTPException:
    """SkillNotFound → 404; 其余校验失败 (中文 ValueError) → 422."""
    if isinstance(exc, SkillNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
    )


# ------------------------------------------------------------ 项目配置

def _project_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ProjectNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目配置不存在")
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
    )


def _project_list_response() -> ProjectListResponse:
    state = projects().get_state()
    items = [ProjectProfile(**project) for project in state["projects"]]
    return ProjectListResponse(
        projects=items, total=len(items), updated_at=state["updated_at"]
    )


@router.get("/projects", response_model=ProjectListResponse)
async def list_projects() -> ProjectListResponse:
    """常用 Git 仓库配置列表 (创建实例/需求时选择)."""
    return _project_list_response()


@router.post(
    "/projects", status_code=status.HTTP_201_CREATED, response_model=ProjectProfile
)
async def create_project(req: ProjectPayload) -> ProjectProfile:
    """新增项目配置; 名称重复/字段非法 → 422."""
    try:
        project = projects().create(req.model_dump())
    except ValueError as exc:
        raise _project_error(exc)
    return ProjectProfile(**project)


@router.put("/projects/{project_id}", response_model=ProjectProfile)
async def update_project(project_id: str, req: ProjectPayload) -> ProjectProfile:
    """整条更新项目配置 (id / created_at 不变)."""
    try:
        project = projects().update(project_id, req.model_dump())
    except (ProjectNotFound, ValueError) as exc:
        raise _project_error(exc)
    return ProjectProfile(**project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(project_id: str) -> None:
    """删除项目配置; 已创建的实例/需求保留自己的 git_url 快照."""
    try:
        projects().delete(project_id)
    except ProjectNotFound as exc:
        raise _project_error(exc)


@router.get("/skills", response_model=SkillListResponse)
async def list_skills() -> SkillListResponse:
    """库内全部 skill 的摘要 (不含正文), 按 slug 升序."""
    items = skill_library().list_skills()
    return SkillListResponse(items=items, total=len(items))


@router.get("/skills/{slug}", response_model=SkillDetail)
async def get_skill(slug: str) -> SkillDetail:
    """读单个 skill 详情 (含正文)."""
    try:
        return SkillDetail(**skill_library().get_skill(slug))
    except ValueError as exc:
        raise _skill_error(exc)


@router.post(
    "/skills",
    status_code=status.HTTP_201_CREATED,
    response_model=SkillDetail,
)
async def create_skill(req: CreateSkillRequest) -> SkillDetail:
    """新建 skill; slug 已存在或校验失败 → 422."""
    try:
        created = skill_library().create(
            req.slug, req.description, req.body, req.kind
        )
    except ValueError as exc:
        raise _skill_error(exc)
    return SkillDetail(**created)


@router.put("/skills/{slug}", response_model=SkillDetail)
async def update_skill(slug: str, req: UpdateSkillRequest) -> SkillDetail:
    """改 description / 正文 / kind; 改名与空更新体均拒绝 (422)."""
    if req.slug is not None and req.slug != slug:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"不支持修改 slug ({slug} → {req.slug}): slug 即调用令牌, "
                "改名会让已挂载的实例失效; 请新建后调整挂载"
            ),
        )
    if req.description is None and req.body is None and req.kind is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="至少需要提供 description / body / kind 之一",
        )
    try:
        updated = skill_library().update(
            slug, description=req.description, body=req.body, kind=req.kind
        )
    except ValueError as exc:
        raise _skill_error(exc)
    return SkillDetail(**updated)


@router.delete("/skills/{slug}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(slug: str) -> None:
    """删除 skill; 仍被实例挂载 → 409 并回报实例名."""
    # 先查挂载后删: 删完再发现被挂载, 就得回滚或让挂载指向空气
    mounts = mounted_by(slug)
    if mounts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"该 skill 仍被实例挂载, 无法删除: {'、'.join(mounts)}",
        )
    try:
        skill_library().delete(slug)
    except ValueError as exc:
        raise _skill_error(exc)


# ------------------------------------------------------------------ Provider 配置

def _provider_error(exc: Exception) -> HTTPException:
    """ProviderNotFound → 404; 其余校验失败 (中文 ValueError) → 422."""
    if isinstance(exc, ProviderNotFound):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider 不存在")
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
    )


def _provider_list_response() -> ProviderListResponse:
    """把 ProviderSettings 状态 dict 组装为列表响应."""
    state = providers().get_state()
    return ProviderListResponse(
        active_id=state["active_id"],
        providers=[ProviderProfile(**p) for p in state["providers"]],
        updated_at=state["updated_at"],
    )


@router.get("/providers", response_model=ProviderListResponse)
async def list_providers() -> ProviderListResponse:
    """Provider 列表与全局活动项 (含令牌, 供设置页编辑)."""
    return _provider_list_response()


@router.post(
    "/providers", status_code=status.HTTP_201_CREATED, response_model=ProviderProfile
)
async def create_provider(req: ProviderPayload) -> ProviderProfile:
    """新建 Provider; 第一条自动设为活动 Provider, 校验失败 → 422."""
    try:
        profile = providers().create(req.model_dump())
    except ValueError as exc:
        raise _provider_error(exc)
    return ProviderProfile(**profile)


# 必须声明在 /providers/{provider_id} 之前, 否则 "active" 会被当成 id
@router.put("/providers/active", response_model=ProviderListResponse)
async def set_active_provider(req: SetActiveProviderRequest) -> ProviderListResponse:
    """切换全局默认 Provider (只影响之后新建的实例)."""
    try:
        providers().set_active(req.provider_id)
    except ProviderNotFound as exc:
        raise _provider_error(exc)
    return _provider_list_response()


@router.put("/providers/{provider_id}", response_model=ProviderProfile)
async def update_provider(provider_id: str, req: ProviderPayload) -> ProviderProfile:
    """整条更新 Provider (id / created_at 不变)."""
    try:
        profile = providers().update(provider_id, req.model_dump())
    except (ProviderNotFound, ValueError) as exc:
        raise _provider_error(exc)
    return ProviderProfile(**profile)


@router.delete("/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(provider_id: str) -> None:
    """删除 Provider; 仍被实例绑定 → 409 并回报实例名."""
    # 先查绑定后删: 被引用的配置一旦删掉, 实例重启时只能静默回退进程环境
    bound = provider_used_by(provider_id)
    if bound:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"该配置仍被实例使用, 无法删除: {'、'.join(bound)}",
        )
    try:
        providers().delete(provider_id)
    except ProviderNotFound as exc:
        raise _provider_error(exc)


# ------------------------------------------------------------------ 钉钉通知

def _notify_response(state: dict[str, Any]) -> NotifySettingsResponse:
    return NotifySettingsResponse(**state)


@router.get("/notify", response_model=NotifySettingsResponse)
async def get_notify_settings() -> NotifySettingsResponse:
    """钉钉通知配置 (含加签密钥, 供设置页回填与测试)."""
    return _notify_response(notify_settings().get_state())


@router.put("/notify", response_model=NotifySettingsResponse)
async def update_notify_settings(req: NotifySettingsPayload) -> NotifySettingsResponse:
    """整单更新钉钉通知配置; 校验失败 → 422."""
    try:
        state = notify_settings().update(req.model_dump())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        )
    return _notify_response(state)


@router.post("/notify/test")
async def test_notify(req: NotifyTestRequest) -> dict[str, bool]:
    """发送测试消息 (未填地址/密钥时用已保存配置); 钉钉侧失败 → 502."""
    notifier = DingTalkNotifier(notify_settings())
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        await asyncio.to_thread(
            notifier.send_markdown,
            "钉钉通知测试",
            f"### 钉钉通知测试\n\n- 来自 Code Agent Manager 系统设置\n- 发送时间: {now}",
            mention_all=req.mention_all,
            webhook_url=req.webhook_url or None,
            secret=req.secret or None,
        )
    except DingTalkError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return {"ok": True}