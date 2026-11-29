# 实施路径

## 总览

项目分 6 个阶段，按依赖顺序推进。每个阶段产出可独立验证的成果。

```
阶段1: 钉钉 Gateway 接入
  └→ 阶段2: Claude CLI 进程管理核心
       └→ 阶段3: NDJSON 通信层
            └→ 阶段4: 钉钉消息路由 + 审批推送
                 └→ 阶段5: 状态看板 (前端)
                      └→ 阶段6: 稳定性 + 部署
```

---

## 阶段 1: 钉钉 Gateway 接入

**目标**: Hermes Agent 通过钉钉 Stream Mode 收发消息，验证双向通信。

**前置条件**:
- Hermes Agent 已安装
- 钉钉开发者后台已创建企业内部应用
- 已获取 AppKey 和 AppSecret

**步骤**:

1. 安装钉钉依赖:
   ```bash
   pip install "hermes-agent[dingtalk]"
   ```

2. 在 Hermes `.env` 中配置钉钉凭证:
   ```env
   DINGTALK_CLIENT_ID=<AppKey>
   DINGTALK_CLIENT_SECRET=<AppSecret>
   DINGTALK_ALLOWED_USERS=<你的钉钉UserID>
   ```

3. 启动 gateway 并验证:
   ```bash
   hermes gateway
   ```
   在钉钉中向 bot 发送消息，确认能收到回复。

4. 在 Hermes `config.yaml` 中配置钉钉为 home channel（可选）。

**验证标准**:
- [x] 钉钉 DM 消息能到达 Hermes
- [x] Hermes 回复能推送到钉钉
- [x] 消息延迟 < 3 秒

**产出文件**:
- `docs/dingtalk-setup.md` — 钉钉配置详细步骤
- `backend/app/config/dingtalk_config.py` — 钉钉配置读取

---

## 阶段 2: Claude CLI 进程管理核心

**目标**: 后端能启动、停止、查询 Claude CLI 子进程，维护实例注册表。

**前置条件**:
- Claude Code CLI 已安装 (`claude.cmd`)
- Python 3.11+ 可用

**步骤**:

1. 定义数据模型:
   - `Instance` — Claude CLI 实例 (id, name, project_path, status, pid, created_at)
   - `InstanceStatus` — 枚举 (idle, running, waiting_approval, crashed, stopped)
   - 实例状态存储: SQLite

2. 实现进程管理器 `ClaudeProcessManager`:
   - `create_instance(name, project_path, permission_mode)` — 启动子进程
   - `terminate_instance(instance_id)` — 终止子进程
   - `get_instance_status(instance_id)` — 查询状态
   - `list_instances()` — 列出所有实例
   - 进程启动参数:
     ```
     claude -p
       --output-format stream-json
       --input-format stream-json
       --verbose
       --permission-prompt-tool stdio
       --permission-mode <mode>
     ```
   - Windows 路径: `C:\Users\<user>\AppData\Roaming\npm\claude.cmd`

3. 实现进程健康检查:
   - 定期 poll 子进程 stdout/stderr
   - 检测进程退出 (exit code)
   - 崩溃时标记 status=crashed 并记录原因

4. 提供基础 REST API:
   - `POST /api/instances` — 创建实例
   - `GET /api/instances` — 列出实例
   - `GET /api/instances/{id}` — 查询实例详情
   - `DELETE /api/instances/{id}` — 终止实例

**验证标准**:
- [x] 能创建 Claude CLI 子进程并获取 session_id
- [x] 能读取子进程 stdout 的 NDJSON 流
- [x] 能终止子进程
- [x] 进程崩溃能被检测到

**产出文件**:
- `backend/app/models/instance.py` — 实例数据模型
- `backend/app/models/instance_status.py` — 状态枚举
- `backend/app/core/process_manager.py` — 进程管理器
- `backend/app/core/instance_registry.py` — 实例注册表
- `backend/app/core/health_checker.py` — 健康检查
- `backend/app/api/instances.py` — 实例 API 路由
- `backend/app/config/claude_config.py` — Claude CLI 配置
- `backend/app/utils/subprocess_utils.py` — 子进程工具方法
- `backend/app/utils/path_utils.py` — 路径工具方法
- `backend/tests/test_process_manager.py` — 进程管理测试
- `backend/tests/test_instances_api.py` — API 测试

---

## 阶段 3: NDJSON 通信层

**目标**: 实现与 Claude CLI 子进程的完整 NDJSON 双向通信，能收发消息、处理 control_request。

**前置条件**:
- 阶段 2 完成，子进程可管理

**步骤**:

1. 实现 NDJSON 消息解析器 `NdjsonReader`:
   - 从子进程 stdout 逐行读取
   - 每行解析为 JSON 消息
   - 按消息类型分发: system, assistant, user, control_request, result
   - 异步消息队列 (asyncio.Queue)

2. 实现 NDJSON 消息写入器 `NdjsonWriter`:
   - 向子进程 stdin 写入 NDJSON 消息
   - 支持发送: user 消息, control_response
   - 线程安全写入

3. 实现消息处理器 `MessageDispatcher`:
   - `handle_system_init(msg)` — 记录 session_id, model, tools
   - `handle_assistant(msg)` — 提取文本和 tool_use 块
   - `handle_user(msg)` — 提取 tool_result
   - `handle_control_request(msg)` — 转入审批队列
   - `handle_result(msg)` — 记录 cost, turns, 完成状态

4. 实现审批队列 `ApprovalQueue`:
   - 缓存 pending control_request (按 instance_id + request_id 索引)
   - 60 秒超时自动 deny
   - 超时后通知 (写入事件队列，供阶段4推送钉钉)
   - 提供 `approve(request_id)` / `deny(request_id, reason)` 方法

5. 实现消息类型定义:
   - 所有 NDJSON 消息的 Python dataclass / pydantic model
   - 消息序列化/反序列化

6. 提供通信 API:
   - `POST /api/instances/{id}/messages` — 向实例发送用户消息
   - `GET /api/instances/{id}/messages` — 获取实例消息历史
   - `GET /api/instances/{id}/approvals` — 获取待审批列表
   - `POST /api/instances/{id}/approvals/{request_id}` — 提交审批结果

**验证标准**:
- [x] 能向 Claude CLI 发送 user 消息并收到 assistant 回复
- [x] 能接收 control_request 并自动/手动回复 control_response
- [x] 审批超时自动 deny
- [x] 消息历史可查询

**产出文件**:
- `backend/app/models/ndjson_messages.py` — NDJSON 消息类型定义
- `backend/app/services/ndjson_reader.py` — stdout 读取器
- `backend/app/services/ndjson_writer.py` — stdin 写入器
- `backend/app/services/message_dispatcher.py` — 消息分发器
- `backend/app/services/approval_queue.py` — 审批队列
- `backend/app/services/instance_communicator.py` — 通信协调器
- `backend/app/api/messages.py` — 消息 API 路由
- `backend/app/api/approvals.py` — 审批 API 路由
- `backend/app/utils/json_utils.py` — JSON 工具方法
- `backend/app/utils/timeout_utils.py` — 超时工具方法
- `backend/tests/test_ndjson_reader.py` — 读取器测试
- `backend/tests/test_approval_queue.py` — 审批队列测试

---

## 阶段 4: 钉钉消息路由 + 审批推送

**目标**: 用户通过钉钉与系统交互：下发任务、接收审批通知、回复审批。

**前置条件**:
- 阶段 1 钉钉 gateway 已接入
- 阶段 3 NDJSON 通信层已完成

**步骤**:

1. 实现钉钉消息解析器 `DingTalkMessageParser`:
   - 解析用户消息，提取:
     - 目标实例 (如 "@instance-1" 或 "给实例1发送: xxx")
     - 任务内容
     - 审批回复 (如 "同意" / "拒绝" / "allow" / "deny")
     - 查询指令 (如 "状态" / "看板" / "列表")

2. 实现消息路由器 `MessageRouter`:
   - 任务下发: 解析目标实例 → 调用通信层发送 user 消息
   - 审批回复: 解析实例 + request_id → 调用审批队列 approve/deny
   - 状态查询: 调用实例管理器 → 格式化状态返回
   - 创建实例: 解析参数 → 调用进程管理器创建
   - 终止实例: 调用进程管理器终止

3. 实现钉钉推送器 `DingTalkPusher`:
   - 审批通知: control_request → 格式化为人类可读消息 → 推送钉钉
   - 格式: "📋 实例[xxx]请求执行 [Write] 工具\n文件: xxx\n\n回复 '同意 <request_id>' 或 '拒绝 <request_id>'"
   - 完成通知: result → 推送费用和完成状态
   - 崩溃通知: 进程崩溃 → 推送错误信息

4. 实现事件桥 `EventBridge`:
   - 连接 NDJSON 消息流 和 钉钉推送器
   - 监听 control_request 事件 → 触发钉钉推送
   - 监听 result 事件 → 触发完成通知
   - 监听 crash 事件 → 触发崩溃通知

5. 实现指令帮助:
   - 用户发送 "帮助" → 返回可用指令列表
   - 用户发送 "列表" → 返回所有实例状态

**验证标准**:
- [x] 钉钉发送任务 → 指定实例收到并执行
- [x] 实例 control_request → 钉钉收到审批通知
- [x] 钉钉回复审批 → 实例继续执行
- [x] 钉钉发送 "状态" → 返回看板信息
- [x] 审批超时 → 钉钉收到超时通知

**产出文件**:
- `backend/app/services/dingtalk_parser.py` — 钉钉消息解析
- `backend/app/services/message_router.py` — 消息路由
- `backend/app/services/dingtalk_pusher.py` — 钉钉推送
- `backend/app/services/event_bridge.py` — 事件桥
- `backend/app/services/command_handler.py` — 指令处理
- `backend/app/api/dingtalk_webhook.py` — 钉钉 webhook 路由 (备用)
- `backend/app/utils/message_formatter.py` — 消息格式化工具
- `backend/app/utils/text_parser.py` — 文本解析工具
- `backend/tests/test_message_router.py` — 路由测试
- `backend/tests/test_dingtalk_parser.py` — 解析测试

---

## 阶段 5: 状态看板 (前端)

**目标**: Web UI 看板，展示所有 Claude CLI 实例的实时状态。

**前置条件**:
- 阶段 2-4 后端 API 已完成

**步骤**:

1. 搭建 React 19 + Vite + TypeScript 项目:
   - Ant Design v6 组件库
   - React Router 路由
   - Zustand 状态管理
   - Axios HTTP 客户端

2. 实现实例列表页:
   - 展示所有实例: ID, 名称, 项目, 状态, 权限模式, 费用, 最后活动时间
   - 状态颜色标识: idle(灰), running(绿), waiting_approval(橙), crashed(红)
   - 操作按钮: 创建、终止、查看详情

3. 实现实例详情页:
   - 消息历史: 展示该实例的 NDJSON 消息流 (按时间排序)
   - 待审批列表: 当前 pending 的 control_request
   - 审批操作: 在线 approve/deny (同步到钉钉)
   - 实时日志: 滚动展示最新消息

4. 实现创建实例弹窗:
   - 填写实例名称、项目路径、权限模式
   - 提交后调用 POST /api/instances

5. 实现实时更新:
   - WebSocket 或 SSE 连接后端，推送实时状态变更
   - 或定时轮询 GET /api/instances (简单方案，5秒间隔)

**验证标准**:
- [x] 看板能展示所有实例状态
- [x] 能创建和终止实例
- [x] 能查看实例消息历史
- [x] 能在线审批 control_request
- [x] 状态变更能近实时更新 (延迟 < 5秒)

**产出文件**:
- `frontend/src/api/instances.ts` — 实例 API 调用
- `frontend/src/api/messages.ts` — 消息 API 调用
- `frontend/src/api/approvals.ts` — 审批 API 调用
- `frontend/src/types/index.ts` — TypeScript 类型定义
- `frontend/src/store/instanceStore.ts` — Zustand 实例状态管理
- `frontend/src/pages/InstanceList.tsx` — 实例列表页
- `frontend/src/pages/InstanceDetail.tsx` — 实例详情页
- `frontend/src/components/InstanceCard.tsx` — 实例卡片组件
- `frontend/src/components/MessageLog.tsx` — 消息日志组件
- `frontend/src/components/ApprovalCard.tsx` — 审批卡片组件
- `frontend/src/components/CreateInstanceModal.tsx` — 创建实例弹窗
- `frontend/src/components/StatusBadge.tsx` — 状态徽章组件
- `frontend/src/hooks/usePolling.ts` — 轮询 Hook
- `frontend/src/hooks/useInstances.ts` — 实例数据 Hook
- `frontend/src/hooks/useApprovals.ts` — 审批数据 Hook
- `frontend/src/utils/format.ts` — 格式化工具
- `frontend/src/utils/request.ts` — Axios 封装
- `frontend/src/api/types.ts` — TypeScript 类型定义

---

## 阶段 6: 稳定性 + 部署

**目标**: 生产级稳定性保障和部署配置。

**前置条件**:
- 阶段 1-5 功能完成

**步骤**:

1. 进程崩溃恢复:
   - 子进程崩溃时自动重启 (可配置重试次数)
   - 恢复后重放未完成的任务
   - 崩溃通知推送到钉钉

2. 审批超时完整处理:
   - 60 秒超时自动 deny
   - 超时后钉钉通知用户
   - 用户可重新触发任务
   - 超时审批记录持久化

3. 日志系统:
   - 结构化日志 (JSON 格式)
   - 按实例 ID 分割日志
   - 日志轮转 (按大小/时间)

4. 错误处理:
   - 子进程启动失败处理
   - stdin 写入失败处理 (管道断裂)
   - stdout 读取超时处理
   - 网络异常重试

5. 部署配置:
   - Dockerfile (后端 + 前端)
   - docker-compose.yml
   - 环境变量配置 (.env.example)
   - systemd service 文件 (Linux 部署)
   - Windows 服务或任务计划 (Windows 部署)

6. 监控:
   - 健康检查 endpoint (/health)
   - 实例状态指标 (Prometheus 格式)
   - 告警规则 (实例崩溃率、审批超时率)

**验证标准**:
- [x] 子进程崩溃能自动恢复
- [x] 日志按实例隔离可查
- [x] Docker 部署可一键启动
- [x] 健康检查 endpoint 正常响应

**产出文件**:
- `backend/app/core/crash_recovery.py` — 崩溃恢复
- `backend/app/services/approval_timeout_handler.py` — 审批超时处理
- `backend/app/utils/logger.py` — 日志工具
- `backend/app/utils/error_handler.py` — 错误处理
- `deployment/Dockerfile.backend` — 后端镜像
- `deployment/Dockerfile.frontend` — 前端镜像
- `deployment/docker-compose.yml` — 编排配置
- `deployment/.env.example` — 环境变量模板
- `deployment/systemd/hermes-claude-manager.service` — Linux 服务
- `backend/scripts/health_check.sh` — 健康检查脚本

---

## 阶段依赖关系图

```
阶段1 (钉钉接入) ─────────────────────────────┐
                                                │
阶段2 (进程管理) ──→ 阶段3 (NDJSON通信) ──→ 阶段4 (钉钉路由) ──→ 阶段6 (稳定性+部署)
                                                │
                                                └──→ 阶段5 (前端看板) ──┘
```

- 阶段 1 和 阶段 2 可以并行
- 阶段 3 依赖阶段 2
- 阶段 4 依赖阶段 1 + 阶段 3
- 阶段 5 依赖阶段 2-4 的 API
- 阶段 6 依赖阶段 1-5

## 预估工作量

| 阶段 | 预估文件数 | 预估工时 | 优先级 |
|------|-----------|---------|--------|
| 阶段 1 | 2 | 0.5 天 | P0 |
| 阶段 2 | 10 | 2 天 | P0 |
| 阶段 3 | 10 | 2 天 | P0 |
| 阶段 4 | 9 | 2 天 | P0 |
| 阶段 5 | 13 | 2 天 | P1 |
| 阶段 6 | 10 | 1.5 天 | P1 |
| **合计** | **54** | **10 天** | |
