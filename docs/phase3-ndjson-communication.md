# 阶段3 — NDJSON 通信层

## 目标
实现与 Claude CLI 子进程的完整 NDJSON 双向通信，能收发消息、处理 control_request。

## 前置条件
- 阶段 2 完成，子进程可管理

## 任务清单 (10项)

| ID | 任务 | 状态 |
|----|------|------|
| p3-1 | 定义 NDJSON 消息类型 (ndjson_messages.py) | pending |
| p3-8 | 编写 utils/json_utils.py + timeout_utils.py | pending |
| p3-2 | 实现 NdjsonReader — stdout 逐行读取+异步队列 | pending |
| p3-3 | 实现 NdjsonWriter — stdin 线程安全写入 | pending |
| p3-4 | 实现 MessageDispatcher — 按类型分发消息 | pending |
| p3-5 | 实现 ApprovalQueue — 缓存pending审批+60秒超时自动deny | pending |
| p3-6 | 实现 InstanceCommunicator — 协调单实例读写和消息流 | pending |
| p3-7 | 实现 messages + approvals API 路由 | pending |
| p3-9 | 编写测试 test_ndjson_reader.py + test_approval_queue.py | pending |
| p3-10 | 验证 — 收发消息、control_request审批、超时deny、历史查询 | pending |

## 产出文件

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

## 验证标准
- [ ] 能向 Claude CLI 发送 user 消息并收到 assistant 回复
- [ ] 能接收 control_request 并自动/手动回复 control_response
- [ ] 审批超时自动 deny
- [ ] 消息历史可查询
