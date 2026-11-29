# 阶段4 — 钉钉消息路由 + 审批推送

## 目标
用户通过钉钉与系统交互：下发任务、接收审批通知、回复审批。

## 前置条件
- 阶段 1 钉钉 gateway 已接入
- 阶段 3 NDJSON 通信层已完成

## 任务清单 (8项)

| ID | 任务 | 状态 |
|----|------|------|
| p4-1 | 实现 DingTalkMessageParser — 解析目标实例+任务+审批回复+查询指令 | pending |
| p4-2 | 实现 MessageRouter — 钉钉消息→实例操作路由 | pending |
| p4-3 | 实现 DingTalkPusher — 格式化审批/完成/崩溃通知推送钉钉 | pending |
| p4-4 | 实现 EventBridge — 连接NDJSON事件流和钉钉推送 | pending |
| p4-5 | 实现 CommandHandler — 列表/帮助/创建/终止指令 | pending |
| p4-6 | 编写 utils/message_formatter.py + text_parser.py | pending |
| p4-7 | 编写测试 test_message_router.py + test_dingtalk_parser.py | pending |
| p4-8 | 验证 — 钉钉下发任务、审批推送、审批回复、状态查询、超时通知 | pending |

## 产出文件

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

## 验证标准
- [ ] 钉钉发送任务 → 指定实例收到并执行
- [ ] 实例 control_request → 钉钉收到审批通知
- [ ] 钉钉回复审批 → 实例继续执行
- [ ] 钉钉发送 "状态" → 返回看板信息
- [ ] 审批超时 → 钉钉收到超时通知
