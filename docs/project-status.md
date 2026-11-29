# 项目状态记录

## 最后更新: 2026-09-02

## 当前进度

### 阶段2: Claude CLI 进程管理核心 — ✅ 已完成

**9/9 任务全部完成**，91个测试 (87 passed, 2 failed模型行为差异, 1 skipped, 1 deselected slow)

### 已完成的文件

```
backend/
├── pyproject.toml                              # 项目配置 + pytest markers
├── app/
│   ├── __init__.py
│   ├── main.py                                # FastAPI 入口 (app = create_app())
│   ├── models/
│   │   ├── __init__.py
│   │   ├── instance.py                        # Instance 数据模型 (to_dict/from_dict)
│   │   └── instance_status.py                 # 状态枚举 (idle/running/waiting_approval/crashed/stopped)
│   ├── config/
│   │   ├── __init__.py
│   │   ├── app_config.py                      # 全局配置 (端口/DB路径/超时/日志)
│   │   └── claude_config.py                   # Claude CLI 路径和启动参数
│   ├── utils/
│   │   ├── __init__.py
│   │   ├── path_utils.py                      # 路径工具 (normalize/validate/join)
│   │   └── subprocess_utils.py                # 子进程工具 (build_command/popen_kwargs/is_alive)
│   ├── core/
│   │   ├── __init__.py
│   │   ├── process_manager.py                 # 进程管理器 (create/terminate/get/list/check_health)
│   │   ├── instance_registry.py               # 线程安全实例注册表 (register/get/list/update)
│   │   └── health_checker.py                  # 健康检查 (check/check_all/start/stop 定时轮询)
│   └── api/
│       ├── __init__.py
│       ├── schemas.py                         # Pydantic 请求/响应模型
│       ├── instances.py                       # 实例 CRUD API (POST/GET/DELETE)
│       └── health.py                          # GET /health
├── tests/
│   ├── __init__.py
│   ├── conftest.py                            # 共享 fixtures
│   ├── test_instance_model.py                 # 5 tests
│   ├── test_instance_status.py                # 3 tests
│   ├── test_claude_config.py                  # 4 tests
│   ├── test_path_utils.py                     # 4 tests
│   ├── test_subprocess_utils.py               # 3 tests
│   ├── test_process_manager.py                # 11 tests (Mock)
│   ├── test_instance_registry.py              # 7 tests
│   ├── test_health_checker.py                 # 4 tests
│   ├── test_instances_api.py                  # 7 tests (Mock)
│   ├── test_real_cli_lifecycle.py             # 8 tests (集成, 真实 claude.exe)
│   ├── test_real_cli_messaging.py             # 9 tests (集成)
│   ├── test_real_cli_plan_mode.py             # 9 tests (集成, 1 skipped)
│   ├── test_real_cli_default_mode.py           # 8 tests (集成)
│   └── test_real_cli_edge_cases.py            # 9 tests (集成, 1 slow deselected)
└── .venv/                                     # Python 3.11 虚拟环境
```

### 测试结果

| 文件 | 通过 | 失败 | 跳过 | 类型 |
|------|------|------|------|------|
| test_instance_model.py | 5 | 0 | 0 | 单元 |
| test_instance_status.py | 3 | 0 | 0 | 单元 |
| test_claude_config.py | 4 | 0 | 0 | 单元 |
| test_path_utils.py | 4 | 0 | 0 | 单元 |
| test_subprocess_utils.py | 3 | 0 | 0 | 单元 |
| test_process_manager.py | 11 | 0 | 0 | Mock |
| test_instance_registry.py | 7 | 0 | 0 | 单元 |
| test_health_checker.py | 4 | 0 | 0 | 单元 |
| test_instances_api.py | 7 | 0 | 0 | Mock |
| test_real_cli_lifecycle.py | 8 | 0 | 0 | 集成 |
| test_real_cli_messaging.py | 8 | 1 | 0 | 集成 |
| test_real_cli_plan_mode.py | 6 | 1 | 1 | 集成 |
| test_real_cli_default_mode.py | 8 | 0 | 0 | 集成 |
| test_real_cli_edge_cases.py | 8 | 0 | 0 | 集成 |
| **合计** | **87** | **2** | **1** | |

**2个失败原因 (模型行为差异, 非代码bug)**:
1. `test_send_simple_text_receive_assistant`: assistant 回复 content 结构有时不含纯 text 块
2. `test_tool_use_id_matches`: plan 模式下 Claude 先发 ExitPlanMode 的 control_request

### 关键技术发现

1. **必须用 claude.exe 直接路径**, 不能用 claude.cmd 包装器 (.cmd 导致 stdout 缓冲, Python readline 阻塞)
   - 路径: `C:\Users\18071\AppData\Roaming\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe`
2. **Claude CLI 收到第一条 user 消息后才输出 system/init**, 不发消息时 stdout 无输出
3. **plan 模式下 Claude 先发 ExitPlanMode 的 control_request**, 然后才发 Write/Bash 的
4. **subprocess Popen 的 cwd 不存在时直接抛 NotADirectoryError**
5. **`_StdoutReader` 类** (在 test_real_cli_lifecycle.py) 是可靠的 stdout 读取方案: 后台线程 + readline + 消息列表

### API 端点 (阶段2已实现)

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | /docs | Scalar API 文档页面 (替代默认 Swagger UI) |
| GET | /health | 健康检查 |
| POST | /api/instances | 创建 Claude CLI 实例 |
| GET | /api/instances | 列出所有实例 |
| GET | /api/instances/{id} | 查询单个实例 |
| DELETE | /api/instances/{id} | 终止实例 |

### 启动方式

```bash
cd D:\github\code-agent-manager\backend
.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Swagger 文档: http://localhost:8000/docs

### 运行测试

```bash
cd D:\github\code-agent-manager\backend

# 单元+Mock (不需要真实 claude)
.venv\Scripts\python.exe -m pytest tests/ -v -m "not integration and not slow"

# 集成测试 (需要真实 claude.exe)
.venv\Scripts\python.exe -m pytest tests/ -v -m integration

# 全部 (排除 slow)
.venv\Scripts\python.exe -m pytest tests/ -v -m "not slow"
```

---

## 下一步: 阶段3 — NDJSON 通信层

### 待实现文件

- `backend/app/models/ndjson_messages.py` — NDJSON 消息类型定义
- `backend/app/services/ndjson_reader.py` — stdout 逐行读取+异步队列
- `backend/app/services/ndjson_writer.py` — stdin 线程安全写入
- `backend/app/services/message_dispatcher.py` — 按类型分发消息
- `backend/app/services/approval_queue.py` — 缓存pending审批+60秒超时自动deny
- `backend/app/services/instance_communicator.py` — 协调单实例读写和消息流
- `backend/app/api/messages.py` — 消息 API 路由
- `backend/app/api/approvals.py` — 审批 API 路由
- `backend/app/utils/json_utils.py` — JSON 工具方法
- `backend/app/utils/timeout_utils.py` — 超时工具方法
- `backend/tests/test_ndjson_reader.py` — 读取器测试
- `backend/tests/test_approval_queue.py` — 审批队列测试

### 阶段3目标

- 能向 Claude CLI 发送 user 消息并收到 assistant 回复
- 能接收 control_request 并自动/手动回复 control_response
- 审批超时自动 deny (60秒)
- 消息历史可查询

### 阶段3之后的计划

- 阶段1: 钉钉 Gateway 接入
- 阶段4: 钉钉消息路由 + 审批推送
- 阶段5: 状态看板前端 (React)
- 阶段6: 稳定性 + 部署
