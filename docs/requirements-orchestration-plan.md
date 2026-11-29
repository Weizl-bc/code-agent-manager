# 需求编排（Requirements Orchestration）落地方案

> 状态：v1 已实施（2026-10-21），迁移 0006/0007 已应用。
> 目标：在现有「实例管理」之上增加「需求」维度，由需求编排实例统一管理前端/后端等子实例。
>
> **实施修订**：需求工作区改为**仅 Git 仓库**，且支持配置**多个仓库**。
> 后端把每个仓库克隆到 `data/repos/requirements/req-<shortid>/<repo-name>/`，
> `requirements.workspace_path` 指向该父目录，`git_repos`（JSON）记录
> `{url, branch, name, path}`；新建需求 API 不再接受本地路径。
> 子实例创建时可直接从这些已克隆仓库中选择项目目录。
>
> **异步创建**：Web UI 创建需求时带 `background=true`，后端先落需求记录并立即返回，
> 多仓库克隆与 `auto_start` 在后台线程完成；详情页展示 `provisioning` / `provision_error`，
> 并支持 `POST /{id}/provision` 重试。实例创建同样支持 `background=true`，
> 先返回 `starting` 占位，克隆/启动在后台完成，失败原因写入 `instances.start_error`。

## 0. 结论与核心决策

可行。现有 `Instance` 已经是「一个独立 Claude CLI 进程 + 独立项目目录 + 独立审批/事件流」的成熟执行单元，
只需要补三层：

1. **需求实体**：承载需求描述、状态、计划、验收和子实例归属。
2. **编排实例**：需求自己的主实例，本质仍是普通 `Instance`，额外拥有一个受控的 CAM 控制面。
3. **子实例**：普通 `Instance`，通过 `requirement_id + parent_instance_id + worker_role` 归属到需求。

| 决策点 | 方案 |
|---|---|
| 需求是否等于实例 | 否。需求是一等实体，编排实例是需求的主实例 |
| 子实例由谁创建 | **v1 由用户在需求页创建**；v2 开放编排实例通过受控 MCP 工具创建 |
| 编排实例如何管理子实例 | CAM 内置 HTTP MCP 控制面（`mcp__cam__*`），不走 Bash/HTTP 裸调 |
| 子实例完成后如何唤醒编排实例 | `GlobalInstanceState` 结果监听 + RequirementCoordinator + 一次性 watch |
| 同一仓库并行编辑 | v1 使用独立目录并做冲突拦截；v2 增加 git worktree |
| 前端入口 | 新增固定菜单「需求列表」；需求详情是可关闭标签页 |

---

## 1. 目标与非目标

### 1.1 v1 目标

- 新增需求列表、需求详情、创建需求、启动/恢复/取消/验收。
- 需求内创建前端、后端等子实例，子实例复用现有实例能力（模型、Provider、skill、审批、成本、事件）。
- 编排实例可以：
  - 查看需求与子实例列表；
  - 给指定子实例下发任务；
  - 订阅子实例完成/崩溃事件，被唤醒后读取输出并继续派活；
  - 维护需求计划、更新子任务状态；
  - 提交验收或失败结论。
- 需求页聚合：子实例状态、任务进度、总成本、所有待审批项、活动时间线。
- 服务重启后可恢复：编排实例和子实例都会被标记停止，用户可以一键恢复编排实例并按需重启子实例。
- 现有实例列表/详情/API 行为保持不变；旧数据无损迁移。

### 1.2 v1 非目标

- 编排实例自动创建/删除/终止子实例（留给 v2，且需要显式开关）。
- 自动 git merge / PR / 部署。
- 跨需求调度、全局并发队列、需求级预算硬限制。
- 钉钉/IM 需求审批推送（沿用 Web 审批）。
- 自动验收；验收必须由用户点击完成。

---

## 2. 核心概念与状态机

### 2.1 角色

| 角色 | `instance_role` | 说明 |
|---|---|---|
| 普通实例 | `standalone` | 现有实例，`requirement_id = NULL` |
| 编排实例 | `orchestrator` | 每个需求一个，`parent_instance_id = NULL` |
| 子实例 | `worker` | `parent_instance_id = 编排实例 id`，`worker_role = frontend/backend/...` |

### 2.2 需求状态

| 状态 | 含义 | 进入方式 |
|---|---|---|
| `draft` | 已创建，编排实例未启动 | 创建需求 |
| `planning` | 编排实例已启动，尚未开始派活 | `start` |
| `running` | 已创建子实例或已下发任务 | 首次 `send_task` / 创建子实例 |
| `review` | 编排实例提交完成，等待用户验收 | MCP `finish_requirement(outcome="review")` |
| `completed` | 用户验收通过 | 用户点击「验收完成」 |
| `failed` | 编排实例或用户判定失败 | MCP `finish_requirement(outcome="failed")` 或用户操作 |
| `cancelled` | 用户取消，所有实例已停止 | 用户点击「取消需求」 |

`waiting_approval` 不持久化为需求状态，而是由「所有实例的 pending approvals 数量」实时计算；
列表卡片显示「待审批 N」，避免需求状态频繁抖动。

### 2.3 子任务状态（持久化在实例上）

| `task_status` | 含义 |
|---|---|
| `none` | 非子实例 |
| `pending` | 已创建，尚未分配任务 |
| `assigned` | 编排实例已下发任务 |
| `done` | 编排实例确认完成 |
| `failed` | 编排实例或用户标记失败 |
| `cancelled` | 任务取消 |

子实例「正在运行」由现有 `InstanceStatus`（running/idle/waiting_approval/crashed/stopped）表达，
不要复制到 `task_status`，避免两个状态源打架。

### 2.4 状态转换

```
create ──> draft ──start──> planning ──send_task/child──> running
                                                    │
                                                    ├──finish(review)──> review ──用户验收──> completed
                                                    ├──finish(failed)──> failed
                                                    └──cancel──────────> cancelled
```

规则：
- `draft` 允许提前创建子实例；启动时初始 brief 会带上这些子实例。
- `review` 状态下用户仍可给编排实例发消息，发送即回到 `running`。
- `completed`/`cancelled` 是终态；需要继续工作走 `reopen`（回到 running）或新建需求。
- 编排实例崩溃不自动改需求状态；详情页根据编排实例 `crashed/stopped` 显示「需要恢复」。

---

## 3. 总体架构

```
┌──────────────────────────── Web UI ────────────────────────────┐
│ 需求列表 / 需求详情（编排对话、子实例、聚合审批、活动时间线）      │
└───────────────────────────────┬────────────────────────────────┘
                                │ HTTP
┌───────────────────────────────▼────────────────────────────────┐
│ FastAPI                                                        │
│  /api/requirements/*        /api/instances/*（保持不变）        │
│  /mcp/orchestrator  ←── HTTP MCP（Bearer capability token）     │
│                                                                │
│  RequirementService ── 需求 CRUD / 子实例创建 / 状态聚合         │
│  RequirementCoordinator ── 子实例事件监听 / watch / 唤醒父实例   │
│  MessagingService ── 统一 communicator 创建与消息发送（API 共用）│
│  ProcessManager / InstanceRegistry / GlobalInstanceState / Store│
└───────────────┬───────────────────────────────┬────────────────┘
                │ NDJSON stdin/stdout            │ NDJSON
┌───────────────▼──────────────┐  ┌──────────────▼───────────────┐
│ 编排实例 Claude CLI          │  │ 子实例 Claude CLI × N        │
│ cwd = requirement workspace   │  │ cwd = 各自 project_path      │
│ 挂 cam MCP + 系统提示词       │  │ 现有实例能力                 │
└──────────────────────────────┘  └──────────────────────────────┘
```

关键点：
- 编排实例和子实例都是真正的 `Instance`，复用现有生命周期、审批、费用、事件、上下文压缩。
- 编排实例的「管理能力」只来自 MCP 工具，不依赖让模型自己拼 HTTP 或 shell 命令。
- 子实例完成事件从 `GlobalInstanceState.record_result` 扩散，Coordinator 统一处理，避免在
  `MessageDispatcher` 里散落需求逻辑。

---

## 4. 数据模型

### 4.1 `requirements` 表（新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT PK | UUID |
| `title` | TEXT | 需求标题 |
| `description` | TEXT | 需求正文（Markdown） |
| `status` | TEXT | draft/planning/running/review/completed/failed/cancelled |
| `workspace_path` | TEXT | 编排实例 cwd；多仓库工作区根（`data/repos/requirements/req-<shortid>`） |
| `git_url` / `git_branch` | TEXT | 首个仓库的来源记录（兼容展示） |
| `git_repos` | TEXT | JSON 数组：`[{url, branch, name, path}]`，每个仓库克隆到工作区独立子目录 |
| `orchestrator_instance_id` | TEXT | 编排实例 id |
| `plan` | TEXT | 编排实例维护的计划（Markdown） |
| `summary` | TEXT | 最终结论/验收说明 |
| `default_provider_id` / `default_model` | TEXT | 子实例和编排实例默认值 |
| `default_permission_mode` | TEXT | 默认 `default` |
| `default_skills` | TEXT | JSON 数组，默认 `[]` |
| `allow_orchestrator_create_children` | INTEGER | v1 固定 0；v2 开关 |
| `max_children` | INTEGER | 默认 8，服务端硬限制 |
| `orchestrator_token_hash` | TEXT | MCP capability token 的 SHA-256，不存明文 |
| `brief_sent_at` | TEXT | 初次 brief 已发送时间，保证 start 幂等 |
| `created_at` / `updated_at` / `completed_at` | TEXT | ISO-8601 |

索引：`status + updated_at`、`updated_at`。

### 4.2 `instances` 表（新增列）

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `requirement_id` | TEXT | NULL | 归属需求 |
| `parent_instance_id` | TEXT | NULL | 子实例的父编排实例 |
| `instance_role` | TEXT | `standalone` | standalone/orchestrator/worker |
| `worker_role` | TEXT | NULL | frontend/backend/test/... |
| `task_status` | TEXT | `none` | 见 2.3 |
| `task_brief` | TEXT | NULL | 最近一次派给该子实例的任务正文（截断存储） |

索引：`requirement_id + instance_role`。

> 注意：`SQLiteStore/PgStore` 的 `get_instance/list_instances` 都是 `SELECT *`，读路径不用改；
> 但两边的 `upsert_instance` 是显式列清单，必须同步增加这 6 列。

### 4.3 `requirement_events` 表（新增）

| 字段 | 说明 |
|---|---|
| `id` | 自增主键 |
| `requirement_id` | 需求 id |
| `seq` | 需求内递增序号，唯一键 `(requirement_id, seq)` |
| `event_type` | created/started/orchestrator_spawned/child_created/task_sent/child_turn_completed/notification_sent/... |
| `data` | JSON 文本 |
| `created_at` | ISO-8601 |

用途：需求页「动态」时间线、问题排查、恢复时构造摘要。全部事件写入都做异常兜底，不阻断主流程。

### 4.4 迁移

- 新增 `backend/app/schema/sqlite/0006_requirements.sql`
- 新增 `backend/app/schema/pgsql/0006_requirements.sql`
- 新增 `0007_requirement_git_repos.sql`（两方言）：`requirements.git_repos` 多仓库清单
- SQLite 的 `ALTER TABLE ADD COLUMN` 不带 `IF NOT EXISTS`（沿用现有约定）；PG 带 `IF NOT EXISTS`。
- 迁移顺序：先建 `requirements`/`requirement_events`，再给 `instances` 加列；旧实例自动获得
  `instance_role='standalone'`、`task_status='none'`、其余 NULL。
- 增加一条「v5 旧库升级」测试：插入旧实例记录 → 跑 v6 → 断言旧字段不变、新字段默认值正确。

### 4.5 Store / Model 改动

- `backend/app/models/requirement.py`：新增 `Requirement`，`to_dict/from_dict`，默认值与
  `RequirementStatus` 常量。
- `backend/app/models/instance.py`：新增 6 个字段的构造参数、`to_dict`、`from_dict` 默认值。
- `backend/app/storage/base.py`：新增
  `upsert_requirement/get_requirement/list_requirements/delete_requirement`，
  `append_requirement_event/query_requirement_events/max_requirement_event_seq`。
- `backend/app/storage/sqlite_store.py`、`pg_store.py`：实现上述方法，更新 `upsert_instance` 列清单。
- `backend/app/api/schemas.py`：`InstanceResponse` 增加新字段（旧前端会忽略），新增需求相关 schema。

---

## 5. 后端设计

### 5.1 新增模块

| 文件 | 职责 |
|---|---|
| `backend/app/services/requirement_service.py` | 需求 CRUD、启动/恢复/取消/验收、子实例创建、状态聚合、MCP token 管理 |
| `backend/app/services/requirement_coordinator.py` | 监听子实例 result/退出事件、watch 注册、唤醒编排实例、写需求事件 |
| `backend/app/services/messaging.py` | 从 `api/conversation.py` 抽出 communicator 获取/创建与发送逻辑，供 API、Coordinator 共用 |
| `backend/app/services/orchestrator_mcp.py` | 构建 FastMCP 实例、注册工具、鉴权中间件、调用方上下文 |
| `backend/app/orchestrator/prompt.py` | 编排系统提示词、初始 brief、恢复 brief、子实例事件消息模板 |
| `backend/app/orchestrator/mcp_config.py` | capability token 生成/哈希、MCP config JSON 写入/清理 |
| `backend/app/api/requirements.py` | 需求 API 路由 |
| `backend/tests/unit/test_requirement_*.py` | 单元/接口测试 |

### 5.2 RequirementService

职责边界：所有需求写操作都从这里走，API 和 MCP 工具共用同一套校验。

**生命周期方法**

| 方法 | 行为 |
|---|---|
| `create(req)` | 克隆 `git_repos`（1..10 个）到需求工作区并记录路径；写 requirements；状态 draft；可选 `auto_start` |
| `start(id)` | 幂等：无编排实例则创建并 spawn；已有且停止则 restart；首次发送 brief，写 `brief_sent_at`；状态 planning |
| `resume(id)` | 重启已停止/崩溃的编排实例，轮换 MCP token/config，发送恢复 brief（含 plan、子实例状态、最近事件）；不自动重启子实例 |
| `cancel(id)` | terminate 编排实例 + 所有活动子实例；状态 cancelled；写事件；保留历史与工作区 |
| `complete(id)` | 仅 review/running 允许；状态 completed、completed_at；写事件 |
| `reopen(id)` | failed/cancelled/completed → running；编排实例未运行则先 resume |
| `delete(id, cascade)` | 无子实例可只删需求；有子实例必须 `cascade=true`，purge 所有关联实例、删需求事件、删 MCP config，并清理 worktree（v2） |

**子实例方法**

| 方法 | 校验 |
|---|---|
| `create_child(req_id, req)` | 需求存在且未 completed/cancelled；子实例数 < max_children；路径存在/克隆成功；`worker_role` 非空；同一需求内活动子实例不得共用同一仓库根目录；默认值从需求继承 |
| `list_children(req_id)` | 从 registry 按 `requirement_id` 过滤，按 created_at 排序 |
| `aggregate(req_id)` | 汇总子实例数/活动数/done/failed、总成本、待审批、需恢复状态 |

**状态聚合**

- `pending_approvals`：编排实例 + 所有子实例的 live `pending_approvals`，每项补
  `instance_id/instance_name/worker_role`。
- `total_cost_usd`：所有关联实例 `total_cost_usd` 之和（含停止实例）。
- `needs_resume`：需求状态为 planning/running/review，且编排实例为 stopped/crashed。
- `progress`：`done` 子实例数 / 非 cancelled 子实例数；无子实例时为 0/0。

### 5.3 编排实例的启动

**workspace（多 Git 仓库）**

- 创建需求时必填 `git_repos`（1..10 个），后端逐个浅克隆到
  `data/repos/requirements/req-<shortid>/<repo-name>/`；
- `workspace_path` 是这个父目录，编排实例 cwd 指向它，可读取/集成所有仓库；
- 仓库名从 URL/路径推导并去重，单个克隆失败会删除整个需求工作区并返回 422；
- 删除需求（cascade）时只清理该生成目录，不动用户本地目录；取消需求保留现场。

**生成 MCP 凭证**

1. `secrets.token_urlsafe(32)` 生成明文 token；
2. `sha256(token)` 写入 `requirements.orchestrator_token_hash`；
3. 写 `data/mcp-configs/<orchestrator_instance_id>.json`：

```json
{
  "mcpServers": {
    "cam": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp/orchestrator",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

4. 文件放在 `data/` 下、workspace 之外；不要放进子实例可写目录。
5. 每次（重）启动轮换 token；旧 token 失效；purge 时删除 config 文件。

**启动命令新增参数**（`build_claude_command` 扩展）

```
--mcp-config <data/mcp-configs/<id>.json>
--strict-mcp-config
--append-system-prompt <编排系统提示词>
--allowedTools mcp__cam__get_requirement,mcp__cam__list_children,...（8 个工具逐项列出）
```

- 保留现有 `--plugin-dir`、`--model`、`--permission-mode`。
- `--strict-mcp-config` 让编排实例只使用 CAM 提供的 MCP，避免用户全局 MCP 干扰。
- 编排实例默认权限模式沿用需求的 `default_permission_mode`；MCP 工具本身已放行，不会每次弹审批。
- v2 可加 `--add-dir <worktree_root>` 和 `--max-budget-usd`。

**启动流程**

1. `ProcessManager.create(..., instance_role="orchestrator", requirement_id=...)`；
2. 注册实例（含新字段）→ 写 requirements.orchestrator_instance_id；
3. 通过 `MessagingService` 发送初始 brief；
4. 写 `brief_sent_at`，状态 planning。

### 5.4 MCP 控制面

**传输**

- 使用 Python `mcp` SDK 的 FastMCP，挂载到 FastAPI：`/mcp/orchestrator`。
- 鉴权：外层 ASGI 中间件读取 `Authorization: Bearer`，用 token hash 找到编排实例；
  拒绝非 orchestrator、已停止/崩溃、需求不存在的调用。
- 通过 `contextvars` 把 `requirement_id/orchestrator_instance_id` 传给工具函数。
- 若 Claude CLI 对 HTTP MCP 的兼容性有问题，降级为 stdio MCP server（工具实现不变，
  只改 config 生成和传输层）。Phase 0 先验证。

**工具清单（v1）**

| 工具 | 入参 | 行为 | 校验 |
|---|---|---|---|
| `get_requirement` | 无 | 返回需求标题/描述/状态/workspace/plan/默认配置/子实例数上限 | 调用者是该需求编排实例 |
| `list_children` | 无 | 子实例摘要：id/name/worker_role/task_status/运行状态/成本/待审批数/last_active_at/last_result | 仅本需求子实例 |
| `send_task` | `child_id, task, mode="queue"` | 发送任务；更新 task_brief；task_status: pending→assigned；写需求事件 | 子实例属于本需求且 parent 正确；任务 ≤20k；子实例未停止 |
| `watch_children` | `child_ids?, timeout_seconds=7200` | 一次性订阅子实例 turn_end/crashed；返回当前快照；已经结束的子实例直接在返回值里返回事件 | 仅本需求子实例；最多 50 个 |
| `get_child_output` | `child_id, max_chars=6000` | 返回最近 assistant 文本、last_result、task_status、待审批、git status/diff stat | 仅本需求子实例；输出截断 |
| `update_child_task` | `child_id, task_status, note?` | 更新子任务状态（assigned/done/failed/cancelled） | 仅本需求子实例；状态白名单 |
| `update_plan` | `plan_markdown` | 持久化需求计划，写事件 | ≤50k |
| `finish_requirement` | `summary, outcome="review"|"failed"` | 状态置 review/failed，写 summary/事件 | 仅编排实例；outcome 白名单 |

v2 再加 `create_child/restart_child/cancel_child`，并受
`allow_orchestrator_create_children`、`max_children`、路径白名单约束。

**工具实现原则**

- 工具直接调用 service，不经过 HTTP，避免鉴权二次跳转和端口依赖。
- 所有工具结果保持精简；子实例输出/ diff 默认截断，并标注 `truncated: true`。
- 任何越权/不存在都返回明确错误，让模型能自我纠正，而不是静默成功。
- 工具调用写需求事件（`task_sent`/`plan_updated`/`finish_requested`），便于审计。

### 5.5 子实例事件与唤醒

**监听点**

- `GlobalInstanceState.record_result()` 末尾增加结果监听列表；监听器在锁外调用，异常只记日志。
- `ProcessManager` 增加全局退出监听列表（与现有 per-instance exit hook 并存），
  子实例崩溃/被终止时通知 Coordinator。
- Coordinator 内部用单线程队列/锁串行处理，避免在 dispatcher 线程里做网络/锁等待。

**watch 语义**

- `watch_children` 是一次性订阅：某子实例结束后触发一次通知，然后移除该子实例 watch。
- 注册时先检查当前状态：
  - 已是 idle/crashed/stopped → 直接作为「已结束事件」在工具返回值中返回，不注册；
  - 正在运行/待审批 → 注册 watch。
- 通知事件类型：`turn_completed`、`crashed`、`stopped`。
- 默认不因 `waiting_approval` 唤醒编排实例；审批是用户职责，需求页集中展示。
- watch 存内存即可；服务重启后编排实例也会停止，恢复时由 recovery brief 重建上下文。

**唤醒消息**

Coordinator 通过 `MessagingService.send(parent_id, text, mode="queue")` 发送：

```
[CAM_CHILD_EVENT]
requirement_id: <id>
child_id: <id>
child_name: <name>
worker_role: backend
event: turn_completed | crashed | stopped
runtime_status: idle | crashed | stopped
task_status: assigned
last_result: {"subtype":"success","total_cost_usd":0.12}
last_assistant: "<最近 assistant 文本，截断>"
pending_approvals: 0
[/CAM_CHILD_EVENT]
```

- 父实例正在跑 → 自动排队，当前轮结束后发送；空闲 → 立即开始新一轮。
- 发送失败（父实例已停止）→ 写 `notification_failed` 需求事件，不重试；恢复时 brief 会带最近事件。
- 去重：发送前先移除 watch；同一子实例同一事件不会重复唤醒。
- 防循环：每次唤醒只处理一次；模型需要再次 `watch_children` 才会收到下一次通知。

**子实例新增通知**

用户创建子实例后，RequirementService 给编排实例发一条
`[CAM_CHILD_ADDED]` 消息（含当前子实例列表）。这样用户先建需求、再建子实例的流程中，
编排实例会被自然唤醒并开始派活。

### 5.6 MessagingService 抽取

当前 `_ensure_communicator` 在 `api/conversation.py` 内，Coordinator 不能直接复用。抽到
`services/messaging.py`：

- `ensure(instance_id) -> InstanceCommunicator`：校验进程存活、识别陈旧 communicator、
  必要时 `create_communicator`；
- `send(instance_id, text, mode="queue")`；
- `interrupt/resolve_approval` 等按需代理；
- `read_messages(instance_id, after, tail)`：运行态在册走 `GlobalInstanceState`；
  实例已停止时回退到 `Store` 的事件历史（需求页/子实例输出在重启后仍可读）。

`api/conversation.py` 改为调用该 service，行为保持不变；现有测试应全部通过。

### 5.7 API 设计

前缀 `/api/requirements`。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/` | 创建需求；body 含 title/description/workspace 或 git_url/默认模型等 |
| GET | `/` | 列表；q/status/page/page_size（与实例列表同风格） |
| GET | `/{id}` | 详情：需求 + 编排实例快照 + 子实例列表 + 聚合审批/成本/进度 |
| PATCH | `/{id}` | 编辑标题/描述（draft/planning 可用；plan 只由 MCP 更新） |
| POST | `/{id}/start` | 幂等启动编排实例并发送首次 brief |
| POST | `/{id}/resume` | 重启编排实例并发送恢复 brief |
| POST | `/{id}/cancel` | 终止编排实例+所有活动子实例，状态 cancelled |
| POST | `/{id}/complete` | 用户验收，review/running → completed |
| POST | `/{id}/reopen` | completed/failed/cancelled → running |
| DELETE | `/{id}?cascade=true` | 彻底删除需求及关联实例/事件/config；有子实例必须 cascade |
| POST | `/{id}/children` | 创建子实例（入参同 CreateInstanceRequest + worker_role/task_brief） |
| GET | `/{id}/children` | 子实例列表（详情已包含，提供轮询用） |
| GET | `/{id}/approvals` | 聚合待审批（带 instance_id/name/worker_role） |
| GET | `/{id}/events?after=` | 需求事件增量 |
| POST | `/{id}/messages` | 给编排实例发消息（body 同 SendMessageRequest） |
| GET | `/{id}/messages?after=&tail=` | 编排实例对话历史（停止后走 store 回退） |

约束：
- 子实例创建不接受客户端传 `requirement_id`，一律由路径决定，防止越权挂靠。
- 子实例的控制（启动/停止/审批/模型/skill）继续走现有 `/api/instances/{id}/*`，不重复造接口。
- `POST /messages` 在需求状态 review 时自动把状态改回 running；completed/cancelled 返回 409。

### 5.8 启动恢复与一致性

- 服务启动时 `load_persisted()` 会把所有实例标为 stopped；需求记录保持原状态。
- 详情返回 `needs_resume`；前端显示「编排实例已停止」与恢复按钮。
- `resume` 只重启编排实例；子实例由用户按需启动，避免自动重放任务。
- 恢复 brief 内容：
  - 需求标题/描述；
  - 最新 plan；
  - 所有子实例当前状态、task_status、task_brief 摘要；
  - 最近 N 条需求事件（child_turn_completed/notification_failed 等）；
  - 明确提示「上下文已丢失，请先核对子实例状态再继续派活」。
- 数据库写入失败：
  - 需求主记录/实例记录写入失败 → 向上抛错，不制造半状态；
  - 事件日志写入失败 → 记日志并继续（与现有 `_persist_for` 风格一致）。

### 5.9 安全与隔离

- MCP token 只存哈希；明文只在 `data/mcp-configs/` 的 0600 文件中（Windows 为本地部署，
  文件 ACL 尽力而为）。
- MCP 每次调用都校验：token → orchestrator 实例 → 进程存活 → 需求归属 → 子实例归属。
- 编排实例只拿到 8 个窄工具，没有创建/终止实例、没有任意 HTTP、没有文件系统 API。
- `--strict-mcp-config` + `--allowedTools` 精确列出工具，避免全局 MCP 注入。
- 子实例不注入 MCP config，无法反向控制 CAM。
- **同仓库并行编辑拦截（v1）**：
  - 子实例创建时解析 `project_path` 的 git 仓库根（`git rev-parse --show-toplevel`，非 git 则用规范化绝对路径）；
  - 同一需求内，非 stopped/crashed 的子实例不得共用同一仓库根/同一目录，否则 422 并提示改用
    独立目录或等待 worktree 支持；
  - 跨需求冲突不在 v1 范围，UI 只提示。
- **v2 worktree**：
  - 子实例可选项 `workspace_mode=worktree`，从需求仓库创建独立 worktree + `cam/<req>/<role>` 分支；
  - 编排实例通过 `--add-dir` 访问 worktree 根，读取 diff、跑测试、合并；
  - 清理：子实例 purge / 需求 cascade delete 时 `git worktree remove`，取消需求时保留现场。

---

## 6. 编排协议

### 6.1 编排系统提示词（要点）

通过 `--append-system-prompt` 注入，内容稳定、可版本化：

```
你是 Code Agent Manager 的需求编排实例（Tech Lead）。
你的工作区是 <workspace>。你管理属于当前需求的子实例（worker）。

职责：
1. 理解需求，先调用 update_plan 写入拆解计划（模块/接口/验收标准）。
2. 用 list_children 查看现有 worker。没有 worker 时，给出建议的前端/后端拆分，结束本轮等待用户创建。
3. 用 send_task 给 worker 下发任务。任务必须包含：上下文、目标、涉及目录、接口契约、验收标准、验证命令。
4. 下发后调用 watch_children 注册监听，然后结束本轮。不要轮询、不要空转。
5. 收到 [CAM_CHILD_EVENT] 后：get_child_output 读取结果 → 判断完成/失败/需要追问 →
   update_child_task 更新状态 → 必要时继续 send_task 并重新 watch。
6. 你可以检查和修改工作区中的集成代码，但不要修改正在运行的 worker 的工作目录。
7. 子实例的审批由用户处理；不要尝试代批。
8. 所有 worker 完成并验证后，调用 finish_requirement 提交 review 和总结。
9. 你不能创建、终止或删除实例；这些操作只能由用户执行。
```

### 6.2 初始 brief（用户消息）

```
[CAM_REQUIREMENT_START]
requirement_id: ...
title: ...
workspace: ...
defaults: model/provider/permission
children:
- id/name/worker_role/status/task_status
description:
<需求原文>
[/CAM_REQUIREMENT_START]

请先阅读需求，调用 update_plan 给出拆解和 worker 建议；如果没有 worker，结束本轮等待用户创建。
```

### 6.3 子任务模板

编排实例给子实例的 `send_task` 建议结构：

```
[CAM_TASK]
role: backend
goal: ...
context: <需求摘要 + 相关文件/接口>
scope: <允许修改的目录>
contract: <API/数据契约>
acceptance: <可验证标准>
verify: <测试命令>
report: 完成后用 3-6 条要点汇总改动、测试结果和遗留问题。
[/CAM_TASK]
```

后端不强制解析该格式，只做长度/归属校验；格式由系统提示词约束。

### 6.4 防失控规则

- 用户创建子实例（v1），编排实例没有实例创建权。
- max_children 默认 8，服务端硬限制。
- watch 一次性、去重、发送前移除；不会自动连续唤醒。
- 系统提示词明确「watch 后结束本轮，禁止轮询」。
- 取消需求立即终止所有活动实例；成本在列表/详情实时可见。
- v2 再加需求级 `max_budget_usd`（CLI 支持 `--max-budget-usd`，仅 `--print` 模式）。

---

## 7. 前端设计

### 7.1 路由与菜单

- 新增固定菜单「需求列表」，路径 `/requirements`，图标可用 `ProfileOutlined`。
- 需求详情 `/requirements/<id>` 是可关闭标签页，key 用 `req:<id>`，避免和实例 id 冲突。
- 现有实例列表仍然是首页 `/`；菜单顺序：需求列表、实例列表、技能库、系统设置。
- `appTabs` 增加 `TabKind = 'requirements' | 'requirement'`，新增
  `openRequirementsTab/openRequirementTab`，`isPinnedKey` 包含 requirements 列表。
- 关闭需求详情时优先回到需求列表，没有则回首页。
- App 初始化路由识别 `/requirements` 与 `/requirements/:id`；地址栏同步沿用现有逻辑。

### 7.2 页面与组件

| 文件 | 内容 |
|---|---|
| `pages/requirement-list/index.tsx` | 统计行、搜索/状态筛选、需求卡片、新建需求 |
| `pages/requirement-detail/index.tsx` | 组合页：头部、警告、概览、Tabs |
| `components/requirement-card/index.tsx` | 标题、状态、进度条、角色标签、成本、待审批、需恢复、更新时间 |
| `components/create-requirement-modal/index.tsx` | 标题/描述/工作区/默认模型 Provider 权限/是否立即启动 |
| `components/requirement-header/index.tsx` | 紧凑头部 + 启动/恢复/取消/验收/删除 |
| `components/requirement-chat/index.tsx` | MessageLog + 输入框（queue 发送）+ 排队提示 |
| `components/requirement-children/index.tsx` | 子实例卡片/列表 + 创建子实例按钮 |
| `components/requirement-approvals/index.tsx` | 复用 ApprovalCard，聚合审批 |
| `components/requirement-activity/index.tsx` | 需求事件时间线 |
| `components/create-child-instance-modal/index.tsx` | 复用/扩展现有创建实例弹窗，预设需求默认值 + worker_role/task_brief |
| `api/requirements.ts` | 需求 API 客户端 |
| `hooks/useRequirements.ts` | 列表 5s 轮询 |
| `hooks/useRequirementDetail.ts` | 详情 3s 轮询 |
| `hooks/useRequirementEvents.ts` | 事件增量轮询 |
| `hooks/useRequirementChat.ts` | 编排消息 tail + after 增量轮询 |

页面拆分遵守仓库「单文件 ≤200 行」约定，详情页只做组合，不把聊天/子实例/审批逻辑堆在一个文件。

### 7.3 需求列表

- PageHeader：标题「需求列表」，描述「按需求组织多个子实例，由编排实例统一调度」。
- 统计：进行中、待审批、待验收、已完成。
- 卡片：
  - 状态 Tag + 标题 + 工作区路径；
  - `Progress`：done/active children；
  - 子实例角色 Tag（frontend/backend/...）；
  - 成本合计、待审批数、更新时间；
  - 编排实例 stopped/crashed 且需求活跃 → 「需要恢复」警告 Tag；
  - 点击打开详情。
- 新建需求弹窗：标题、Markdown 描述、工作区（本地/Git）、默认模型/Provider/权限、是否立即启动。
- 空状态与筛选样式复用实例列表的 `app-surface` / `app-empty`。

### 7.4 需求详情

紧凑布局，自上而下：

1. **头部**：返回/标签、标题、状态、工作区、操作按钮（启动/恢复、取消、验收完成、删除）。
2. **警告条**：编排实例停止/崩溃；需要恢复；同一工作区冲突提示。
3. **概览**：子实例数、活动数、完成数、总成本、待审批数；需求默认配置。
4. **Tabs**：
   - **编排**：需求描述 + 最新计划（折叠）+ 编排实例对话 + 输入框；编排实例停止时输入禁用并提示恢复。
   - **子实例**：子实例卡片列表 + 「创建子实例」；每张卡显示 worker_role、task_status、运行状态、
     待审批、成本；操作：打开实例、启动/停止（复用实例 API）。
   - **审批**：聚合所有实例的 pending approvals，直接渲染 ApprovalCard 并调用现有 resolve API。
   - **动态**：需求事件时间线（created/started/child_created/task_sent/child_turn_completed/...）。
5. **验收区**：review 状态显示编排实例总结 + 「验收完成 / 打回继续」按钮。

### 7.5 子实例创建弹窗

- 复用现有 `CreateInstanceModal` 的字段：名称、本地路径/Git、权限模式、模型、Provider、skills。
- 需求模式额外字段：
  - `worker_role`（frontend/backend/test/...，可自由输入 + 常用选项）；
  - `task_brief`（可选，用户直接给子实例的初始任务说明）；
  - 项目路径默认从需求 `git_repos` 中选择（首个仓库），也可切换为其它已克隆仓库或自定义目录；
  提示「每个子实例必须使用不同目录/仓库」。
- 默认值来自需求：模型、Provider、权限模式、skills；可覆盖。
- 创建成功后：刷新详情；后端自动通知编排实例 `[CAM_CHILD_ADDED]`。

### 7.6 前端数据流

- 列表/详情都用现有 `usePolling`，不引入新的实时通道。
- 编排对话：
  - 首屏 `tail=200`；
  - 之后按 `last_seq` 增量拉取；
  - 发送默认 `mode=queue`（空闲立即发送，运行中排队），避免 409；
  - 复用 `MessageLog`，不展示子实例消息。
- 审批：详情每 5s 聚合拉取；处理后就地刷新。
- 创建/启动/取消后主动 refresh，不等待下一个轮询周期。

---

## 8. 关键流程

### 8.1 创建并启动需求

1. 用户填写需求 → `POST /api/requirements`（draft）。
2. 若勾选立即启动 → `POST /api/requirements/{id}/start`。
3. 后端创建编排实例（role=orchestrator），生成 MCP config，spawn，发送初始 brief。
4. 编排实例调用 `update_plan`，列出建议的 worker；没有子实例则结束本轮。
5. 需求状态 planning。

### 8.2 创建子实例

1. 用户在需求详情点「创建子实例」，选 worker_role、项目目录、模型等。
2. 后端校验路径/同仓库冲突，创建普通实例并写入 requirement_id/parent_instance_id/worker_role。
3. 后端给编排实例发 `[CAM_CHILD_ADDED]`（含当前子实例列表）。
4. 编排实例开始给子实例 `send_task`，task_status 变 assigned，需求状态 running。

### 8.3 子实例工作与唤醒

1. 编排实例 `send_task` → `MessagingService.send(child, task, queue)`。
2. 子实例 CLI 执行；期间审批在需求页/实例详情处理。
3. 子实例 result 到达 → GlobalState 通知 Coordinator。
4. Coordinator 追加需求事件，若存在 watch，则给编排实例发 `[CAM_CHILD_EVENT]` 并移除 watch。
5. 编排实例被唤醒 → `get_child_output` → 判断：
   - 没做完：`send_task` 追问 + 重新 `watch_children`；
   - 完成：`update_child_task(done)`；
   - 失败：`update_child_task(failed)` 并决定重派/上报。
6. 编排实例结束本轮，等待下一次事件或用户消息。

### 8.4 验收

1. 所有 worker done → 编排实例做集成/验证 → `finish_requirement(review, summary)`。
2. 需求状态 review，前端展示总结。
3. 用户检查子实例/工作区 → 「验收完成」→ completed；或「打回继续」→ reopen + 给编排实例发消息。

### 8.5 服务重启恢复

1. 后端重启，所有实例被标记 stopped；需求记录保持原状态。
2. 详情显示 `needs_resume`。
3. 用户点「恢复」→ `POST /resume`：
   - 轮换 MCP token/config；
   - 重启编排实例；
   - 发送恢复 brief（需求、plan、子实例状态、最近事件）。
4. 编排实例核对状态；用户按需在子实例卡片上点启动。
5. 编排实例继续派活/验收。

### 8.6 取消与删除

- 取消：terminate 编排实例 + 所有活动子实例；状态 cancelled；保留实例/对话/工作区。
- 删除：必须 `cascade=true`；purge 关联实例、需求事件、MCP config；v2 清理 worktree。
- 删除是破坏性操作，前端二次确认并显示将删除的实例列表。

---

## 9. 分阶段实施

### Phase 0：MCP 可行性 spike（0.5-1 天）

- 在当前 Claude CLI v2.1.303 上验证：
  - `--mcp-config` HTTP 类型 + Authorization header；
  - `--strict-mcp-config`；
  - `--allowedTools` 对 `mcp__cam__*` 生效，不弹审批；
  - `--append-system-prompt` 与 NDJSON 模式兼容；
  - FastMCP 挂载在 FastAPI 下，工具能拿到调用方上下文。
- 产出：一个最小 `ping/get_requirement` 工具 + 一个手工启动的编排实例。
- 决策门：HTTP MCP 不可用则切 stdio MCP（其余设计不变）。

### Phase 1：需求域 + API + 列表/详情骨架（2-3 天）

- 数据模型、迁移、Store、Instance 新字段。
- RequirementService 的 CRUD/create_child/aggregate。
- `/api/requirements` 路由与 schema。
- 前端菜单、需求列表、创建需求、详情只读骨架。
- 测试：迁移、模型、Store、API、路径冲突。

**退出标准**：能创建需求、创建子实例、看到归属和聚合状态；现有实例功能测试全绿。

### Phase 2：编排实例 + MCP 控制面 + 唤醒（4-5 天）

- `build_claude_command` 扩展、MCP config/token、系统提示词/brief。
- MessagingService 抽取，conversation API 回切。
- FastMCP 8 个工具 + 鉴权 + 归属校验。
- Coordinator：result/exit 监听、watch、唤醒、需求事件。
- 前端：编排对话、子实例创建、聚合审批、活动时间线。
- 测试：工具鉴权/归属、watch 一次性、唤醒消息、start/resume 幂等。

**退出标准**（第一个可用版本）：用户创建需求 → 创建前后端子实例 → 编排实例派活 →
子实例完成唤醒编排实例 → 用户审批 → 验收；重启后端可恢复编排实例。

### Phase 3：工作区隔离与韧性（2-3 天）

- v1 同仓库冲突拦截 + 清晰提示。
- v2 git worktree（建议尽早做）：创建/清理、`--add-dir`、分支命名、集成说明。
- 编排实例/子实例崩溃处理、resume brief、取消级联、删除清理。
- 需求级操作审计与错误提示。

**退出标准**：同一 monorepo 的前端/后端子实例可以并行工作且不互相覆盖（worktree 模式）。

### Phase 4：打磨与文档（1-2 天）

- 前端视觉统一（对齐设置页/实例列表的紧凑头部、surface、弹窗）。
- 列表筛选、进度、空态、加载态、移动端滚动。
- README/docs 更新、API 示例、运维说明。
- 完整回归。

> 粗估：不含真实 CLI 联调，约 10-14 个工作日；Phase 2 结束即可内部试用。

---

## 10. 测试与验收

### 10.1 测试约束

- 所有自动化测试使用**临时 SQLite + 临时目录 + 临时端口**，不读写真实的 `data/`、`config/`、
  用户的服务配置或正在运行的实例。
- 需要真实 Claude CLI 的用例标记 `@pytest.mark.integration`，默认不跑，且使用临时 workspace 和低成本模型。
- 前端验证启动独立后端实例（临时 `CAM_DATA_DIR`）和 Vite dev server，不碰生产数据。

### 10.2 后端单元/接口

- `Requirement` 模型序列化/默认值/旧记录兼容。
- 迁移 v5 → v6：旧实例字段不变，新字段默认值正确。
- SQLite/PG Store：需求 CRUD、事件 seq、实例新列 upsert。
- RequirementService：
  - start 幂等；resume 轮换 token；
  - child 默认继承/覆盖、max_children、路径冲突；
  - cancel 级联 terminate；complete/reopen 状态约束；
  - aggregate 成本/进度/审批。
- Coordinator：
  - 子实例 result → 只唤醒一次；
  - 无 watch 不唤醒；
  - 已结束子实例在 watch 返回值中立即返回；
  - 父实例停止时通知失败写事件；
  - 崩溃走退出监听。
- MCP 工具：
  - 无 token/坏 token/非 orchestrator → 拒绝；
  - 跨需求 child_id → 拒绝；
  - send_task 更新 task_status/task_brief；
  - get_child_output 截断与 stopped 回退；
  - finish_requirement 状态约束。
- 现有测试回归：`MessageDispatcher`、communicator、instances API、settings 全绿。

### 10.3 集成

- 启动临时 uvicorn（临时 DB/端口），用 MCP 客户端连接 `/mcp/orchestrator`，调用 8 个工具。
- 用现有 `MockCliPopen` 模拟编排实例/子实例的 NDJSON 流：
  - 编排实例发送任务 → 子实例 result → 断言父实例收到 `[CAM_CHILD_EVENT]`；
  - 审批挂起/解决；
  - 服务重启后 resume。
- 可选真实 CLI 用例：临时 workspace 中启动真实编排实例，调用 `get_requirement`，确认无审批弹窗。

### 10.4 前端验收清单

- [ ] 菜单出现「需求列表」，刷新/深链 `/requirements`、`/requirements/<id>` 正常。
- [ ] 创建需求后自动打开详情；启动失败可重试，不产生半实例。
- [ ] 需求卡片进度/成本/待审批/需恢复状态正确。
- [ ] 创建前端/后端子实例，归属正确；同仓库冲突被拦截并给出可操作提示。
- [ ] 编排对话可查看历史、发送消息（空闲/运行中）、显示排队。
- [ ] 子实例完成后编排实例被唤醒并继续处理（可在编排对话看到事件）。
- [ ] 需求页聚合审批可直接允许/拒绝，实例详情状态同步。
- [ ] 验收完成/打回继续/取消/删除流程和确认文案正确。
- [ ] 后端重启后详情提示恢复，恢复后编排实例收到恢复 brief。
- [ ] 现有实例列表/详情/技能库/设置页无回归。

---

## 11. 风险与取舍

| 风险 | 影响 | 应对 |
|---|---|---|
| HTTP MCP 与当前 CLI 版本兼容性 | 控制面不可用 | Phase 0 先验证；失败切 stdio MCP，工具/服务不变 |
| 编排模型乱派活/空转/循环唤醒 | 成本失控 | 窄工具 + watch 一次性 + 系统提示词禁止轮询 + 用户可取消 |
| 同一仓库并行编辑冲突 | 代码互相覆盖 | v1 冲突拦截；v2 worktree |
| 审批风暴 | 用户疲劳、流程停滞 | 需求页聚合；子实例可选 auto/acceptEdits；后续批量审批 |
| 编排实例重启丢上下文 | 无法继续 | 恢复 brief + plan + 子实例状态；v1 不自动重启子实例 |
| 子实例输出过大 | 编排实例上下文膨胀 | 工具返回截断；只返回最近 assistant 文本/result/diff stat |
| 后端重启后实例全停 | 需求中断 | 明确 needs_resume + 一键恢复；v2 自动恢复策略 |
| 迁移影响现有数据 | 启动失败/数据丢失 | 只加列/加表、默认值兼容；旧库升级测试；部署前备份 |
| 安全面扩大 | 编排实例越权 | capability token、归属校验、strict MCP、无实例增删权 |

---

## 12. 默认决策与待确认

默认按以下决策实施，如有不同意见可在开工前调整：

1. **v1 子实例由用户创建**，编排实例只管理已有子实例；自动创建放 v2。
2. **v1 编排实例默认权限模式沿用需求设置（默认 default）**；MCP 工具自动放行，代码编辑仍按权限模式审批。
3. **v1 同仓库并行编辑硬拦截**；worktree 放到 Phase 3，作为 monorepo 场景的正式解法。
4. **需求验收必须用户点击**；编排实例只能提交 review/failed。
5. **需求删除是 cascade purge**，UI 二次确认；取消只停止，不删历史。

待确认：
- 你实际的前端/后端是同一仓库还是两个目录/仓库？这决定 Phase 3 worktree 的优先级。
- 编排实例是否需要直接改代码（集成/联调），还是只做拆解、派活、验收？前者需要给它工作区写权限；后者可以更收敛。
- 子实例的默认权限模式是否希望默认 `auto`（少审批、但风险高）？建议保持 `default`，按需切换。
