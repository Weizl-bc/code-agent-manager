// 与 backend/app/api/schemas.py 对齐的 TypeScript 契约

/** 实例生命周期状态 (backend/models/instance_status.py) */
export type InstanceStatus =
  'starting' | 'idle' | 'running' | 'waiting_approval' | 'crashed' | 'stopped'

/** 轮次活动状态 (运行时) */
export type TurnActivity = 'idle' | 'executing' | 'waiting_approval'

/** 权限模式: 创建时仅 plan/default/auto, 运行中可切 acceptEdits/bypass */
export type PermissionMode =
  'plan' | 'default' | 'auto' | 'acceptEdits' | 'bypass'
export type CreatePermissionMode = 'plan' | 'default' | 'auto'

/** 挂起审批项 (backend/core/global_state.py add_approval) */
export interface ApprovalRecord {
  request_id: string
  tool_name: string
  description: string
  input: Record<string, unknown>
  permission_suggestions: Array<Record<string, unknown>>
  received_at: string
  status: string
}

/** 运行中排队的用户消息 (backend RuntimeState.queued_messages) */
export interface QueuedMessage {
  id: string
  text: string
  created_at: string
  /** 附带的图片 (可选) */
  images?: ImageAttachment[]
}

/** 图片附件 — 前端粘贴/上传后转为 base64 传输 */
export interface ImageAttachment {
  /** 纯 base64 串 (前端构造 data URI 预览, 去前缀后发给后端) */
  data: string
  /** MIME 类型, 如 image/png */
  media_type: string
}

/** POST /messages 的发送模式: 运行中可排队, 或中断当前轮直接引导 */
export type SendMessageMode = 'send' | 'queue' | 'steer'

/**
 * AskUserQuestion 的单个选项 (对齐 CLI sdk-tools.d.ts AskUserQuestionInput)。
 * preview 是「聚焦该选项时的预览」, 内容为 markdown (常见是等宽 ASCII 布局草图)。
 */
export interface QuestionOption {
  label: string
  description: string
  preview?: string
}

/**
 * AskUserQuestion 的单个问题。答案走 updatedInput.answers,
 * **键为 question 全文**、多选答案以 ", " 连接 —— 这是 CLI 回包的硬约束,
 * 键用下标或 header 都会被判为未作答 (unanswered/no_selection)。
 */
export interface ApprovalQuestion {
  question: string
  /** 短标签 (≤12 字符), 用作 chip */
  header: string
  options: QuestionOption[]
  /** true = 多选 (Checkbox), false = 单选 (Radio) */
  multiSelect: boolean
}

/** 实例视图 — GET /api/instances 响应 */
export interface Instance {
  id: string
  name: string
  project_path: string
  permission_mode: PermissionMode
  status: InstanceStatus
  pid: number | null
  session_id: string | null
  model: string | null
  total_cost_usd: number
  num_turns: number
  created_at: string
  last_active_at: string
  // ---- 运行时 (GlobalInstanceState) ----
  conversation_active: boolean
  turn_activity: TurnActivity
  pending_approvals: ApprovalRecord[]
  current_request_ids: string[]
  /** 当前轮运行期间排队的消息; 轮次结束后按序自动发送 */
  queued_messages: QueuedMessage[]
  last_event_seq: number
  last_result: Record<string, unknown> | null
  /** 最近一条 assistant 帧的 token 用量 (归一化); null = 尚无帧 */
  last_usage: TokenUsage | null
  message_count: number
  // ---- 上下文压缩 (backend compaction_store / dispatcher) ----
  /** CLI 正在压缩上下文 (status=compacting) — 详情页展示"压缩中" */
  compacting: boolean
  /** 本次压缩开始时间; 未压缩时为 null */
  compaction_started_at: string | null
  /** 累计压缩尝试次数 (含失败/中断) */
  compaction_count: number
  /** 最近一次压缩记录 (进行中的 running 也算) */
  last_compaction: CompactionRecord | null
  // ---- skill 挂载 (Phase 8) ----
  /** 记录里的挂载意图 (instances.skills); 改动走 PATCH /api/instances/{id}/skills */
  skills: string[]
  /**
   * init 实报的调用令牌 (如 `cam-managed:demo`); null = 尚未 init (事实未到),
   * [] = 实报为空清单 —— 两者含义不同, 前端按 null 显示"待确认"而非"未生效"。
   */
  session_skills: string[] | null
  /** 挂载意图与实报的对照; null = 事实未到 */
  skills_mount: SkillsMountStatus | null
  // ---- git 来源 (克隆创建时记录) ----
  /** 克隆来源 URL; null = project_path 是本地已有目录 (非 git 克隆) */
  git_url?: string | null
  /** 克隆目标分支; null = 走仓库默认分支 */
  git_branch?: string | null
  // ---- Claude Code Provider 绑定 ----
  /** 绑定的连接配置 id; null = 沿用后端进程环境 */
  provider_id?: string | null
  /** 连接配置展示名 (配置已删时为 null) */
  provider_name?: string | null
  // ---- 需求编排归属 ----
  requirement_id?: string | null
  parent_instance_id?: string | null
  instance_role?: 'standalone' | 'orchestrator' | 'worker'
  worker_role?: string | null
  task_status?: WorkerTaskStatus
  task_brief?: string | null
  /** 后台创建 (克隆/启动) 失败原因; 成功启动后为 null */
  start_error?: string | null
}

// ---------------------------------------------------------------- 需求编排 (requirements)

export type RequirementStatus =
  | 'draft'
  | 'planning'
  | 'running'
  | 'review'
  | 'completed'
  | 'failed'
  | 'cancelled'

export type WorkerTaskStatus =
  | 'none'
  | 'pending'
  | 'assigned'
  | 'done'
  | 'failed'
  | 'cancelled'

/** 需求工作区内的一个 Git 仓库 (克隆到 workspace_path 下独立子目录) */
export interface RequirementRepo {
  url: string
  branch: string | null
  name: string | null
  path: string | null
}

/** 需求列表/详情基础视图 (backend RequirementResponse) */
export interface Requirement {
  id: string
  title: string
  description: string
  status: RequirementStatus
  workspace_path: string
  git_url?: string | null
  git_branch?: string | null
  git_repos: RequirementRepo[]
  orchestrator_instance_id?: string | null
  plan: string
  summary: string
  default_provider_id?: string | null
  default_model?: string | null
  default_permission_mode: CreatePermissionMode
  default_skills: string[]
  max_children: number
  /** 后台正在克隆需求工作区; 完成前不能启动/创建子实例 */
  provisioning: boolean
  provision_error?: string | null
  brief_sent_at?: string | null
  created_at: string
  updated_at: string
  completed_at?: string | null
  // 聚合
  children_total: number
  children_active: number
  children_done: number
  children_failed: number
  children_cancelled: number
  worker_roles: string[]
  progress: number
  total_cost_usd: number
  pending_approval_count: number
  needs_resume: boolean
  orchestrator_running: boolean
}

/** 聚合审批项: 在实例审批上补充归属信息 */
export interface RequirementApproval extends ApprovalRecord {
  instance_id: string
  instance_name: string
  worker_role: string | null
  instance_role: string
}

/** GET /api/requirements/{id} */
export interface RequirementDetail extends Requirement {
  orchestrator: Instance | null
  children: Instance[]
  approvals: RequirementApproval[]
}

/** GET /api/requirements 查询参数 */
export interface RequirementListParams {
  q?: string
  status?: RequirementStatus
  page?: number
  page_size?: number
}

export interface RequirementsListResponse {
  items: Requirement[]
  total: number
  page: number
  page_size: number
}

/** POST /api/requirements — 至少一个 Git 仓库 */
export interface CreateRequirementPayload {
  title: string
  description?: string
  git_repos: Array<{ url: string; branch?: string | null }>
  permission_mode: CreatePermissionMode
  model?: string
  provider_id?: string | null
  skills?: string[]
  max_children?: number
  auto_start?: boolean
  /** true = 立即返回, 多仓库克隆/启动在后台完成 */
  background?: boolean
}

/** POST /api/requirements/{id}/children */
export interface CreateChildPayload extends CreateInstancePayload {
  worker_role: string
  task_brief?: string
}

/** 需求事件 (backend requirement_events, data 展开) */
export interface RequirementEvent {
  seq: number
  type: string
  created_at: string
  [key: string]: unknown
}

/** 挂载意图 vs init 实报的对照 (backend/app/api/schemas.py SkillsMountStatus) */
export interface SkillsMountStatus {
  ok: boolean
  /** 挂了却没生效 (该让用户看见) */
  missing: string[]
  /** 没挂却出现 (多半是残留目录) */
  extra: string[]
}

/** GET /api/instances 查询参数 (实例列表筛选) */
export interface InstanceListParams {
  /** 按名称或 ID 模糊查询 (大小写不敏感) */
  q?: string
  /** 生命周期状态精确过滤 */
  status?: InstanceStatus
  /** 页码 (1 起) */
  page?: number
  /** 每页条数 (1..100); 列表页用作"渐进加载窗口大小" */
  page_size?: number
}

/** GET /api/instances 分页响应 */
export interface InstancesListResponse {
  items: Instance[]
  /** 当前筛选条件下的实例总数 (分页前) */
  total: number
  page: number
  page_size: number
}

/** 归一化内容块 (backend/utils/content_utils.py normalize_content_blocks) */
export interface ContentBlock {
  type: string
  text?: string
  [key: string]: unknown
}

/**
 * 归一化 token 用量 (backend normalize_usage) —— 最近一条 assistant 帧的统计.
 * `context_tokens` = input + cache_read + cache_creation, 即该帧的上下文窗口大小.
 */
export interface TokenUsage {
  input_tokens: number
  output_tokens: number
  cache_read_input_tokens: number
  cache_creation_input_tokens: number
  context_tokens: number
}

/** 对话消息视图 — GET /api/instances/{id}/messages */
export interface ChatMessage {
  seq: number
  type: 'assistant' | 'user'
  subtype: string | null
  blocks: ContentBlock[]
  created_at: string
  /** 该 user 帧是上下文压缩摘要 (isCompactSummary), 前端折叠渲染且不切轮 */
  is_compact_summary?: boolean
  /** "outbound" = 用户主动发送; undefined = CLI 内部事件 (如 tool_result) */
  direction?: string
}

/** 上下文压缩记录状态: running=进行中, 其余为终态 */
export type CompactionStatus = 'running' | 'success' | 'failed' | 'interrupted'

/**
 * 单次上下文压缩记录 — GET /api/instances/{id}/compactions 每项.
 * metadata 保留 compact_boundary / 结束 status / 摘要帧的原始载荷.
 */
export interface CompactionRecord {
  id: number
  instance_id: string
  status: CompactionStatus
  /** manual = 用户 /compact; auto = 上下文超限自动触发 */
  trigger: 'manual' | 'auto' | null
  started_at: string
  completed_at: string | null
  pre_tokens: number | null
  post_tokens: number | null
  dropped_tokens: number | null
  duration_ms: number | null
  messages_summarized: number | null
  precomputed: boolean | null
  /** 压缩摘要正文 (user.isCompactSummary 的文本) */
  summary: string | null
  summary_seq: number | null
  summary_repeats: boolean
  error: string | null
  metadata: {
    boundary?: Record<string, unknown>
    status?: Record<string, unknown>
    summary_message?: Record<string, unknown>
    [key: string]: unknown
  }
}

/** GET /api/instances/{id}/compactions 响应 */
export interface CompactionsSnapshot {
  instance_id: string
  items: CompactionRecord[]
  count: number
  compacting: boolean
  compaction_started_at: string | null
}

// ---------------------------------------------------------------- 上下文用量 (context)

/** 查询明细级别: summary 只看窗口构成, full 追加记忆/技能/消息明细 */
export type ContextDetail = 'summary' | 'full'

/** 分类语义: used 已占用 / free 剩余 / buffer 压缩预留 / deferred 窗口外 */
export type ContextCategoryKind = 'used' | 'free' | 'buffer' | 'deferred'

/** 上下文窗口的一个构成分类 (backend ContextUsageCategory) */
export interface ContextUsageCategory {
  name: string
  tokens: number
  /** tokens / max_tokens 派生 (0-100) */
  percentage: number
  color: string | null
  kind: ContextCategoryKind | string | null
  is_deferred: boolean
}

/** 已加载的 CLAUDE.md / auto memory 文件 */
export interface ContextMemoryFile {
  path: string
  type: string | null
  tokens: number
}

export interface ContextSlashCommands {
  total_commands: number
  included_commands: number
  tokens: number
}

export interface ContextSkillFrontmatter {
  name: string
  source: string | null
  tokens: number
}

export interface ContextSkills {
  total_skills: number
  included_skills: number
  tokens: number
  skill_frontmatter: ContextSkillFrontmatter[]
}

/** 对话消息的 token 构成 (仅 full 明细返回) */
export interface ContextMessageBreakdown {
  tool_call_tokens: number
  tool_result_tokens: number
  attachment_tokens: number
  assistant_message_tokens: number
  user_message_tokens: number
  redirected_context_tokens: number
  unattributed_tokens: number
  tool_calls_by_type: Array<Record<string, unknown>>
  attachments_by_type: Array<Record<string, unknown>>
}

/**
 * GET /api/instances/{id}/context 响应 (backend ContextUsageResponse).
 * 实时拉取、不落库 —— fetched_at 即本次快照时间。
 */
export interface ContextUsage {
  instance_id: string
  detail: ContextDetail
  fetched_at: string
  model: string | null
  /** 已占用 token (不含 free/buffer 分类) */
  total_tokens: number
  max_tokens: number | null
  raw_max_tokens: number | null
  percentage: number
  autocompact_source: string | null
  auto_compact_threshold: number | null
  is_auto_compact_enabled: boolean | null
  categories: ContextUsageCategory[]
  memory_files: ContextMemoryFile[]
  mcp_tools: Array<Record<string, unknown>>
  agents: Array<Record<string, unknown>>
  slash_commands: ContextSlashCommands | null
  skills: ContextSkills | null
  message_breakdown: ContextMessageBreakdown | null
  api_usage: Record<string, unknown> | null
}

/** 增量事件 — GET /api/instances/{id}/events (data 展开到顶层) */
export interface ConversationEvent {
  seq: number
  type: string
  subtype: string | null
  created_at: string
  [key: string]: unknown
}

/** 写操作响应快照 — send/resolve/permission 接口 */
export interface RuntimeSnapshot {
  instance_id: string
  status: string
  conversation_active: boolean
  turn_activity: string
  pending_approvals: ApprovalRecord[]
  current_request_ids: string[]
  queued_messages: QueuedMessage[]
  last_event_seq: number
  last_result: Record<string, unknown> | null
  last_usage: TokenUsage | null
  message_count: number
  compacting: boolean
  compaction_started_at: string | null
  compaction_count: number
  last_compaction: CompactionRecord | null
  last_active_at: string
}

/** PATCH /api/instances/{id}/model 请求体 */
export interface InstanceModelUpdateBody {
  model: string
}

/**
 * 模型切换结果 (backend/app/api/schemas.py SetModelResponse) — 仅 CLI 确认成功 (200) 时返回.
 * CLI 明确拒绝 → HTTP 502 (detail 带原因); 超时未裁决 → HTTP 504 (在途登记保留, 迟到裁决仍落账;
 * 含"上一条切换尚未裁决"的在途冲突); 模型不在可用清单 → 422; 实例不存在 → 404 / 进程未连接 → 410.
 * 均走 axios 异常分支, 见 api/instances.ts setModel。
 */
export interface SetModelResult {
  status: 'applied'
  model: string | null
  instance: RuntimeSnapshot
}

/** POST /api/instances 请求体 */
export interface CreateInstancePayload {
  name: string
  /** 本地已有目录绝对路径; 与 git_url 二选一 (本地来源模式必填) */
  project_path?: string
  permission_mode: CreatePermissionMode
  /** 实例启动使用的 Claude 模型; 后端强校验必填 (创建表单默认预选系统默认模型) */
  model: string
  /** 启动即挂载的 skill slug 列表 (可空); 让第一个会话就能带上 skill */
  skills?: string[]
  /** git 仓库 URL (克隆来源); 给定时后端克隆到 data/repos 并忽略 project_path */
  git_url?: string
  /** 克隆目标分支; 缺省走仓库默认分支 */
  git_branch?: string
  /** 启动使用的 Claude Code Provider; 缺省取系统设置中的活动 Provider */
  provider_id?: string | null
  /** true = 立即返回 starting 占位, 克隆/启动在后台完成 */
  background?: boolean
}

/** PATCH /api/instances/{id}/skills 请求体 — 整集替换, 空列表 = 清空挂载 */
export interface SetSkillsPayload {
  skills: string[]
}

/** PATCH /api/instances/{id}/provider 请求体 — null = 解除绑定 */
export interface SetProviderPayload {
  provider_id: string | null
}

/** POST /api/instances/{id}/approvals/{request_id}/resolve 请求体 */
export interface ResolveApprovalBody {
  behavior: 'allow' | 'deny'
  /** allow 必填 (回显或修改后的工具入参) */
  updated_input?: Record<string, unknown>
  /** deny 必填 (拒绝原因) */
  message?: string
}

/**
 * 子 agent 任务状态 (backend/models/task_events.py):
 * running/pending 视为活跃; 其余 (completed/failed/killed/refused/cancelled/skipped) 为终态.
 * 后端归一化时未知状态原样透传, UI 按未识别状态回退展示.
 */
export type SubagentTaskStatus =
  | 'running'
  | 'pending'
  | 'completed'
  | 'failed'
  | 'killed'
  | 'refused'
  | 'cancelled'
  | 'skipped'

/** 单条子 agent 任务记录 — GET /api/instances/{id}/tasks 每项 (task_events 解析视图) */
export interface SubagentTask {
  task_id: string
  tool_use_id?: string | null
  subagent_type?: string | null
  task_type?: string | null
  description?: string | null
  prompt?: string | null
  is_backgrounded?: boolean | null
  spawn_depth?: number | null
  parent_task_id?: string | null
  status: SubagentTaskStatus
  /** 最近一次执行中的工具名 (task_progress) */
  current_tool?: string | null
  /** 耗时 ms (task_progress/notification 的 usage.duration_ms) */
  duration_ms?: number | null
  /** 累计 token 数 */
  total_tokens?: number | null
  /** 工具调用次数 */
  tool_uses?: number | null
  started_at?: string
  updated_at?: string
  completed_at?: string | null
  summary?: string | null
  output_file?: string | null
  error?: string | null
}

/** GET /api/instances/{id}/tasks 响应 (backend/app/api/schemas.py TaskSnapshot) */
export interface TasksSnapshot {
  instance_id: string
  tasks: SubagentTask[]
  active_count: number
  /** 最近一轮 result 的 subagent_stats 聚合 */
  stats: Record<string, unknown> | null
  updated_at: string
}

// ---------------------------------------------------------------- 系统设置 (settings)

/** 单个模型价格 (元/百万 Token); input/output 均可选, 缺省表示未知 */
export interface ModelPrice {
  input?: number | null
  output?: number | null
}

/** GET / PUT /api/settings/models (backend/app/schemas.py ModelSettingsResponse) */
export interface ModelSettings {
  /** 可用模型标识列表 (短别名或完整 ID, 如 "fable" / "claude-opus-5") */
  available_models: string[]
  /** 默认模型, 必须出现在 available_models 中 */
  default_model: string
  /** 最近一次更新的 ISO 时间; 从未更新过为空字符串 */
  updated_at: string
  /** 按模型标识的价格映射 (元/百万 Token); 无价格的模型不出现在此 */
  model_pricing: Record<string, ModelPrice>
}

// ------------------------------------------------------------ 项目配置 (settings/projects)

/** 常用 Git 仓库配置 (backend ProjectProfile) */
export interface ProjectConfig {
  id: string
  /** 中文展示名 (唯一) */
  name: string
  git_url: string
  /** 空字符串 = 仓库默认分支 */
  git_branch: string
  created_at: string
  updated_at: string
}

export interface ProjectConfigPayload {
  name: string
  git_url: string
  git_branch?: string
}

export interface ProjectConfigListResponse {
  projects: ProjectConfig[]
  total: number
  updated_at: string
}

// ---------------------------------------------------------------- skill 库 (settings/skills)

/** skill 落点: skill = skills/ (进模型可见清单), command = commands/ (只进斜杠命令表) */
export type SkillKind = 'skill' | 'command'

/** 库列表项 — 不含正文 (backend/app/api/schemas.py SkillSummary) */
export interface SkillSummary {
  /** 目录名 + 调用令牌后半段 (`/cam-managed:<slug>`); 建后不可改 */
  slug: string
  description: string
  kind: SkillKind
  created_at: string
  updated_at: string
}

/** 库详情 — 含 SKILL.md 正文 */
export interface SkillDetail extends SkillSummary {
  body: string
}

/** GET /api/settings/skills 响应 */
export interface SkillListResponse {
  items: SkillSummary[]
  total: number
}

// ---------------------------------------------------------------- skill tests

export type SkillTestStatus =
  | 'preparing'
  | 'running'
  | 'succeeded'
  | 'failed'
  | 'timeout'
  | 'stopped'

export type SkillTestVerdict = 'pending' | 'pass' | 'fail'

/** 一次 skill 测试运行 — GET /api/skill-tests/{id} */
export interface SkillTest {
  id: string
  name: string
  skill_slug: string
  skill_name: string
  skill_description: string
  skill_source: 'library' | 'inline'
  skill_text: string
  params: Record<string, string>
  template: string
  rendered_prompt: string
  instance_id: string | null
  workspace_path: string
  status: SkillTestStatus
  error: string | null
  warnings: string[]
  evidence: {
    skill_loaded?: boolean
    skills_loaded?: string[]
    skill_invoked?: boolean
    script_calls?: { command?: string; output?: string; is_error?: boolean }[]
    result_subtype?: string | null
    /** 入参落盘映射: key -> 工作区相对路径 (inputs/...) */
    param_files?: Record<string, string>
    artifacts?: string[]
    /** 终态快照: 上下文压缩记录 (新的在前, 含摘要正文与原始载荷) */
    compactions?: CompactionRecord[]
    compaction_count?: number
    /** 终态快照: 子 agent 任务记录 */
    subtasks?: SubagentTask[]
    subtask_count?: number
    /** 最近一轮 result 的子 agent 聚合用量 */
    subagent_stats?: Record<string, unknown> | null
  }
  verdict: SkillTestVerdict
  verdict_note: string
  cost_usd: number
  num_turns: number
  provider_id: string | null
  model: string | null
  /** 本次运行声明的上下文窗口 (tokens); null = 未设置 */
  context_window: number | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  iteration_id: string | null
  version_id: string | null
  test_set_id: string | null
  case_id: string | null
  batch_id: string | null
  input_tokens: number
  output_tokens: number
  cache_read_tokens: number
  cache_creation_tokens: number
  duration_ms: number
  final_output: string
  score: number | null
  score_reason: string
  scored_by: 'ai' | 'manual' | null
  judge_error: string | null
  judged_at: string | null
}

/** 运行列表轻量视图: 不含 skill_text/rendered_prompt/evidence/final_output 等大字段 */
export interface SkillTestSummary {
  id: string
  name: string
  skill_slug: string
  status: SkillTestStatus
  verdict: SkillTestVerdict
  score: number | null
  scored_by: 'ai' | 'manual' | null
  cost_usd: number
  num_turns: number
  input_tokens: number
  output_tokens: number
  cache_read_tokens: number
  cache_creation_tokens: number
  duration_ms: number
  model: string | null
  instance_id: string | null
  iteration_id: string | null
  version_id: string | null
  test_set_id: string | null
  case_id: string | null
  batch_id: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface SkillTestsListResponse {
  items: SkillTestSummary[]
  total: number
}

export interface CreateSkillTestPayload {
  name: string
  skill_source: 'library' | 'inline'
  skill_slug?: string
  skill_text?: string
  params: Record<string, string>
  template?: string
  provider_id?: string
  model?: string
  context_window?: number | null
  timeout_seconds?: number
}

/** trace 阶段 — GET /api/skill-tests/{id}/trace */
export interface SkillTestTraceStage {
  kind:
    | 'init' | 'user_message' | 'assistant_text' | 'tool_call' | 'result'
    | 'compaction' | 'compaction_summary' | 'subtask'
  seq?: number
  created_at?: string
  text?: string
  tool?: string
  input?: Record<string, unknown>
  output?: string | null
  is_error?: boolean | null
  tool_use_id?: string
  skills?: string[]
  subtype?: string
  cost_usd?: number
  num_turns?: number
  duration_ms?: number | null
  usage?: Record<string, unknown> | null
  // ---- 上下文压缩 ----
  trigger?: string | null
  pre_tokens?: number | null
  post_tokens?: number | null
  dropped_tokens?: number | null
  messages_summarized?: number | null
  precomputed?: boolean | null
  repeats?: boolean
  // ---- 子 agent 任务 ----
  task_id?: string
  status?: string
  description?: string | null
  subagent_type?: string | null
  current_tool?: string | null
  total_tokens?: number | null
  tool_uses?: number | null
  summary?: string | null
  error?: string | null
  event_count?: number
}

export interface SkillTestTrace {
  run_id: string
  instance_id: string | null
  stages: SkillTestTraceStage[]
}

// ------------------------------------------------------------ skill iterations

export interface SkillIteration {
  id: string
  name: string
  slug: string
  description: string
  param_keys: string[]
  template: string
  skill_source: 'library' | 'inline'
  default_provider_id: string | null
  default_model: string | null
  timeout_seconds: number
  /** 上下文窗口 (注入 MAX_CONTEXT_TOKENS + 自动压缩阈值, 100000-1000000); null = 不设置 */
  context_window: number | null
  judge_enabled: boolean
  judge_provider_id: string | null
  judge_model: string | null
  judge_rubric: string
  created_at: string
  updated_at: string
}

export interface SkillIterationSummary extends SkillIteration {
  version_count: number
  latest_version: number
  set_count: number
  run_count: number
  last_run_status: SkillTestStatus | null
}

export interface SkillIterationsListResponse {
  items: SkillIterationSummary[]
  total: number
}

export interface SkillVersion {
  id: string
  iteration_id: string
  version: number
  skill_text: string
  skill_name: string
  skill_slug: string
  change_note: string
  created_at: string
  /** 创建响应: frontmatter name 是否被自动统一为迭代 slug */
  name_normalized?: boolean
}

export interface SkillFilePayload {
  path: string
  content: string
  encoding?: 'text' | 'base64'
}

export interface SkillVersionFile {
  path: string
  content: string
  encoding: string
  size: number
}

export interface SkillZipExtract {
  skill_text: string
  skill_name: string
  skill_slug: string
  files: SkillVersionFile[]
}

export interface SkillTestSet {
  id: string
  iteration_id: string
  name: string
  description: string
  created_at: string
  case_count?: number
}

export interface SkillTestCase {
  id: string
  test_set_id: string
  name: string
  params: Record<string, string>
  expected: string
  sort_order: number
  created_at: string
}

export type SkillBatchStatus = 'preparing' | 'running' | 'succeeded' | 'failed' | 'stopped'

export interface SkillTestBatch {
  id: string
  iteration_id: string
  version_id: string
  test_set_id: string
  case_ids: string[]
  status: SkillBatchStatus
  total_cases: number
  finished_cases: number
  provider_id: string | null
  model: string | null
  context_window: number | null
  timeout_seconds: number
  error: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface SkillIterationDetail {
  iteration: SkillIteration
  versions: SkillVersion[]
  test_sets: SkillTestSet[]
  batches: SkillTestBatch[]
  has_runs: boolean
}

export interface CreateSkillIterationPayload {
  name: string
  skill_source: 'library' | 'inline'
  skill_slug?: string
  skill_text?: string
  param_keys: string[]
  template?: string
  description?: string
  default_provider_id?: string
  default_model?: string
  timeout_seconds?: number
  context_window?: number | null
  judge_enabled?: boolean
  judge_provider_id?: string
  judge_model?: string
  judge_rubric?: string
  initial_params?: Record<string, string>
  files?: SkillFilePayload[]
}

export interface VersionDeltas {
  score: number | null
  duration_ms: number | null
  tokens: number | null
  cost_usd: number | null
  success_rate: number | null
}

export interface VersionMetrics {
  version_id: string
  version?: number
  batch_id: string | null
  run_count: number
  succeeded_count: number
  success_rate: number | null
  avg_score: number | null
  scored_count: number
  avg_duration_ms: number | null
  total_tokens: number
  avg_cost_usd: number | null
  is_base?: boolean
  deltas?: VersionDeltas | null
}

export interface CaseComparisonCell {
  run_id: string
  score: number | null
  status: SkillTestStatus
  duration_ms: number | null
  cost_usd: number | null
}

export interface CaseComparisonRow {
  case_id: string
  case_name: string
  base: CaseComparisonCell | null
  target: CaseComparisonCell | null
  score_delta: number | null
}

/** 版本对比页的运行明细 — 该测试集下每一次运行及其分数 */
export interface ComparisonRun {
  run_id: string
  name: string
  version_id: string
  version: number | null
  case_id: string
  case_name: string
  status: SkillTestStatus
  verdict: SkillTestVerdict
  score: number | null
  scored_by: 'ai' | 'manual' | null
  duration_ms: number
  created_at: string
}

export interface SkillIterationComparison {
  test_set_id: string
  base_version_id: string | null
  target_version_id: string | null
  aligned_case_count: number
  coverage_mismatch: boolean
  versions: VersionMetrics[]
  cases: CaseComparisonRow[]
  runs: ComparisonRun[]
}

/** POST /api/settings/skills 请求体 */
export interface CreateSkillPayload {
  slug: string
  description: string
  body: string
  kind: SkillKind
}

/**
 * PUT /api/settings/skills/{slug} 请求体 — 只改提供的字段.
 * 不支持改名: 传 slug 即 422 (后端显式声明而非静默忽略), 故这里不带该字段。
 */
export interface UpdateSkillPayload {
  description?: string
  body?: string
  kind?: SkillKind
}

// ------------------------------------------------ Provider (Claude Code 连接配置)

/**
 * 一套 Claude Code CLI 连接配置 (cc-switch 式 Provider).
 * 字段一一对应注入子进程的 ANTHROPIC_* 环境变量; 空字符串 = 不覆盖该变量。
 */
export interface ProviderProfile {
  id: string
  /** 配置名称 (唯一), 展示与选择用 */
  name: string
  /** ANTHROPIC_BASE_URL */
  base_url: string
  /** ANTHROPIC_AUTH_TOKEN */
  auth_token: string
  /** ANTHROPIC_API_KEY */
  api_key: string
  /** ANTHROPIC_MODEL — 全局默认模型 */
  model: string
  opus_model: string
  sonnet_model: string
  haiku_model: string
  fable_model: string
  created_at: string
  updated_at: string
}

/** POST / PUT /api/settings/providers 请求体 */
export type ProviderPayload = Omit<ProviderProfile, 'id' | 'created_at' | 'updated_at'>

/** GET /api/settings/providers 响应 */
export interface ProviderListResponse {
  /** 全局默认 Provider; 之后新建的实例缺省绑定它 */
  active_id: string | null
  providers: ProviderProfile[]
  updated_at: string
}

/** 钉钉通知事件开关 */
export interface NotifyEvents {
  /** 批次跑完 (成功/失败) 推汇总消息 */
  batch_finished: boolean
  /** 单条用例失败/超时推即时告警 (同一批次只推首条) */
  run_failed: boolean
}

/** GET / PUT /api/settings/notify 响应 */
export interface NotifySettings {
  enabled: boolean
  webhook_url: string
  secret: string
  mention_all: boolean
  /** 系统访问地址, 用于消息里的回链; 公网访问时必须配置 */
  base_url: string
  events: NotifyEvents
  updated_at: string
}

/** PUT /api/settings/notify 请求体 */
export type NotifySettingsPayload = Omit<NotifySettings, 'updated_at'>
