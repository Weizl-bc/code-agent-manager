# 架构设计

## 系统全景

```
┌─────────────────────────────────────────────────────────────────────┐
│                         用户设备 (钉钉)                               │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐                          │
│  │ 发送任务  │  │ 回复审批  │  │ 查看状态  │                          │
│  └──────────┘  └──────────┘  └──────────┘                          │
└───────────────────┬──────────────────────────────────────────────────┘
                    │ 钉钉 Stream Mode (WebSocket)
                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                     Hermes Agent Gateway                            │
│  ┌─────────────┐  ┌─────────────┐  ┌──────────────┐                │
│  │ 钉钉 Adapter │  │ Agent 循环   │  │  Skill/工具   │                │
│  └─────────────┘  └─────────────┘  └──────────────┘                │
│                         │                                           │
│         调用 Code Agent Manager 后端 API                             │
└───────────────────┬──────────────────────────────────────────────────┘
                    │ HTTP / WebSocket
                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│                 Code Agent Manager 后端 (FastAPI)                     │
│                                                                     │
│  ┌──────────┐  ┌───────────────┐  ┌──────────────┐                │
│  │ API 层    │  │  服务层        │  │  核心层       │                │
│  │          │  │               │  │              │                │
│  │ instances│  │ NDJSON Reader  │  │ Process      │                │
│  │ messages │  │ NDJSON Writer  │  │ Manager      │                │
│  │ approvals│  │ Msg Dispatcher │  │ Registry     │                │
│  │ dingtalk │  │ Approval Queue │  │ Health Check │                │
│  │          │  │ Event Bridge   │  │ Crash Recovery│               │
│  │          │  │ Msg Router     │  │              │                │
│  │          │  │ DT Pusher      │  │              │                │
│  └──────────┘  └───────────────┘  └──────────────┘                │
│  ┌──────────┐  ┌───────────────┐  ┌──────────────┐                │
│  │ Models   │  │  Config       │  │  Utils       │                │
│  └──────────┘  └───────────────┘  └──────────────┘                │
└───────────────────┬──────────────────────────────────────────────────┘
                    │ subprocess stdin/stdout (NDJSON)
                    ▼
┌──────────────────┐  ┌──────────────────┐  ┌──────────────────┐
│  Claude CLI #1   │  │  Claude CLI #2   │  │  Claude CLI #N   │
│  (前端项目)       │  │  (后端项目)       │  │  (测试项目)       │
│  stdin ←→ stdout │  │  stdin ←→ stdout │  │  stdin ←→ stdout │
└──────────────────┘  └──────────────────┘  └──────────────────┘

                    ┌──────────────────┐
                    │  前端看板 (React 19)│
                    │  实例列表 / 详情    │
                    │  消息日志 / 审批    │
                    └──────────────────┘
                         ↕ HTTP/SSE
                    连接后端 API
```

## 分层职责

### API 层 (`backend/app/api/`)

HTTP 路由入口，只负责请求接收、参数校验、响应格式化。不含业务逻辑。

| 路由模块 | 路径前缀 | 职责 |
|---------|---------|------|
| instances.py | /api/instances | 实例 CRUD |
| messages.py | /api/instances/{id}/messages | 消息收发 |
| approvals.py | /api/instances/{id}/approvals | 审批操作 |
| dingtalk_webhook.py | /api/dingtalk | 钉钉 webhook (备用) |
| health.py | /health | 健康检查 |

### 服务层 (`backend/app/services/`)

核心业务逻辑。每个服务单一职责。

| 服务 | 职责 | 关键方法 |
|------|------|---------|
| NdjsonReader | 从子进程 stdout 逐行读取 NDJSON | read_loop(), on_message() |
| NdjsonWriter | 向子进程 stdin 写入 NDJSON | send_user_message(), send_control_response() |
| MessageDispatcher | 按消息类型分发到对应处理器 | dispatch(msg), handle_*() |
| ApprovalQueue | 缓存 pending 审批，超时自动 deny | add(), approve(), deny(), timeout_sweep() |
| InstanceCommunicator | 协调单个实例的读写和消息流 | start(), send_message(), get_status() |
| MessageRouter | 钉钉消息 → 实例操作的路由 | route(msg) |
| DingTalkPusher | 格式化并推送通知到钉钉 | push_approval(), push_result(), push_crash() |
| EventBridge | 连接 NDJSON 事件流和钉钉推送 | on_control_request(), on_result(), on_crash() |
| CommandHandler | 解析和执行用户指令 | handle_list(), handle_help(), handle_create() |

### 核心层 (`backend/app/core/`)

进程级管理逻辑，不依赖 HTTP。

| 模块 | 职责 |
|------|------|
| ProcessManager | 启动/终止 Claude CLI 子进程，管理 stdin/stdout 管道 |
| InstanceRegistry | 实例注册表，维护 instance_id → communicator 的映射 |
| HealthChecker | 定期检查子进程存活状态 |
| CrashRecovery | 崩溃自动重启，状态恢复 |

### 数据模型 (`backend/app/models/`)

| 模型 | 说明 |
|------|------|
| Instance | 实例信息: id, name, project_path, status, permission_mode, pid, session_id, created_at |
| InstanceStatus | 枚举: idle, running, waiting_approval, crashed, stopped |
| NdjsonMessage | NDJSON 消息基类，子类: SystemInit, Assistant, User, ControlRequest, Result |
| ApprovalRecord | 审批记录: instance_id, request_id, tool_name, input, status, created_at, resolved_at |
| MessageRecord | 消息历史: instance_id, direction(in/out), type, content, timestamp |

### 配置 (`backend/app/config/`)

| 模块 | 说明 |
|------|------|
| app_config.py | 全局配置 (端口、日志路径、超时参数) |
| claude_config.py | Claude CLI 路径、默认启动参数 |
| dingtalk_config.py | 钉钉凭证、推送目标 |

### 工具 (`backend/app/utils/`)

| 模块 | 说明 |
|------|------|
| subprocess_utils.py | 子进程创建、管道管理 |
| path_utils.py | 路径解析、跨平台兼容 |
| json_utils.py | JSON 序列化/反序列化 |
| timeout_utils.py | 超时计时器、自动过期 |
| logger.py | 结构化日志 |
| error_handler.py | 错误码定义、异常包装 |
| message_formatter.py | 消息格式化 (钉钉推送、日志) |
| text_parser.py | 文本指令解析 |

## 数据流

### 流程 1: 用户下发任务

```
钉钉消息: "给 instance-1 发送: 帮我修复登录bug"
    │
    ▼
Hermes Agent 收到消息
    │
    ▼ Hermes 调用后端 API
POST /api/instances/instance-1/messages
    body: {"content": "帮我修复登录bug"}
    │
    ▼
MessageRouter → InstanceCommunicator
    │
    ▼ NdjsonWriter 写入 stdin
{"type":"user","message":{"role":"user","content":[{"type":"text","text":"帮我修复登录bug"}]}}
    │
    ▼
Claude CLI #1 收到 → 思考 → 回复
    │
    ▼ NdjsonReader 从 stdout 读取
assistant 消息 + tool_use 块
    │
    ▼ MessageDispatcher 分发
    ├── assistant 文本 → 存储消息历史
    ├── tool_use → 存储消息历史
    └── result → 存储费用/turns
    │
    ▼ DingTalkPusher (可选)
推送完成通知到钉钉
```

### 流程 2: 审批推送

```
Claude CLI #1 需要写文件 → stdout 输出 control_request
    │
    ▼ NdjsonReader 读取
    │
    ▼ MessageDispatcher.handle_control_request()
    │
    ▼ ApprovalQueue.add(request_id, ...)
    │
    ▼ EventBridge.on_control_request()
    │
    ▼ DingTalkPusher.push_approval()
    │
    ▼ 钉钉收到:
"📋 实例[instance-1] 请求执行 [Write] 工具
 文件: /src/login.ts
 回复 '同意 <request_id>' 或 '拒绝 <request_id>'"
    │
    ▼ 用户回复: "同意 abc-123"
    │
    ▼ Hermes → MessageRouter
    │
    ▼ ApprovalQueue.approve("abc-123")
    │
    ▼ NdjsonWriter 写入 stdin
{"type":"control_response","response":{"subtype":"success","request_id":"abc-123","response":{"behavior":"allow","updatedInput":{...}}}}
    │
    ▼ Claude CLI #1 收到 allow → 执行工具
```

### 流程 3: 审批超时

```
control_request 发出 60 秒无人回复
    │
    ▼ ApprovalQueue.timeout_sweep() 检测到
    │
    ▼ 自动 deny: NdjsonWriter 写入
{"type":"control_response","response":{"subtype":"success","request_id":"...","response":{"behavior":"deny","message":"审批超时自动拒绝"}}}
    │
    ▼ DingTalkPusher.push_timeout_notice()
"⏰ 实例[instance-1] 的审批 [abc-123] 已超时自动拒绝
 工具: Write /src/login.ts
 如需继续，请重新发送任务"
```

### 流程 4: 状态看板

```
前端定时轮询 (5秒) 或 SSE 推送
    │
    ▼
GET /api/instances
    │
    ▼ 返回所有实例:
[
  {id:"inst-1", name:"前端", status:"running", cost:0.14, turns:8, ...},
  {id:"inst-2", name:"后端", status:"waiting_approval", pending_approvals:1, ...},
  {id:"inst-3", name:"测试", status:"crashed", error:"...", ...}
]
    │
    ▼ 前端渲染看板
```

## 关键设计决策

### 为什么用 stdin/stdout 而不是 WebSocket

1. 已有 4 个 PoC 验证通过，代码可直接复用
2. Hermes 的 `terminal(background=true)` + `process(poll/submit)` 天然管理 stdin/stdout
3. 不需要额外启动 WebSocket 服务器
4. 后期需要多会话解耦时，可平滑迁移到 `--sdk-url` WebSocket 方案

### 为什么后端独立于 Hermes

Hermes 作为钉钉 gateway + agent 循环，负责消息入口和智能路由。后端 (FastAPI) 作为独立服务，专门管理 Claude CLI 进程和 NDJSON 通信。好处:

1. 后端重启不影响钉钉 gateway
2. 后端可独立扩展（多机器部署）
3. Hermes 通过 HTTP API 调用后端，职责清晰
4. 前端看板直接连后端，不经过 Hermes

### 为什么审批超时自动 deny

Claude CLI 的 control_request 有 60 秒硬超时。如果不回复:
- CLI 进程会卡住或报错
- 后续消息无法处理

自动 deny 后:
- CLI 收到拒绝，继续后续逻辑或结束当前 turn
- 用户可在钉钉看到超时通知
- 用户可重新触发任务

### 为什么前端用轮询而不是 WebSocket

初版用 5 秒轮询 (GET /api/instances)，理由:
1. 实现简单，不引入 WebSocket 连接管理
2. 状态看板不需要毫秒级实时性
3. 后期可平滑升级为 SSE 或 WebSocket

## 技术选型对比

### 后端框架

| 框架 | 优势 | 选择 |
|------|------|------|
| FastAPI | 异步、自带 OpenAPI 文档、类型标注 | ✅ |
| Flask | 同步、简单 | ❌ 不支持异步 IO |
| aiohttp | 纯异步、轻量 | ❌ 生态不如 FastAPI |

FastAPI 的异步 IO 天然适合同时管理多个子进程的 stdin/stdout 读写流。

### 前端框架

| 框架 | 优势 | 选择 |
|------|------|------|
| React 19 + Vite (SPA) | 生态最大、TypeScript 原生支持、Hooks 模型清晰、构建快 | ✅ |
| Next.js | 全栈元框架、SSR/RSC 能力强 | ❌ 内部看板无需 SSR，复杂度高 |
| TanStack Start | Vite 底座、类型安全路由 | ❌ 仍处 RC，全栈能力冗余 |

React 19 + TypeScript + Zustand + Ant Design v6，配合 Vite 构建。Hooks 模型天然适合轮询和状态订阅。

### 数据存储

| 方案 | 优势 | 选择 |
|------|------|------|
| SQLite | 嵌入式、零配置、够用 | ✅ |
| PostgreSQL | 强大 | ❌ 过重 |
| JSON 文件 | 最简单 | ❌ 并发写不安全 |

SQLite 单文件、零运维，实例数量在百级以内完全够用。
