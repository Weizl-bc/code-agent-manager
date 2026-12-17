"""Pydantic schemas for API request/response."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from app.services.plugin_renderer import compare_mounts
from app.utils.time_utils import to_iso

#: 单实例挂载集上限 —— 一个 slug 一个渲染文件, 顺带挡住把挂载集当储物间用
_MAX_SKILLS = 50


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _int_or_zero(value: Any) -> int:
    return _int_or_none(value) or 0


def _normalize_mounts(value: list[str]) -> list[str]:
    """挂载集归一: 去空白、去重保序.

    重复的 slug 对渲染结果毫无区别 (渲染器自己也去重), 但会原样落进
    ``instances.skills``; 与其让"挂了几次"变成两份记录, 不如入口就归一。
    slug 是否存在于库中不在这里判 —— 那是渲染时的事 (未知 slug 报 422)。
    """
    out: list[str] = []
    for item in value:
        slug = str(item).strip()
        if slug and slug not in out:
            out.append(slug)
    return out


class CreateInstanceRequest(BaseModel):
    """Request body for POST /api/instances."""

    name: str = Field(..., min_length=1, max_length=100)
    #: 本地已有目录 —— 与 git_url 二选一; 二者都缺/都有 → 422
    project_path: str | None = Field(default=None, min_length=1)
    permission_mode: str = Field(default="default", pattern="^(plan|default|auto)$")
    model: str | None = Field(
        default=None,
        description="实例启动使用的 Claude 模型; 缺省取系统设置中的默认模型",
    )
    skills: list[str] = Field(
        default_factory=list,
        max_length=_MAX_SKILLS,
        description="启动即挂载的 skill slug 列表 (与 PATCH /skills 同一套语义)",
    )
    #: git 仓库来源 —— 给定后由后端克隆到 data/repos/, project_path 留空
    git_url: str | None = Field(default=None, description="克隆来源 URL; 给定时忽略 project_path")
    git_branch: str | None = Field(default=None, description="克隆目标分支; 缺省走仓库默认分支")
    #: 启动使用的 Claude Code Provider; 缺省取系统设置中的活动 Provider
    provider_id: str | None = Field(
        default=None,
        max_length=64,
        description="连接配置 id; 缺省取活动 Provider, 解析结果固化到实例记录",
    )
    #: true = 先返回 starting 占位实例, 克隆/启动在后台完成 (Web UI 使用)
    background: bool = Field(
        default=False, description="立即返回并后台克隆/启动, 适用于慢速 Git 仓库"
    )

    @field_validator("skills")
    @classmethod
    def _normalize_skills(cls, value: list[str]) -> list[str]:
        return _normalize_mounts(value)

    @model_validator(mode="after")
    def _check_source(self) -> "CreateInstanceRequest":
        has_path = bool(self.project_path and self.project_path.strip())
        has_git = bool(self.git_url and self.git_url.strip())
        if has_path and has_git:
            raise ValueError("project_path 与 git_url 不能同时提供, 请二选一")
        if not has_path and not has_git:
            raise ValueError("必须提供 project_path (本地路径) 或 git_url (克隆来源) 之一")
        return self


class SkillsMountStatus(BaseModel):
    """挂载意图与 init 实报的对照结果.

    missing —— 挂了却没生效 (该让用户看见); extra —— 没挂却出现 (多半是残留目录)。
    """

    ok: bool
    missing: list[str] = []
    extra: list[str] = []


class InstanceResponse(BaseModel):
    """Response model for a single instance.

    前部字段来自 instance 元数据, 后部为全局运行态 (GlobalInstanceState),
    由通信层写入; 未接入时取默认值。
    """

    id: str
    name: str
    project_path: str
    permission_mode: str
    status: str
    pid: int | None = None
    session_id: str | None = None
    model: str | None = None
    total_cost_usd: float = 0.0
    num_turns: int = 0
    created_at: str
    last_active_at: str
    #: 挂载的 skill slug 列表; 空挂载为 [], 只读 —— 改动走 PATCH /instances/{id}/skills
    skills: list[str] = []
    #: 项目来源 —— 从 git 克隆而来时记录; None 表示 project_path 是本地已有目录
    git_url: str | None = None
    git_branch: str | None = None
    #: 绑定的 Provider (Claude Code 连接配置); None = 沿用后端进程环境
    provider_id: str | None = None
    #: Provider 展示名, 由 provider_id 在响应装配时补上 (配置已删时为 None)
    provider_name: str | None = None
    # ---- 全局运行态 (RuntimeState) ----
    conversation_active: bool = False
    turn_activity: str = "idle"
    pending_approvals: list[dict] = []
    current_request_ids: list[str] = []
    #: 当前轮运行期间排队的消息 (排队模式); 轮次结束后按序发送
    queued_messages: list[dict] = []
    last_event_seq: int = 0
    last_result: dict | None = None
    #: 最近一条 assistant 帧的 token 用量 (归一化, 含 context_tokens); None = 尚无帧
    last_usage: dict | None = None
    message_count: int = 0
    #: CLI 是否正在压缩上下文 (做 UI 的"压缩中"样式)
    compacting: bool = False
    compaction_started_at: str | None = None
    #: 累计压缩尝试次数 (含失败/中断, 与 compactions 表行数一致)
    compaction_count: int = 0
    #: 最近一次压缩记录 (进行中的 running 也是有效值)
    last_compaction: dict | None = None
    #: init 实报的调用令牌; None = 尚未 init ("还不知道"), [] = 实报为空清单
    session_skills: list[str] | None = None
    #: 挂载对照; None = 事实未到 (还没 init), 前端据此显示"待确认"而不是"未生效"
    skills_mount: SkillsMountStatus | None = None
    # ---- 需求编排归属 ----
    requirement_id: str | None = None
    parent_instance_id: str | None = None
    instance_role: str = "standalone"
    worker_role: str | None = None
    task_status: str = "none"
    task_brief: str | None = None
    #: 后台创建 (克隆/启动) 失败原因; 成功启动后清空
    start_error: str | None = None

    @classmethod
    def from_instance(cls, instance, runtime: dict | None = None) -> "InstanceResponse":
        d = instance.to_dict()
        if runtime:
            d.update(runtime)
        # 对照在装配处算: 两侧 (记录里的意图 / 运行态的事实) 只有这里同时拿得到,
        # 让每个路由各算一遍迟早会漏掉某条路径
        d["skills_mount"] = compare_mounts(d.get("skills") or [], d.get("session_skills"))
        d["provider_name"] = _provider_name(d.get("provider_id"))
        return cls(**d)


def _provider_name(provider_id: str | None) -> str | None:
    """按 id 查 Provider 展示名; 未绑定或配置已删时返回 None (不阻断响应)."""
    if not provider_id:
        return None
    from app.config.provider_settings import get_provider_settings

    profile = get_provider_settings().get(provider_id)
    return str(profile.get("name")) if profile else None


class GitRepoSource(BaseModel):
    """需求工作区内的一个 Git 仓库 (`git clone` 到独立子目录)."""

    url: str = Field(..., min_length=1, max_length=1000)
    branch: str | None = Field(default=None, max_length=200)


class CreateRequirementRequest(BaseModel):
    """POST /api/requirements — 创建需求及其多 Git 仓库工作区."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=50_000)
    git_repos: list[GitRepoSource] = Field(
        ..., min_length=1, max_length=10, description="至少一个 Git 仓库, 克隆到工作区独立子目录"
    )
    permission_mode: str = Field(default="default", pattern="^(plan|default|auto)$")
    model: str | None = Field(default=None, description="编排/子实例默认模型; 缺省取系统默认")
    provider_id: str | None = Field(default=None, max_length=64)
    skills: list[str] = Field(default_factory=list, max_length=_MAX_SKILLS)
    max_children: int = Field(default=8, ge=1, le=32)
    auto_start: bool = Field(default=False, description="创建后立即启动编排实例")
    #: true = 立即返回需求, 多仓库克隆/启动编排实例在后台完成 (Web UI 使用)
    background: bool = Field(
        default=False, description="立即返回并后台准备工作区"
    )

    @field_validator("skills")
    @classmethod
    def _normalize_skills(cls, value: list[str]) -> list[str]:
        return _normalize_mounts(value)


class UpdateRequirementRequest(BaseModel):
    """PATCH /api/requirements/{id} — 只允许编辑标题/正文."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=50_000)


class CreateChildInstanceRequest(CreateInstanceRequest):
    """POST /api/requirements/{id}/children — 创建归属该需求的子实例."""

    worker_role: str = Field(..., min_length=1, max_length=64)
    task_brief: str | None = Field(default=None, max_length=20_000)


class RequirementResponse(BaseModel):
    """需求视图 (列表/详情共用的基础字段 + 聚合值)."""

    id: str
    title: str
    description: str = ""
    status: str
    workspace_path: str = ""
    git_url: str | None = None
    git_branch: str | None = None
    git_repos: list[dict] = []
    orchestrator_instance_id: str | None = None
    plan: str = ""
    summary: str = ""
    default_provider_id: str | None = None
    default_model: str | None = None
    default_permission_mode: str = "default"
    default_skills: list[str] = []
    max_children: int = 8
    #: 后台正在克隆需求工作区
    provisioning: bool = False
    provision_error: str | None = None
    brief_sent_at: str | None = None
    created_at: str
    updated_at: str
    completed_at: str | None = None
    # ---- 聚合 ----
    children_total: int = 0
    children_active: int = 0
    children_done: int = 0
    children_failed: int = 0
    children_cancelled: int = 0
    worker_roles: list[str] = []
    progress: float = 0.0
    total_cost_usd: float = 0.0
    pending_approval_count: int = 0
    needs_resume: bool = False
    #: 编排实例是否在运行 (前端决定"启动/恢复/发消息"状态)
    orchestrator_running: bool = False


class RequirementDetailResponse(RequirementResponse):
    """GET /api/requirements/{id} — 需求 + 编排实例 + 子实例 + 聚合审批."""

    orchestrator: InstanceResponse | None = None
    children: list[InstanceResponse] = []
    approvals: list[dict] = []


class RequirementsListResponse(BaseModel):
    """GET /api/requirements 分页响应."""

    items: list[RequirementResponse]
    total: int
    page: int
    page_size: int


class InstancesListResponse(BaseModel):
    """GET /api/instances 分页响应.

    先过滤 (q/status), 再按 created_at 倒序 (新在前) 稳定排序后切片分页;
    total 为过滤后的总数, 供前端判断是否还有下一页。
    """

    items: list[InstanceResponse]
    total: int
    page: int
    page_size: int
    # has_more 由前端根据 total/page/page_size 推导, 服务端不重复暴露


# ---------------------------------------------------------------- 对话通信 (conversation)

class ImageAttachment(BaseModel):
    """图片附件 — 前端粘贴/上传后转为 base64 传输.

    data 为纯 base64 串 (不含 ``data:image/...;base64,`` 前缀),
    media_type 如 image/png / image/jpeg / image/gif / image/webp.
    """

    data: str = Field(..., min_length=1, max_length=20_000_000)
    media_type: str = Field(
        default="image/png",
        pattern=r"^image/(png|jpeg|gif|webp)$",
    )


class SendMessageRequest(BaseModel):
    """Request body for POST /api/instances/{id}/messages.

    mode=send  — 空闲时立即发送; 运行中返回 409 (调用方应先询问用户).
    mode=queue — 运行中排队, 当前轮结束后自动发送; 空闲时立即发送.
    mode=steer — 直接引导: 运行中先中断当前轮, 等 result 后立即发送.
    """

    text: str = Field(default="", max_length=20000)
    mode: str = Field(default="send", pattern="^(send|queue|steer)$")
    images: list[ImageAttachment] | None = Field(default=None, max_length=20)

    @model_validator(mode="after")
    def _check_not_empty(self) -> "SendMessageRequest":
        if not self.text.strip() and not self.images:
            raise ValueError("消息内容不能为空 (需提供文本或图片)")
        return self


class ResolveApprovalRequest(BaseModel):
    """Request body for POST /api/instances/{id}/approvals/{request_id}/resolve."""

    behavior: str = Field(..., pattern="^(allow|deny)$")
    # allow 可选传入(回显或修改后的)工具入参; 缺省时按空回显处理
    updated_input: dict[str, Any] | None = Field(default=None)
    message: str | None = Field(default=None, max_length=2000)


class SetPermissionModeRequest(BaseModel):
    """Request body for PATCH /api/instances/{id}/permission."""

    mode: str = Field(..., pattern="^(plan|default|auto|acceptEdits|bypass)$")


class RuntimeSnapshot(BaseModel):
    """运行态快照, 覆盖 send/resolve/permission 等写操作的响应."""

    instance_id: str
    status: str
    conversation_active: bool
    turn_activity: str
    pending_approvals: list[dict] = []
    current_request_ids: list[str] = []
    queued_messages: list[dict] = []
    last_event_seq: int = 0
    last_result: dict | None = None
    last_usage: dict | None = None
    message_count: int = 0
    compacting: bool = False
    compaction_started_at: str | None = None
    compaction_count: int = 0
    last_compaction: dict | None = None
    last_active_at: str


class SetModelRequest(BaseModel):
    """Request body for PATCH /api/instances/{instance_id}/model.

    语义校验 (是否系统设置的可用模型) 复用 create 同一入口 resolve_request_model,
    不合法直接 422, 不会把坏值发给 CLI。
    """

    model: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="目标模型标识, 必须在系统设置的可用模型清单内",
    )


class SetModelResponse(BaseModel):
    """PATCH /api/instances/{instance_id}/model 响应.

    status=applied: CLI 已裁决, Instance.model 已落账 (model 为生效值);
    status=pending: 超时未见裁决, 未落账 (model=None), 迟到的裁决仍会生效。
    """

    status: str = Field(pattern="^(applied|pending)$")
    model: str | None = None
    instance: RuntimeSnapshot


class SetSkillsRequest(BaseModel):
    """Request body for PATCH /api/instances/{instance_id}/skills.

    整集替换 (不是增量): 传谁就是谁。空列表 = 清空挂载, 合法。
    """

    skills: list[str] = Field(
        default_factory=list,
        max_length=_MAX_SKILLS,
        description="目标挂载集, 整集替换; 空列表表示清空挂载",
    )

    @field_validator("skills")
    @classmethod
    def _normalize_skills(cls, value: list[str]) -> list[str]:
        return _normalize_mounts(value)


class SetProviderRequest(BaseModel):
    """Request body for PATCH /api/instances/{instance_id}/provider.

    provider_id 必须显式给出 (未知 id → 422); null = 解除绑定, 之后启动沿用
    后端进程环境。切换后实例若在运行会就地重启以生效。
    """

    provider_id: str | None = Field(
        ..., max_length=64, description="目标 Provider id; null 表示解除绑定"
    )


# ---------------------------------------------------------------- 子 agent 任务 (tasks)

class SubagentTaskDetail(BaseModel):
    """单条子 agent 任务记录 (task_events 解析视图)."""

    task_id: str
    name: str | None = None
    tool_use_id: str | None = None
    agent_type: str | None = None
    model: str | None = None
    status: str = "running"
    text: str | None = None
    started_at: str | None = None
    updated_at: str | None = None
    completed_at: str | None = None


class TaskSnapshot(BaseModel):
    """GET /api/instances/{id}/tasks 响应."""

    instance_id: str
    tasks: list[dict]
    active_count: int = 0
    stats: dict | None = None
    updated_at: str


class CompactionsSnapshot(BaseModel):
    """GET /api/instances/{id}/compactions 响应.

    items 为逐次压缩记录 (新的在前), 每项含 compact_boundary 元数据与摘要正文;
    compacting 来自实时运行态, 用于"压缩中"样式。
    """

    instance_id: str
    items: list[dict] = []
    count: int = 0
    compacting: bool = False
    compaction_started_at: str | None = None


# ---------------------------------------------------------------- 上下文用量 (context)

class ContextUsageCategory(BaseModel):
    """上下文窗口的一个构成分类.

    kind: used 已占用 / free 剩余 / buffer 压缩预留 / deferred 窗口外; 前端按它决定
    堆叠条与图例的呈现。percentage 由 tokens / max_tokens 派生 (CLI 只给总占比)。
    """

    name: str
    tokens: int = 0
    percentage: float = 0.0
    color: str | None = None
    kind: str | None = None
    is_deferred: bool = False


class ContextUsageResponse(BaseModel):
    """GET /api/instances/{id}/context 响应 — CLI get_context_usage 的归一化视图.

    字段名统一 snake_case; 嵌套明细 (memory_files / skills / message_breakdown)
    也做同样的键名归一。percentage 与 categories[].percentage 都按 max_tokens
    重新派生 (CLI 的 percentage 是取整值, 小占用会显示成 0)。
    查看器在实例运行中按需拉取, 不落库 (上下文是瞬时状态)。
    """

    instance_id: str
    detail: str
    fetched_at: str
    model: str | None = None
    total_tokens: int = 0
    max_tokens: int | None = None
    raw_max_tokens: int | None = None
    percentage: float = 0.0
    autocompact_source: str | None = None
    auto_compact_threshold: int | None = None
    is_auto_compact_enabled: bool | None = None
    categories: list[ContextUsageCategory] = []
    memory_files: list[dict] = []
    mcp_tools: list[dict] = []
    agents: list[dict] = []
    slash_commands: dict | None = None
    skills: dict | None = None
    message_breakdown: dict | None = None
    api_usage: dict | None = None

    @classmethod
    def from_cli(
        cls, instance_id: str, detail: str, raw: dict[str, Any]
    ) -> "ContextUsageResponse":
        max_tokens = _int_or_none(raw.get("maxTokens"))
        total_tokens = _int_or_zero(raw.get("totalTokens"))
        categories: list[ContextUsageCategory] = []
        for item in raw.get("categories") or []:
            if not isinstance(item, dict):
                continue
            tokens = _int_or_zero(item.get("tokens"))
            categories.append(
                ContextUsageCategory(
                    name=str(item.get("name") or "未分类"),
                    tokens=tokens,
                    percentage=round(tokens / max_tokens * 100, 1) if max_tokens else 0.0,
                    color=item.get("color"),
                    kind=item.get("kind"),
                    is_deferred=bool(item.get("isDeferred")),
                )
            )
        return cls(
            instance_id=instance_id,
            detail=detail,
            fetched_at=to_iso(),
            model=raw.get("model"),
            total_tokens=total_tokens,
            max_tokens=max_tokens,
            raw_max_tokens=_int_or_none(raw.get("rawMaxTokens")),
            # CLI 的 percentage 是取整值 (0.39% 会报 0), 有窗口上限时自己算一位小数
            percentage=(
                round(total_tokens / max_tokens * 100, 1)
                if max_tokens
                else float(raw.get("percentage") or 0.0)
            ),
            autocompact_source=raw.get("autocompactSource"),
            auto_compact_threshold=_int_or_none(raw.get("autoCompactThreshold")),
            is_auto_compact_enabled=raw.get("isAutoCompactEnabled"),
            categories=categories,
            memory_files=_memory_files(raw.get("memoryFiles")),
            mcp_tools=[x for x in raw.get("mcpTools") or [] if isinstance(x, dict)],
            agents=[x for x in raw.get("agents") or [] if isinstance(x, dict)],
            slash_commands=_slash_commands(raw.get("slashCommands")),
            skills=_skills(raw.get("skills")),
            message_breakdown=_message_breakdown(raw.get("messageBreakdown")),
            api_usage=raw.get("apiUsage") if isinstance(raw.get("apiUsage"), dict) else None,
        )


def _memory_files(value: Any) -> list[dict]:
    items = value if isinstance(value, list) else []
    return [
        {
            "path": str(item.get("path") or ""),
            "type": item.get("type"),
            "tokens": _int_or_zero(item.get("tokens")),
        }
        for item in items
        if isinstance(item, dict)
    ]


def _slash_commands(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    return {
        "total_commands": _int_or_zero(value.get("totalCommands")),
        "included_commands": _int_or_zero(value.get("includedCommands")),
        "tokens": _int_or_zero(value.get("tokens")),
    }


def _skills(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    frontmatter = value.get("skillFrontmatter")
    return {
        "total_skills": _int_or_zero(value.get("totalSkills")),
        "included_skills": _int_or_zero(value.get("includedSkills")),
        "tokens": _int_or_zero(value.get("tokens")),
        "skill_frontmatter": [
            {
                "name": str(item.get("name") or ""),
                "source": item.get("source"),
                "tokens": _int_or_zero(item.get("tokens")),
            }
            for item in (frontmatter if isinstance(frontmatter, list) else [])
            if isinstance(item, dict)
        ],
    }


def _message_breakdown(value: Any) -> dict | None:
    if not isinstance(value, dict):
        return None
    return {
        "tool_call_tokens": _int_or_zero(value.get("toolCallTokens")),
        "tool_result_tokens": _int_or_zero(value.get("toolResultTokens")),
        "attachment_tokens": _int_or_zero(value.get("attachmentTokens")),
        "assistant_message_tokens": _int_or_zero(value.get("assistantMessageTokens")),
        "user_message_tokens": _int_or_zero(value.get("userMessageTokens")),
        "redirected_context_tokens": _int_or_zero(value.get("redirectedContextTokens")),
        "unattributed_tokens": _int_or_zero(value.get("unattributedTokens")),
        "tool_calls_by_type": value.get("toolCallsByType") or [],
        "attachments_by_type": value.get("attachmentsByType") or [],
    }


# ---------------------------------------------------------------- 系统设置 (settings)

class ModelPrice(BaseModel):
    """单个模型价格 (元/百万 Token); input/output 均可选, 缺省表示未知."""

    input: float | None = Field(default=None, ge=0, description="输入价格 (元/百万 Token)")
    output: float | None = Field(default=None, ge=0, description="输出价格 (元/百万 Token)")


class UpdateModelSettingsRequest(BaseModel):
    """Request body for PUT /api/settings/models.

    结构校验在此完成; 语义校验 (非空/去重/默认模型在清单内等) 收敛在
    ModelSettings.update() 内并抛中文 ValueError, 由路由统一转 422。
    """

    available_models: list[str] = Field(description="可用模型标识列表")
    default_model: str = Field(description="默认模型, 必须出现在 available_models 中")
    model_pricing: dict[str, ModelPrice] | None = Field(
        default=None, description="按模型标识的价格映射 (元/百万 Token); 缺省保留现有价格"
    )


class ModelSettingsResponse(BaseModel):
    """GET / PUT /api/settings/models 响应 — Claude 可用模型配置."""

    available_models: list[str]
    default_model: str
    updated_at: str
    model_pricing: dict[str, ModelPrice] = Field(default_factory=dict)


# ---------------------------------------------------------------- Provider (Claude Code 连接配置)

class ProviderPayload(BaseModel):
    """POST / PUT /api/settings/providers 请求体 — 核心连接配置.

    结构校验在此完成; 名称必填/唯一、URL 前缀与长度上限等语义校验收敛在
    ProviderSettings 内, 抛中文 ValueError → 422。空字符串表示"不覆盖该变量"。
    """

    name: str = Field(..., min_length=1, max_length=100, description="配置名称 (唯一)")
    base_url: str = Field(default="", max_length=500, description="ANTHROPIC_BASE_URL")
    auth_token: str = Field(default="", max_length=500, description="ANTHROPIC_AUTH_TOKEN")
    api_key: str = Field(default="", max_length=500, description="ANTHROPIC_API_KEY")
    model: str = Field(default="", max_length=64, description="ANTHROPIC_MODEL (全局默认模型)")
    opus_model: str = Field(default="", max_length=64)
    sonnet_model: str = Field(default="", max_length=64)
    haiku_model: str = Field(default="", max_length=64)
    fable_model: str = Field(default="", max_length=64)


class ProviderProfile(ProviderPayload):
    """单个 Provider 配置 (响应)."""

    id: str
    created_at: str = ""
    updated_at: str = ""


class ProviderListResponse(BaseModel):
    """GET /api/settings/providers 响应."""

    active_id: str | None = None
    providers: list[ProviderProfile] = []
    updated_at: str = ""


class SetActiveProviderRequest(BaseModel):
    """PUT /api/settings/providers/active — 切换全局默认 Provider."""

    provider_id: str = Field(..., min_length=1, max_length=64)


# ------------------------------------------------------------ 钉钉通知 (notify)

class NotifyEvents(BaseModel):
    """事件级开关."""

    batch_finished: bool = True
    run_failed: bool = True


class NotifySettingsPayload(BaseModel):
    """PUT /api/settings/notify 请求体 — 钉钉机器人配置.

    语义校验 (URL 前缀/长度、启用时必须有 webhook) 收敛在 NotifySettings
    内并抛中文 ValueError, 由路由统一转 422。
    """

    enabled: bool = False
    webhook_url: str = Field(default="", max_length=500, description="钉钉自定义机器人 Webhook")
    secret: str = Field(default="", max_length=500, description="加签密钥 (SEC 开头)")
    mention_all: bool = Field(default=False, description="@所有人")
    base_url: str = Field(default="", max_length=500, description="系统访问地址, 用于消息回链")
    events: NotifyEvents = Field(default_factory=NotifyEvents)


class NotifySettingsResponse(NotifySettingsPayload):
    """GET / PUT /api/settings/notify 响应."""

    updated_at: str = ""


class NotifyTestRequest(BaseModel):
    """POST /api/settings/notify/test — 发送测试消息 (未填字段用已保存配置)."""

    webhook_url: str = Field(default="", max_length=500)
    secret: str = Field(default="", max_length=500)
    mention_all: bool = False


# ------------------------------------------------------------ 项目配置 (projects)

class ProjectPayload(BaseModel):
    """POST / PUT /api/settings/projects 请求体 — 常用 Git 仓库."""

    name: str = Field(..., min_length=1, max_length=100, description="中文展示名 (唯一)")
    git_url: str = Field(..., min_length=1, max_length=1000, description="Git 仓库地址")
    git_branch: str = Field(default="", max_length=200, description="默认分支; 空 = 仓库默认")


class ProjectProfile(ProjectPayload):
    """单个项目配置 (响应)."""

    id: str
    created_at: str = ""
    updated_at: str = ""


class ProjectListResponse(BaseModel):
    """GET /api/settings/projects 响应."""

    projects: list[ProjectProfile] = []
    total: int = 0
    updated_at: str = ""


# ---------------------------------------------------------------- skill 库 (skills)

class CreateSkillRequest(BaseModel):
    """Request body for POST /api/settings/skills.

    slug 即目录名, 也是调用令牌的一部分; 建后不可改 (改名 = 换令牌 + 已挂载引用失效)。
    语义校验 (正则/保留名/长度等) 收敛在 SkillLibrary 内抛中文 ValueError → 422。
    """

    slug: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="skill 标识 (小写 kebab, 字母开头); 同时是目录名与 /插件名:slug 令牌",
    )
    description: str = Field(
        ..., min_length=1, max_length=1024, description="一句话描述, 展示用 (不可多行)"
    )
    body: str = Field(..., min_length=1, max_length=100_000, description="SKILL.md 正文")
    kind: str = Field(
        default="skill",
        pattern="^(command|skill)$",
        description="command 落 commands/ (以斜杠显式触发为主); skill 落 skills/ (可进模型技能清单)",
    )


class UpdateSkillRequest(BaseModel):
    """Request body for PUT /api/settings/skills/{slug}.

    只改 description / 正文 / kind (未提供的字段保持原值)。slug 出现在 body 里即
    拒绝改名 —— 显式声明该字段而不是静默忽略, 是为了让误用者拿到 422 而不是"改了没生效"。
    """

    description: str | None = Field(default=None, max_length=1024)
    body: str | None = Field(default=None, max_length=100_000)
    kind: str | None = Field(default=None, pattern="^(command|skill)$")
    slug: str | None = Field(
        default=None, description="不支持改名; 传了即 422 (本字段只为报错而存在)"
    )


class SkillSummary(BaseModel):
    """列表视图 — 不含正文 (列表页不需要, 也避免整库读盘)."""

    slug: str
    description: str
    kind: str
    created_at: str
    updated_at: str


class SkillDetail(SkillSummary):
    """详情视图 — 含正文, 供编辑与渲染使用."""

    body: str


class SkillListResponse(BaseModel):
    """GET /api/settings/skills 响应."""

    items: list[SkillSummary]
    total: int


# ---------------------------------------------------------------- skill tests


class CreateSkillTestRequest(BaseModel):
    """POST /api/skill-tests — 创建一次 skill 测试运行 (后台准备并运行)."""

    name: str = Field(..., min_length=1, max_length=200)
    skill_source: str = Field(default="inline", pattern="^(library|inline)$")
    skill_slug: str | None = Field(default=None, max_length=64, description="library 来源必填")
    skill_text: str | None = Field(default=None, max_length=200_000, description="inline 来源的 SKILL.md 全文")
    params: dict[str, str] = Field(default_factory=dict)
    template: str | None = Field(default=None, max_length=20_000)
    provider_id: str | None = Field(default=None, max_length=64)
    model: str | None = None
    context_window: int | None = Field(default=None, ge=100_000, le=1_000_000)
    timeout_seconds: int = Field(default=600, ge=30)


class SkillTestResponse(BaseModel):
    """skill 测试运行视图 (列表/详情共用)."""

    id: str
    name: str
    skill_slug: str
    skill_name: str = ""
    skill_description: str = ""
    skill_source: str = "inline"
    skill_text: str = ""
    params: dict[str, str] = {}
    template: str = ""
    rendered_prompt: str = ""
    instance_id: str | None = None
    workspace_path: str = ""
    status: str
    error: str | None = None
    warnings: list[str] = []
    evidence: dict[str, Any] = {}
    verdict: str = "pending"
    verdict_note: str = ""
    cost_usd: float = 0.0
    num_turns: int = 0
    provider_id: str | None = None
    model: str | None = None
    context_window: int | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    iteration_id: str | None = None
    version_id: str | None = None
    test_set_id: str | None = None
    case_id: str | None = None
    batch_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    duration_ms: int = 0
    final_output: str = ""
    score: float | None = None
    score_reason: str = ""
    scored_by: str | None = None
    judge_error: str | None = None
    judged_at: str | None = None


class SkillTestSummaryResponse(BaseModel):
    """运行列表视图: 不含 skill_text/rendered_prompt/evidence/final_output 等大字段.

    列表页 4-5s 轮询一次, 全量字段 (含数百 KB 的渲染 prompt) 会让公网响应达到 MB 级.
    """

    id: str
    name: str
    skill_slug: str
    status: str
    verdict: str = "pending"
    score: float | None = None
    scored_by: str | None = None
    cost_usd: float = 0.0
    num_turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    duration_ms: int = 0
    model: str | None = None
    instance_id: str | None = None
    iteration_id: str | None = None
    version_id: str | None = None
    test_set_id: str | None = None
    case_id: str | None = None
    batch_id: str | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None


class SkillTestsListResponse(BaseModel):
    items: list[SkillTestSummaryResponse]
    total: int


class SkillTestTraceResponse(BaseModel):
    run_id: str
    instance_id: str | None = None
    stages: list[dict[str, Any]] = []


class SetSkillTestVerdictRequest(BaseModel):
    verdict: str = Field(..., pattern="^(pending|pass|fail)$")
    note: str = Field(default="", max_length=2000)


class SetSkillTestScoreRequest(BaseModel):
    """PUT /api/skill-tests/{id}/score — 人工评分 (0-100)."""

    score: float = Field(..., ge=0, le=100)
    reason: str = Field(default="", max_length=2000)


# ------------------------------------------------------------ skill iterations


class SkillFilePayload(BaseModel):
    """技能包内一个文件 (文本或 base64)."""

    path: str = Field(..., min_length=1, max_length=500)
    content: str = ""
    encoding: str = Field(default="text", pattern="^(text|base64)$")


class CreateSkillIterationRequest(BaseModel):
    """POST /api/skill-iterations — 新建迭代任务 (含初版 skill + 固定入参 schema)."""

    name: str = Field(..., min_length=1, max_length=200)
    skill_source: str = Field(default="inline", pattern="^(library|inline)$")
    skill_slug: str | None = Field(default=None, max_length=64)
    skill_text: str | None = Field(default=None, max_length=200_000)
    param_keys: list[str] = Field(default_factory=list)
    template: str | None = Field(default=None, max_length=20_000)
    description: str = Field(default="", max_length=2000)
    default_provider_id: str | None = Field(default=None, max_length=64)
    default_model: str | None = None
    timeout_seconds: int = Field(default=600, ge=30)
    context_window: int | None = Field(default=None, ge=100_000, le=1_000_000)
    judge_enabled: bool = True
    judge_provider_id: str | None = Field(default=None, max_length=64)
    judge_model: str | None = None
    judge_rubric: str = Field(default="", max_length=8000)
    initial_params: dict[str, str] = Field(default_factory=dict)
    files: list[SkillFilePayload] = Field(default_factory=list)


class UpdateSkillIterationRequest(BaseModel):
    """PUT /api/skill-iterations/{id} — 更新可变设置 (param_keys 不可改)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    template: str | None = Field(default=None, max_length=20_000)
    default_provider_id: str | None = None
    default_model: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=30)
    context_window: int | None = Field(default=None, ge=100_000, le=1_000_000)
    judge_enabled: bool | None = None
    judge_provider_id: str | None = None
    judge_model: str | None = None
    judge_rubric: str | None = Field(default=None, max_length=8000)


class AddSkillIterationParamKeysRequest(BaseModel):
    """PUT /api/skill-iterations/{id}/param-keys — 追加入参键 (有运行记录后拒绝)."""

    keys: list[str] = Field(default_factory=list, max_length=50)


class SkillIterationResponse(BaseModel):
    id: str
    name: str
    slug: str = ""
    description: str = ""
    param_keys: list[str] = []
    template: str = ""
    skill_source: str = "inline"
    default_provider_id: str | None = None
    default_model: str | None = None
    timeout_seconds: int = 600
    context_window: int | None = None
    judge_enabled: bool = True
    judge_provider_id: str | None = None
    judge_model: str | None = None
    judge_rubric: str = ""
    created_at: str
    updated_at: str


class SkillIterationSummary(SkillIterationResponse):
    version_count: int = 0
    latest_version: int = 0
    set_count: int = 0
    run_count: int = 0
    last_run_status: str | None = None


class SkillIterationsListResponse(BaseModel):
    items: list[SkillIterationSummary]
    total: int


class CreateSkillVersionRequest(BaseModel):
    skill_text: str = Field(..., min_length=1, max_length=200_000)
    change_note: str = Field(default="", max_length=2000)
    files: list[SkillFilePayload] | None = None
    copy_from_version_id: str | None = None


class SkillVersionFileResponse(BaseModel):
    path: str
    content: str = ""
    encoding: str = "text"
    size: int = 0


class SkillVersionFilesListResponse(BaseModel):
    items: list[SkillVersionFileResponse]
    total: int


class SkillZipExtractResponse(BaseModel):
    skill_text: str
    skill_name: str
    skill_slug: str
    files: list[SkillVersionFileResponse] = []


class SkillVersionResponse(BaseModel):
    id: str
    iteration_id: str
    version: int
    skill_text: str = ""
    skill_name: str = ""
    skill_slug: str = ""
    change_note: str = ""
    created_at: str
    #: 新建版本时 frontmatter name 是否被自动统一为迭代 slug (仅创建响应有意义)
    name_normalized: bool = False


class SkillVersionsListResponse(BaseModel):
    items: list[SkillVersionResponse]
    total: int


class CreateSkillTestSetRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)


class UpdateSkillTestSetRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class SkillTestSetResponse(BaseModel):
    id: str
    iteration_id: str
    name: str
    description: str = ""
    created_at: str
    case_count: int = 0


class SkillTestSetsListResponse(BaseModel):
    items: list[SkillTestSetResponse]
    total: int


class CreateSkillTestCaseRequest(BaseModel):
    name: str = Field(default="", max_length=200)
    params: dict[str, str] = Field(default_factory=dict)
    expected: str = Field(default="", max_length=20_000)


class UpdateSkillTestCaseRequest(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    params: dict[str, str] | None = None
    expected: str | None = Field(default=None, max_length=20_000)


class SkillTestCaseResponse(BaseModel):
    id: str
    test_set_id: str
    name: str = ""
    params: dict[str, str] = {}
    expected: str = ""
    sort_order: int = 0
    created_at: str


class SkillTestCasesListResponse(BaseModel):
    items: list[SkillTestCaseResponse]
    total: int


class StartBatchRequest(BaseModel):
    """POST /api/skill-iterations/{id}/runs — 版本×测试集批量运行."""

    version_id: str
    test_set_id: str
    provider_id: str | None = None
    model: str | None = None
    context_window: int | None = None
    timeout_seconds: int | None = Field(default=None, ge=30)


class SkillTestBatchResponse(BaseModel):
    id: str
    iteration_id: str
    version_id: str
    test_set_id: str
    case_ids: list[str] = []
    status: str = "preparing"
    total_cases: int = 0
    finished_cases: int = 0
    provider_id: str | None = None
    model: str | None = None
    context_window: int | None = None
    timeout_seconds: int = 600
    error: str | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None


class SkillTestBatchesListResponse(BaseModel):
    items: list[SkillTestBatchResponse]
    total: int


class SkillIterationDetailResponse(BaseModel):
    iteration: SkillIterationResponse
    versions: list[SkillVersionResponse] = []
    test_sets: list[SkillTestSetResponse] = []
    batches: list[SkillTestBatchResponse] = []
    has_runs: bool = False


class SkillIterationComparisonResponse(BaseModel):
    test_set_id: str
    base_version_id: str | None = None
    target_version_id: str | None = None
    aligned_case_count: int = 0
    coverage_mismatch: bool = False
    versions: list[dict[str, Any]] = []
    cases: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
