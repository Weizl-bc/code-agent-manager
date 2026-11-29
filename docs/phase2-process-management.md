# 阶段2 — Claude CLI 进程管理核心

## 目标
后端能启动、停止、查询 Claude CLI 子进程，维护实例注册表。

## 前置条件
- Claude Code CLI 已安装 (`claude.cmd`)
- Python 3.11+ 可用

## 任务清单 (9项)

| ID | 任务 | 状态 |
|----|------|------|
| p2-1 | 定义数据模型 (instance.py, instance_status.py) | pending |
| p2-6 | 编写 config/claude_config.py — CLI 路径和启动参数 | pending |
| p2-7 | 编写 utils/subprocess_utils.py + path_utils.py | pending |
| p2-2 | 实现 ClaudeProcessManager — 启动/终止/查询子进程 | pending |
| p2-3 | 实现 InstanceRegistry — 实例注册表 | pending |
| p2-4 | 实现 HealthChecker — 进程存活检测 | pending |
| p2-5 | 实现 instances API 路由 (POST/GET/DELETE) | pending |
| p2-8 | 编写测试 test_process_manager.py + test_instances_api.py | pending |
| p2-9 | 验证 — 创建CLI子进程、读取stdout、终止、崩溃检测 | pending |

## 产出文件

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

## 验证标准
- [ ] 能创建 Claude CLI 子进程并获取 session_id
- [ ] 能读取子进程 stdout 的 NDJSON 流
- [ ] 能终止子进程
- [ ] 进程崩溃能被检测到

---

# 阶段2补充 — 对话通信接口设计 (消息 / 对话状态 / plan 审批透传)

> 本补充针对"只管理进程、不管理对话"的缺口。目标: 管理的 CLI 不再只是"能启停的进程",
> 而是能发消息、能感知"是否正在对话 / 是否正在执行"、能把 plan 模式的审批问题透传给外部
> 决策并回传、能向存活实例发送消息。
>
> 前置事实 (来自 docs/ndjson-protocol.md 的 PoC 验证):
> `claude -p` 的 stream-json 协议下,**一轮对话 = 外部写一条 user 消息 → CLI 开始处理 →
> stdout 流式返回 assistant / user(tool_result) / control_request → 以 result 消息收尾**。
> 进程对 stdin 一直处于"等待接收 user 消息"的状态, 只有发了 user 才开始对话。

## 1. 核心概念: 对话轮次状态机 (Turn State Machine)

"是否正在对话 / 是否正在执行" 无法从 OS 进程层取得, 只能由 stdout NDJSON 流的
**消息状态机**推导。每收到一类消息做一次状态迁移:

```
                (发 user 消息, 写入 stdin)
  IDLE ────────────────────────────────────────────► RUNNING   ← "正在对话/执行中"
   ▲                                                    │
   │  (收到 result 消息)                                  │ (收到 control_request)
   │  subtype=success|error                              ▼
   └─────────────────────────────────────────────  WAITING_APPROVAL  ← "有 plan 问题待透传"
                                                        │
                                              (回复 control_response:
                                               allow 或 deny)
                                                        │
                                                        ▼
                                                    RUNNING    ← 继续本轮
```

| stdout 消息 | 状态迁移 | 对外语义 |
|-------------|---------|---------|
| `system/init` | → IDLE | 就绪, 记录 session_id/model (多条 init 只有第一条有效) |
| (写入 user 消息后, 未收到 result) | → RUNNING | **正在对话**: 一轮对话进行中 |
| `assistant` / `user`(tool_result) | RUNNING | **正在执行/回复**: 输出滚动追加 |
| `control_request` (can_use_tool / ExitPlanMode) | → WAITING_APPROVAL | **plan 透传点**: CLI 阻塞等待外部决策 |
| `result` | → IDLE | 本轮对话结束, 可发下一条 |
| 进程退出 (poll) | → CRASHED | 异常中断 |

设计要点:
- `RUNNING` 同时覆盖"思考中"和"执行工具中"。细粒度区分需 `--include-partial-messages`
  开启 `stream_event` (参考 ndjson-protocol.md 第6节), 阶段2 不做, 留作阶段6 增强。
- stream-json 是**严格串行**: 一轮 turn 未收 result 前, 再发 user 消息会乱序/丢失。
  因此发送接口在 busy 时必须拒绝 (409), 不允许并发入队。
- `WAITING_APPROVAL` 即是"plan 问题需要透传"的落点: 审批队列可见 + 决策可回传。

## 2. 缺口接口清单 (需新增)

| # | 接口 | 方法/路径 | 解决的目标 |
|---|------|----------|-----------|
| 1 | 发送对话消息 | `POST /api/instances/{id}/messages` | 给存活 CLI 发消息 |
| 2 | 查询消息历史 | `GET /api/instances/{id}/messages` | 对话内容可查 (透传数据的来源) |
| 3 | 待审批列表 | `GET /api/instances/{id}/approvals` | plan 问题透传 (暴露给外部) |
| 4 | 提交审批结果 | `POST /api/instances/{id}/approvals/{request_id}` | 外部决策回传 |
| 5 | 对话状态 | `GET /api/instances/{id}` 扩展字段 + `GET /api/instances` 列表 | 是否在对话/执行 |
| 6 | 增量事件流 | `GET /api/instances/{id}/events?after=<seq>` | 轮询驱动状态/日志 (为阶段4 推送、阶段5 前端打底) |
| 7 | 主动切模式 (可选) | `POST /api/instances/{id}/control` | 运行中把 default→plan 等 |

## 3. 接口明细

### 3.1 POST /api/instances/{id}/messages — 发送对话消息

请求:
```json
{ "content": "请读取 README.md 并总结" }
```
- 若实例处于 turn 中 (RUNNING/WAITING_APPROVAL) → **409 冲突**, detail="实例正在对话中, 请等待本轮结束"
- 若实例已终止/崩溃 → 404 / 409
- 成功后实例状态立即置 RUNNING

底层写入 stdin 的 NDJSON (协议见 ndjson-protocol.md「stdin消息」):
```json
{"type":"user","message":{"role":"user","content":[{"type":"text","text":"请读取 README.md"}]}}
```

### 3.2 GET /api/instances/{id}/messages — 查询消息历史

Query: `?limit=50&cursor=<seq>` (cursor 缺省从头开始)
```json
[{"seq":1,"type":"assistant","subtype":null,"blocks":[{"type":"text","text":"..."}],"created_at":"..."}]
```
- `blocks`: 归一化后的 content 数组 (text / tool_use / tool_result), 供前端/钉钉渲染
- `seq` 全局递增, 配合 `/events` 增量拉取

### 3.3 GET /api/instances/{id}/approvals — 待审批列表

```json
[{"request_id":"a925...","tool_name":"Write","description":"test_poc.txt",
  "input":{...},"permission_suggestions":[...],"status":"pending","received_at":"..."}]
```
**这就是 "plan 问题透传" 的出口**: can_use_tool(工具审批) 和 ExitPlanMode(计划确认)
统一入队展示。外部人/钉钉看到后调用 3.4 回传决策。

### 3.4 POST /api/instances/{id}/approvals/{request_id} — 提交审批结果

请求 (allow):
```json
{ "action": "allow", "updated_input": {"file_path":"C:/x.txt","content":"改后的内容"} }
```
请求 (deny):
```json
{ "action": "deny", "message": "用户拒绝了此操作" }
```
- allow 必须带 `updated_input` (回显或修改后的工具入参); deny 必须带 `message` (协议硬约束)
- request_id 与 CLI 下发的不一致 → 404
- 底层写入: `{"type":"control_response","response":{"subtype":"success","request_id":"...","response":{"behavior":"allow","updatedInput":{...}}}}`
- 回复成功 → 该审批出队, 状态回 RUNNING, CLI 继续执行

### 3.5 GET /api/instances/{id} + GET /api/instances — 对话状态 (扩展字段)

沿用现有 `status` 传输状态机值, **新增**以下字段:

```json
{
  "id": "...", "status": "waiting_approval", "...": "...",
  "conversation_active": true,          // 是否有进行中的 turn
  "pending_approvals": 1,               // 待审批数量
  "current_request_ids": ["a925..."],   // 待审批 request_id (透传锚点)
  "last_event_seq": 42,                 // 事件游标, 配合 /events 增量
  "last_result": {"subtype":"success","total_cost_usd":0.04,"num_turns":2}
}
```

状态速查 (供看板/路由用):
| status | 含义 | 可否发消息 |
|--------|------|-----------|
| idle | 空闲, 可发消息 | ✅ |
| running | 正在对话/执行 | ❌ (409) |
| waiting_approval | 有待审批项, 需外部决策 | ❌ (可回审批) |
| stopped / crashed | 不可通信 | ❌ |

### 3.6 GET /api/instances/{id}/events — 增量事件流 (轮询)

Query: `?after=<seq>` → 返回 seq 大于 after 的事件
```json
{"events":[{"seq":40,"type":"assistant","...":{}},{"seq":41,"type":"control_request","request_id":"...","..."}],
 "latest_seq":41,"busy":true}
```
面向: 阶段4 钉钉推送 (收到 control_request 推审批卡片)、阶段5 前端轮询。轮询周期建议 1–2s。

### 3.7 POST /api/instances/{id}/control — 主动切换权限模式 (可选)

```json
{ "action": "set_permission_mode", "mode": "plan" }
```
底层写 `{"type":"control_request","request_id":"<uuid>","request":{"subtype":"set_permission_mode","mode":"plan"}}`
用于运行中调整策略 (如 auto→plan), 阶段4 钉钉指令可选接入。

## 4. 底层服务模块 (需新增, 即实施路径中的阶段3 通信层)

| 文件 | 职责 |
|------|------|
| `backend/app/services/ndjson_reader.py` | 每实例一个 daemon 线程, 逐行读 stdout, 解析 NDJSON, 按 seq 追加到消息缓冲 |
| `backend/app/services/ndjson_writer.py` | 向 stdin 写消息, Lock 保证线程安全, 写前确认进程存活 |
| `backend/app/services/message_dispatcher.py` | 按 type/subtype 分发到状态机: init→记录, assistant/user→追加, control_request→入审批队列, result→结算cost并回IDLE |
| `backend/app/services/approval_queue.py` | 待审批缓存 (instance_id+request_id 索引), **60s 未回复自动 deny**, 并产生超时事件 (供阶段4 推送) |
| `backend/app/services/instance_communicator.py` | 把 reader/writer/dispatcher/审批队列组装, 对上层暴露 send_message / list_messages / list_approvals / resolve_approval / poll_events |
| `backend/app/models/ndjson_messages.py` | NDJSON 消息 dataclass (SystemInit, AssistantMessage, ToolResultMessage, ControlRequest, ControlResponse, ResultMessage) + 序列化/反序列化 |

并发模型: FastAPI 是 async, 子进程管道是同步流 → reader 用 **daemon 线程 + queue.Queue**;
writer 用 **threading.Lock** 保护 stdin; 状态机字段更新统一走 `InstanceRegistry.update()`
(已有 RLock) 保证线程安全。

## 5. 需改动的已有文件

- `backend/app/models/instance.py` — 新增 `conversation_active` / `pending_approvals` /
  `current_request_ids` / `last_event_seq` / `last_result` 字段及 to_dict/from_dict
- `backend/app/api/instances.py` — 扩展 response 字段 (3.5)
- `backend/app/main.py` — 注册新增 router (messages / approvals), 把 communicator 注入到 api 层
- `backend/app/core/process_manager.py` — terminate 前通知 communicator 停止 reader 线程

## 6. 补充验证标准

- [ ] 可向存活实例发送消息并收到 assistant 回复 (一轮 = 发送 → result 回调 IDLE)
- [ ] 对话期间 `status=running`、`conversation_active=true`, 收到 `result` 后自动回 `idle`
- [ ] 出现 control_request 时 `status=waiting_approval`, `/approvals` 可见 ("plan 问题透传")
- [ ] allow(带 updated_input)/deny(带 message) 后 CLI 继续执行, 审批出队
- [ ] 发送消息时若 busy 返回 409
- [ ] 审批 60s 未回复自动 deny 并产生超时事件
- [ ] `GET /messages`、`GET /events?after=` 可增量拉取完整对话

## 7. 建议实现顺序

1. `models/ndjson_messages.py` + `utils/json_utils.py` (消息模型) → reader/writer 单测
2. `approval_queue.py` (审批缓存+超时) → 单测
3. `message_dispatcher.py` + 状态机接入 `InstanceRegistry` → 单测
4. `instance_communicator.py` 组装 → 集成测试 (真实 CLI 双向收发 + plan 模式审批)
5. messages / approvals API + instances 扩展字段 → API 测试

> 依赖关系: 本补充的 3.x 接口和底层服务与实施路径「阶段3」重合度极高,
> 建议完成后把阶段3 迭代标记为已覆盖, 阶段4 (钉钉路由/审批推送) 只需接 `/events` + `/approvals`。

---

# 阶段2补充 — Claude CLI 完整状态模型 (状态总表)

> 一个 Claude CLI 实例的"状态"不是单一值, 而是 **4 个正交维度** 的复合:
> 生命周期 × 对话轮次 × 权限模式 × 轮次结果 (外加管道健康维度)。
> 对外路由/看板只综合为单一 `consumable` 值, 其余作为属性暴露。

## 1. 维度总览

| 维度 | 枚举/取值 | 存储位置 | 示例 |
|------|----------|---------|------|
| ① 生命周期 | `InstanceStatus` | 实例模型 `instance.status` + 运行时 `runtime.lifecycle` | `running` |
| ② 对话轮次 | `TurnActivity` | 运行时 `runtime.turn_activity` | `executing` |
| ③ 权限模式 | `PermissionMode` | `instance.permission_mode` + 运行时 | `plan` |
| ④ 轮次结果 | `ResultSubtype` | 运行时 `runtime.last_result.subtype` | `error_max_turns` |
| ⑤ 管道健康 | 派生 (poll + EOF) | 健康检查器 | stdin EOF |

## 2. ① 生命周期状态 (InstanceStatus)

| 值 | 含义 | 触发 |
|----|------|------|
| `starting` | 进程已拉起, 尚未收到 `system/init` (过渡态) | `Popen` 创建后 |
| `idle` | 空闲: 会话就绪、无进行中的对话 | 收到 init / 一轮 `result` 收尾 |
| `running` | 进程存活 + 对话/执行进行中 | 写入 user 后未收 `result` |
| `waiting_approval` | 进程存活 + 卡在审批点 (`control_request`) | 需要外部决策 |
| `stopped` | 已被主动终止 | `terminate()` |
| `crashed` | 进程异常退出 | `poll()` 退出码非空 / kill |

> 多条 `system/init` (模型 fallback) 时只有第一条有效, 用于 `starting → idle`。

## 3. ② 对话轮次状态 (TurnActivity, turn 级)

| 值 | 含义 | 判定 | 可透传 |
|----|------|------|--------|
| `idle` | 等待用户输入 | 无进行中的 user 消息 | ✅ 可发消息 |
| `thinking` | 思考中 | 需 `--include-partial-messages` 才可观测 | ❌ |
| `executing` | 执行工具中 | assistant 含 `tool_use` → 收到 `tool_result` 之间 | ❌ |
| `waiting_approval` | 等待外部审批 | stdout 出现 `control_request` | ✅ **plan 透传点** |

`thinking` / `executing` 在 stream-json 默认批量输出下无法精确区分, 统一记
`TurnActivity.EXECUTING`; 细分开启 partial 消息后增强 (阶段6)。

## 4. ③ 权限模式 (PermissionMode)

| 值 | 行为 |
|----|------|
| `plan` | 读类工具自动, 写/执行类走审批 |
| `default` | 受控工具走审批 |
| `auto` | 与 default 兼容别名 (启动参数层面保留) |
| `acceptEdits` | 文件编辑自动接受 (来自 `permission_suggestions`) |
| `bypass` | 全部跳过审批 (`--dangerously-skip-permissions`) |

启动固定其一切换用 `set_permission_mode` 动态变更, 运行时以 `runtime.permission_mode` 为准。

## 5. ④ 轮次结果 (ResultSubtype)

| 值 | 含义 |
|----|------|
| `success` | 本轮正常完成 |
| `error` | 本轮出错 (通用) |
| `error_max_turns` | 达到最大轮数 |
| `error_during_execution` | 执行中途失败 |

> `success/error` 为协议文档已确认; 两类 error 细分为新版版本字段, 待实测。Result 还常带
> `permission_denials` (本轮被拒审批计数)。

## 6. ⑤ 连接/管道健康 (派生)

| 状态 | 判定 |
|------|------|
| stdin 可写 | 进程存活且管道未关闭 |
| stdin/stdout EOF | 进程已退出 → stopped/crashed |
| 审批 60s 超时 | 审批队列自动 deny 兜底 (CLI 端可能同样报错) |
| stderr 输出 | 过滤 `thinking_tokens`, 其余记日志 |

## 7. 运维速查 (对外只认这一列)

| `status` (复合) | 是否在对话 | 有 plan 问题 | 可否发消息 | 可否回审批 |
|-----------------|-----------|-------------|-----------|-----------|
| `starting` | 否 | 否 | ❌ | ❌ |
| `idle` | 否 | 否 | ✅ | ❌ |
| `running` | **是** | 否 | ❌ (409) | ❌ |
| `waiting_approval` | 是(挂起) | **是** | ❌ | ✅ |
| `stopped` / `crashed` | 否 | 否 | ❌ | ❌ |

## 8. 全局状态存储 (代码实现)

新增两个模块, 构成"全局状态"的唯一入口:

| 文件 | 职责 |
|------|------|
| `backend/app/models/states.py` | **状态词汇表单一事实来源** — InstanceStatus / TurnActivity / PermissionMode / ResultSubtype / MessageType / ControlRequestSubtype |
| `backend/app/core/global_state.py` | **运行态全局存储** — 进程内线程安全单例, 存每个实例的 RuntimeState (对话轮次/待审批/事件游标/末次结果), 供通信层写入、API 读取 |

接线: `main.py` 创建 `GlobalInstanceState` 注入 `ProcessManager`; 实例创建/终止时自动注册/注销;
`InstanceResponse` 扩展运行时字段。**未来 message_dispatcher 的唯一写入口即 global_state**,
API 的 `/messages` `/approvals` `/events` 全是它的读视图。
