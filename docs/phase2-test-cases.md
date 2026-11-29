# 阶段2 测试用例

## 文件分布

| 测试文件 | 被测模块 | 用例数 | 类型 |
|---------|---------|--------|------|
| test_instance_model.py | models/instance.py | 5 | 单元 |
| test_instance_status.py | models/instance_status.py | 3 | 单元 |
| test_claude_config.py | config/claude_config.py | 4 | 单元 |
| test_path_utils.py | utils/path_utils.py | 4 | 单元 |
| test_subprocess_utils.py | utils/subprocess_utils.py | 3 | 单元 |
| test_process_manager.py | core/process_manager.py | 11 | Mock |
| test_instance_registry.py | core/instance_registry.py | 7 | 单元 |
| test_health_checker.py | core/health_checker.py | 4 | 单元 |
| test_instances_api.py | api/instances.py | 9 | Mock |
| test_real_cli_lifecycle.py | 真实 CLI 生命周期 | 8 | 集成 |
| test_real_cli_messaging.py | 真实 CLI 消息收发 | 10 | 集成 |
| test_real_cli_plan_mode.py | 真实 CLI plan 模式审批 | 9 | 集成 |
| test_real_cli_default_mode.py | 真实 CLI default 模式审批 | 8 | 集成 |
| test_real_cli_edge_cases.py | 真实 CLI 边界情况 | 9 | 集成 |
| **合计** | | **94** | |

---

## test_instance_model.py — 实例数据模型

### TC-MODEL-01: 创建实例对象，验证默认值
- 输入: Instance(name="前端", project_path="D:/project")
- 断言: id 非空且为 UUID 格式
- 断言: status == InstanceStatus.IDLE
- 断言: permission_mode == "default"
- 断言: created_at 为当前时间
- 断言: total_cost_usd == 0.0
- 断言: num_turns == 0

### TC-MODEL-02: 创建实例对象，验证自定义参数
- 输入: Instance(name="后端", project_path="D:/backend", permission_mode="plan")
- 断言: permission_mode == "plan"

### TC-MODEL-03: 实例状态变更
- 操作: instance.status = InstanceStatus.RUNNING → InstanceStatus.WAITING_APPROVAL
- 断言: status == InstanceStatus.WAITING_APPROVAL

### TC-MODEL-04: 实例序列化为字典 (to_dict)
- 操作: instance.to_dict()
- 断言: 字典包含所有字段
- 断言: dict["status"] == instance.status.value

### TC-MODEL-05: 实例从字典恢复 (from_dict)
- 操作: Instance.from_dict(instance.to_dict())
- 断言: 恢复后的对象与原对象字段一致

---

## test_instance_status.py — 状态枚举

### TC-STATUS-01: 所有状态值
- 断言: InstanceStatus.IDLE.value == "idle"
- 断言: InstanceStatus.RUNNING.value == "running"
- 断言: InstanceStatus.WAITING_APPROVAL.value == "waiting_approval"
- 断言: InstanceStatus.CRASHED.value == "crashed"
- 断言: InstanceStatus.STOPPED.value == "stopped"

### TC-STATUS-02: 从字符串创建枚举
- 操作: InstanceStatus("running")
- 断言: 结果 == InstanceStatus.RUNNING

### TC-STATUS-03: 无效状态字符串抛异常
- 输入: InstanceStatus("invalid")
- 断言: 抛出 ValueError

---

## test_claude_config.py — Claude CLI 配置

### TC-CONFIG-01: 默认 CLI 路径
- 操作: ClaudeConfig()
- 断言: cli_path 不为空
- 断言: cli_path 以 ".cmd" 结尾 (Windows) 或 "claude" (Linux/Mac)

### TC-CONFIG-02: 默认启动参数
- 操作: ClaudeConfig().get_default_args()
- 断言: 参数列表包含 "-p"
- 断言: 包含 "--output-format", "stream-json"
- 断言: 包含 "--input-format", "stream-json"
- 断言: 包含 "--verbose"
- 断言: 包含 "--permission-prompt-tool", "stdio"

### TC-CONFIG-03: 自定义权限模式参数
- 输入: ClaudeConfig().get_args(permission_mode="plan")
- 断言: 参数包含 "--permission-mode", "plan"
- 输入: ClaudeConfig().get_args(permission_mode="default")
- 断言: 参数包含 "--permission-mode", "default"

### TC-CONFIG-04: CLI 路径存在性检查
- 操作: ClaudeConfig().validate_cli_path()
- 断言: 路径对应的文件存在 (本机已安装 claude.cmd)

---

## test_path_utils.py — 路径工具

### TC-PATH-01: 规范化 Windows 路径
- 输入: normalize_path("D:\\\\project\\\\src")
- 断言: 结果为正斜杠格式或统一格式

### TC-PATH-02: 规范化 Unix 路径
- 输入: normalize_path("/home/user/project/src")
- 断言: 结果不包含反斜杠

### TC-PATH-03: 验证项目路径存在
- 输入: validate_project_path("D:/github/code-agent-manager")
- 断言: 返回 True

### TC-PATH-04: 项目路径不存在抛异常
- 输入: validate_project_path("D:/nonexistent/path")
- 断言: 抛出 FileNotFoundError 或返回 False

---

## test_subprocess_utils.py — 子进程工具

### TC-PROC-UTIL-01: 构建子进程启动参数
- 输入: build_claude_command(cli_path="C:/claude.cmd", permission_mode="default")
- 断言: 返回列表, 第一项为 cli_path
- 断言: 包含所有必需 flags

### TC-PROC-UTIL-02: 创建 Popen 对象参数验证
- 操作: get_popen_kwargs()
- 断言: stdin == subprocess.PIPE
- 断言: stdout == subprocess.PIPE
- 断言: stderr == subprocess.PIPE
- 断言: text == True
- 断言: bufsize == 1

### TC-PROC-UTIL-03: Windows 特殊处理
- 操作: 检测平台, Windows 下 cli_path 应为 .cmd 后缀
- 断言: 在 Windows 上 cli_path 包含 "claude.cmd"

---

## test_process_manager.py — 进程管理器

### TC-PM-01: 启动 Claude CLI 子进程
- 操作: process_manager.create(name="test", project_path="D:/github", permission_mode="default")
- 断言: 返回 instance_id 非空
- 断言: proc.poll() is None (进程存活)
- 断言: instance.status == InstanceStatus.IDLE

### TC-PM-02: 读取 stdout 获取 system/init 消息
- 前置: 已创建实例
- 操作: 读取 stdout 第一行 JSON
- 断言: msg["type"] == "system"
- 断言: msg["subtype"] == "init"
- 断言: msg["session_id"] 非空
- 断言: msg["model"] 非空

### TC-PM-03: 终止运行中的实例
- 前置: 已创建实例且进程存活
- 操作: process_manager.terminate(instance_id)
- 断言: instance.status == InstanceStatus.STOPPED
- 断言: proc.poll() is not None (进程已退出)

### TC-PM-04: 终止不存在的实例抛异常
- 输入: process_manager.terminate("nonexistent-id")
- 断言: 抛出 InstanceNotFoundError 或类似异常

### TC-PM-05: 查询单个实例状态
- 前置: 已创建实例
- 操作: process_manager.get_instance(instance_id)
- 断言: 返回 Instance 对象
- 断言: instance.id == 创建时的 id

### TC-PM-06: 查询不存在的实例抛异常
- 输入: process_manager.get_instance("nonexistent-id")
- 断言: 抛出 InstanceNotFoundError

### TC-PM-07: 列出所有实例
- 前置: 创建 2 个实例
- 操作: process_manager.list_instances()
- 断言: 返回列表长度 >= 2

### TC-PM-08: 检测进程崩溃
- 前置: 已创建实例
- 操作: 手动 kill 子进程 (proc.kill())
- 操作: process_manager.check_health(instance_id)
- 断言: instance.status == InstanceStatus.CRASHED

### TC-PM-09: 创建实例时指定工作目录
- 输入: project_path="D:/github/code-agent-manager"
- 断言: proc 的 cwd 与输入一致
- 断言: system/init 消息的 cwd 字段与输入一致

### TC-PM-10: 重复创建同名实例
- 操作: 连续创建两个 name="test" 的实例
- 断言: 两个实例 id 不同
- 断言: 两个进程都存活

### TC-PM-11: 终止后清理资源
- 前置: 已创建并终止的实例
- 操作: 检查 stdin/stdout/stderr 管道是否关闭
- 断言: proc.stdin is None 或已关闭
- 断言: 无人读 stdout 导致管道缓冲满

---

## test_instance_registry.py — 实例注册表

### TC-REG-01: 注册新实例
- 操作: registry.register(instance)
- 断言: registry.get(instance.id) 返回该实例

### TC-REG-02: 获取不存在的实例
- 输入: registry.get("nonexistent-id")
- 断言: 抛出 KeyError 或 InstanceNotFoundError

### TC-REG-03: 注销实例
- 前置: 已注册实例
- 操作: registry.unregister(instance.id)
- 操作: registry.get(instance.id)
- 断言: 抛出 KeyError 或 InstanceNotFoundError

### TC-REG-04: 列出所有注册实例
- 前置: 注册 3 个实例
- 操作: registry.list_all()
- 断言: 返回列表长度 == 3

### TC-REG-05: 按状态过滤实例
- 前置: 注册 3 个实例, 2 个 running, 1 个 idle
- 操作: registry.list_by_status(InstanceStatus.RUNNING)
- 断言: 返回列表长度 == 2

### TC-REG-06: 更新实例状态
- 前置: 已注册实例, 状态为 IDLE
- 操作: registry.update_status(instance.id, InstanceStatus.RUNNING)
- 断言: registry.get(instance.id).status == InstanceStatus.RUNNING

### TC-REG-07: 线程安全注册/注销
- 操作: 多线程同时注册 10 个实例
- 断言: registry.list_all() 长度 == 10 (无丢失)
- 断言: 无并发异常

---

## test_health_checker.py — 健康检查

### TC-HC-01: 存活进程返回健康
- 前置: 已创建实例, 进程存活
- 操作: health_checker.check(instance_id)
- 断言: 返回 True
- 断言: instance.status == InstanceStatus.RUNNING 或 IDLE

### TC-HC-02: 已终止进程返回不健康
- 前置: 创建实例后 terminate
- 操作: health_checker.check(instance_id)
- 断言: 返回 False
- 断言: instance.status == InstanceStatus.STOPPED 或 CRASHED

### TC-HC-03: 批量健康检查
- 前置: 创建 3 个实例, 其中 1 个被 kill
- 操作: health_checker.check_all()
- 断言: 返回字典, 3 个条目
- 断言: 1 个返回 False, 2 个返回 True

### TC-HC-04: 崩溃实例状态更新
- 前置: 创建实例, proc.kill()
- 操作: health_checker.check(instance_id)
- 断言: instance.status 被更新为 CRASHED
- 断言: 返回 False

---

## test_instances_api.py — API 路由

### TC-API-01: POST /api/instances — 创建实例
- 请求: POST /api/instances, body: {"name":"test","project_path":"D:/github","permission_mode":"default"}
- 断言: status_code == 201
- 断言: response["id"] 非空
- 断言: response["status"] == "idle"

### TC-API-02: POST /api/instances — 缺少必填字段
- 请求: POST /api/instances, body: {"name":"test"}  (缺 project_path)
- 断言: status_code == 422

### TC-API-03: POST /api/instances — 无效权限模式
- 请求: POST /api/instances, body: {"name":"test","project_path":"D:/github","permission_mode":"invalid"}
- 断言: status_code == 422 或 400

### TC-API-04: GET /api/instances — 列出所有实例
- 前置: 已创建 2 个实例
- 请求: GET /api/instances
- 断言: status_code == 200
- 断言: response 是列表, 长度 >= 2

### TC-API-05: GET /api/instances/{id} — 查询单个实例
- 前置: 已创建实例
- 请求: GET /api/instances/{id}
- 断言: status_code == 200
- 断言: response["id"] == 创建时的 id

### TC-API-06: GET /api/instances/{id} — 不存在的实例
- 请求: GET /api/instances/nonexistent-id
- 断言: status_code == 404

### TC-API-07: DELETE /api/instances/{id} — 终止实例
- 前置: 已创建实例
- 请求: DELETE /api/instances/{id}
- 断言: status_code == 200
- 断言: response["status"] == "stopped"

### TC-API-08: DELETE /api/instances/{id} — 不存在的实例
- 请求: DELETE /api/instances/nonexistent-id
- 断言: status_code == 404

### TC-API-09: GET /api/instances — 空列表
- 前置: 无任何实例
- 请求: GET /api/instances
- 断言: status_code == 200
- 断言: response == []

---

## 测试执行

### 单元测试 + Mock 测试 (不依赖真实 claude.cmd)
```bash
cd D:/github/code-agent-manager/backend
python -m pytest tests/test_instance_model.py tests/test_instance_status.py \
  tests/test_claude_config.py tests/test_path_utils.py tests/test_subprocess_utils.py \
  tests/test_process_manager.py tests/test_instance_registry.py \
  tests/test_health_checker.py tests/test_instances_api.py -v
```

### 集成测试 (需要真实 claude.cmd 可用)
```bash
python -m pytest tests/test_real_cli_lifecycle.py tests/test_real_cli_messaging.py \
  tests/test_real_cli_plan_mode.py tests/test_real_cli_default_mode.py \
  tests/test_real_cli_edge_cases.py -v -m integration
```

### 全部测试
```bash
python -m pytest tests/ -v
```

### 仅快速测试 (排除集成和慢速)
```bash
python -m pytest tests/ -v -m "not integration and not slow"
```

## Mock 策略

对于依赖真实 Claude CLI 进程的用例 (TC-PM-01 ~ 11), 有两种策略:

### 策略 A: 集成测试 (推荐先跑)
- 真实启动 claude.cmd 子进程
- 真实读 stdout NDJSON 流
- 优点: 验证真实行为
- 缺点: 需要 claude.cmd 可用, 较慢

### 策略 B: Mock 测试
- 用 mock subprocess.Popen, 返回预设的 stdout 行
- 优点: 快速, 不依赖 claude.cmd
- 缺点: 不验证真实行为

建议: 先写 Mock 版本确保逻辑正确, 再写集成测试版本验证真实行为。
pytest marker 区分: `@pytest.mark.integration` 标记需要真实 claude.cmd 的用例。
`@pytest.mark.slow` 标记执行时间 > 60 秒的用例。

## pytest 配置

### conftest.py fixtures
- `claude_config` — 返回本机 ClaudeConfig 实例
- `temp_project_dir` — 创建临时目录作为 project_path
- `process_manager` — 返回 ProcessManager 实例
- `api_client` — 返回 FastAPI TestClient
- `real_cli_instance` — 启动真实 Claude CLI 实例 (integration only)
- `cleanup_files` — 测试后清理创建的文件

### pytest.ini / pyproject.toml
```ini
[tool.pytest.ini_options]
markers = [
    "integration: requires real claude.cmd",
    "slow: tests that take > 60 seconds",
]
asyncio_mode = "auto"
```

### 集成测试环境要求
- claude.cmd 在 PATH 中或 ClaudeConfig 默认路径可达
- 有可用的 API Key (claude.cmd 内部已配置)
- 有写入临时文件的权限
- 网络可达 LLM 后端

---

## test_real_cli_lifecycle.py — 真实 CLI 生命周期 (集成测试)

> 全部标记 `@pytest.mark.integration`，需要真实 claude.cmd 可用

### TC-INT-LIFE-01: 真实启动 Claude CLI 并接收 system/init
- 操作: 用真实 claude.cmd 启动子进程, permission_mode="default"
- 操作: 读取 stdout 第一行 JSON
- 断言: msg["type"] == "system"
- 断言: msg["subtype"] == "init"
- 断言: msg["session_id"] 是有效 UUID
- 断言: msg["model"] 非空 (如 "dashscope/glm-5.2")
- 断言: msg["tools"] 是非空列表
- 断言: msg["permissionMode"] == "default"
- 断言: msg["cwd"] 与传入的 project_path 一致
- 断言: 进程存活 (proc.poll() is None)

### TC-INT-LIFE-02: 真实终止 Claude CLI 子进程
- 前置: 已启动实例
- 操作: process_manager.terminate(instance_id)
- 断言: 进程已退出 (proc.poll() is not None)
- 断言: instance.status == InstanceStatus.STOPPED
- 断言: proc.stdin 已关闭
- 断言: stdout 读取循环已退出

### TC-INT-LIFE-03: 进程异常退出检测
- 前置: 已启动实例, 收到 system/init 后
- 操作: proc.kill() (模拟崩溃, 不走正常终止流程)
- 操作: process_manager.check_health(instance_id)
- 断言: instance.status == InstanceStatus.CRASHED
- 断言: proc.poll() is not None (退出码非0)

### TC-INT-LIFE-04: 同一项目路径创建多个实例
- 操作: 用相同 project_path 创建 2 个实例
- 断言: 两个 instance_id 不同
- 断言: 两个进程都存活
- 断言: 两个 system/init 的 session_id 不同
- 操作: 分别 terminate 两个实例
- 断言: 两个进程都退出

### TC-INT-LIFE-05: 不同权限模式启动
- 操作 A: 启动 permission_mode="plan" 的实例
- 操作 B: 启动 permission_mode="default" 的实例
- 断言 A: system/init 的 permissionMode == "plan"
- 断言 B: system/init 的 permissionMode == "default"

### TC-INT-LIFE-06: 启动后不发送消息时的空闲状态
- 前置: 已启动实例, 收到 system/init
- 操作: 等待 5 秒, 不发送任何消息
- 断言: stdout 无新消息 (或只有 thinking_tokens 噪声)
- 断言: 进程仍然存活
- 断言: instance.status == InstanceStatus.IDLE

### TC-INT-LIFE-07: 长时间运行实例稳定性
- 前置: 已启动实例
- 操作: 等待 30 秒
- 断言: 进程仍然存活
- 断言: 无异常退出

### TC-INT-LIFE-08: 启动时传入不存在的项目路径
- 输入: project_path="D:/nonexistent/path"
- 断言: claude.cmd 可能正常启动 (CLI 内部处理 cwd) 或报错退出
- 断言: 如报错, instance.status == InstanceStatus.CRASHED
- 断言: stderr 有错误信息

---

## test_real_cli_messaging.py — 真实 CLI 消息收发 (集成测试)

> 全部标记 `@pytest.mark.integration`

### TC-INT-MSG-01: 发送简单文本任务, 接收 assistant 回复
- 前置: 已启动实例 (permission_mode="plan"), 收到 system/init
- 操作: 向 stdin 写入 user 消息: "列出当前目录下的文件"
- 断言: stdout 输出至少一条 {"type":"assistant",...} 消息
- 断言: assistant 消息的 content 中包含 text 块
- 断言: text 内容非空

### TC-INT-MSG-02: 接收 tool_use 块 (Claude 调用工具)
- 前置: 已启动实例
- 操作: 发送 "列出当前目录下的文件"
- 断言: stdout 输出 {"type":"assistant",...} 消息中包含 tool_use 块
- 断言: tool_use["name"] 非空 (如 "Bash", "Glob", "LS")
- 断言: tool_use["input"] 非空
- 断言: tool_use["id"] 非空

### TC-INT-MSG-03: 接收 tool_result (工具执行结果)
- 前置: 已发送任务, Claude 开始执行工具
- 断言: stdout 输出 {"type":"user",...} 消息
- 断言: user 消息的 content 中包含 tool_result 块
- 断言: tool_result["tool_use_id"] 与之前 tool_use["id"] 一致
- 断言: tool_result["content"] 非空

### TC-INT-MSG-04: 接收 result 完成事件
- 前置: 已发送任务, Claude 执行完毕
- 断言: stdout 输出 {"type":"result",...} 消息
- 断言: result["subtype"] == "success"
- 断言: result["total_cost_usd"] >= 0
- 断言: result["num_turns"] >= 1

### TC-INT-MSG-05: 多轮对话 (发送第二条消息)
- 前置: 第一轮对话已完成 (收到 result)
- 操作: 向 stdin 写入第二条 user 消息: "上一个结果中有多少个文件"
- 断言: 收到新的 assistant 回复
- 断言: 收到新的 result 事件
- 断言: 两个 result 的 num_turns 不同 (第二轮 > 第一轮)

### TC-INT-MSG-06: 发送空消息
- 前置: 已启动实例
- 操作: 向 stdin 写入空内容 user 消息: {"type":"user","message":{"role":"user","content":[{"type":"text","text":""}]}}
- 断言: CLI 不崩溃 (进程仍然存活)
- 断言: 可能收到 assistant 提问或忽略

### TC-INT-MSG-07: 发送中文任务
- 前置: 已启动实例
- 操作: 发送 "请用中文回答：当前时间是什么"
- 断言: assistant 回复中包含中文内容
- 断言: result 事件正常

### TC-INT-MSG-08: 发送代码相关任务
- 前置: 已启动实例, project_path 指向一个真实项目
- 操作: 发送 "读取 package.json 的内容" 或 "读取 README.md"
- 断言: Claude 调用 Read 工具
- 断言: tool_result 包含文件内容
- 断言: assistant 最终回复包含文件内容摘要

### TC-INT-MSG-09: 并行两个实例独立对话
- 前置: 启动两个实例, 分别指向不同项目
- 操作 A: 向实例1 发送 "列出文件"
- 操作 B: 向实例2 发送 "读取 README"
- 断言: 两个实例的 assistant 回复互不干扰
- 断言: 两个实例的 session_id 不同
- 断言: 两个 result 的 cost 独立

### TC-INT-MSG-10: 验证 session_id 一致性
- 前置: 已启动实例, 收到 system/init 的 session_id
- 操作: 完成一轮对话
- 断言: 所有消息都属于同一个 session (无新 system/init)

---

## test_real_cli_plan_mode.py — 真实 CLI plan 模式审批 (集成测试)

> 全部标记 `@pytest.mark.integration`
> 这些用例验证阶段3的 NDJSON 通信层在 plan 模式下的完整审批流程

### TC-INT-PLAN-01: plan 模式下 Read 工具自动执行 (不发 control_request)
- 前置: 启动 permission_mode="plan" 的实例
- 操作: 发送 "读取 README.md 文件"
- 断言: 收到 assistant 消息包含 tool_use (Read)
- 断言: 收到 tool_result (Read 自动执行)
- 断言: 未收到 control_request (plan 模式下 Read 不需要审批)
- 断言: 收到 result 完成事件

### TC-INT-PLAN-02: plan 模式下 Write 工具触发 control_request
- 前置: 启动 permission_mode="plan" 的实例
- 操作: 发送 "创建一个文件 test_plan.txt, 内容为 hello"
- 断言: 收到 assistant 消息包含 tool_use (Write)
- 断言: 收到 {"type":"control_request",...} 消息
- 断言: control_request["request"]["subtype"] == "can_use_tool"
- 断言: control_request["request"]["tool_name"] == "Write"
- 断言: control_request["request"]["input"]["file_path"] 非空
- 断言: control_request["request"]["input"]["content"] 非空
- 断言: control_request["request_id"] 非空

### TC-INT-PLAN-03: 审批 allow 后工具执行成功
- 前置: 收到 Write 的 control_request
- 操作: 回复 control_response (behavior="allow", updatedInput=原 input)
- 断言: 收到 tool_result (文件写入成功)
- 断言: 收到 assistant 确认消息 (如 "文件已创建")
- 断言: 收到 result 事件
- 断言: 实际文件已创建 (检查文件系统)

### TC-INT-PLAN-04: 审批 deny 后工具被拒绝
- 前置: 收到 Write 的 control_request
- 操作: 回复 control_response (behavior="deny", message="测试拒绝")
- 断言: 收到 assistant 消息表明工具被拒绝
- 断言: 文件未创建 (检查文件系统)
- 断言: 收到 result 事件

### TC-INT-PLAN-05: control_request 包含 permission_suggestions
- 前置: 收到 control_request
- 断言: control_request["request"]["permission_suggestions"] 非空
- 断言: suggestions 中包含 {"type":"setMode",...}
- 断言: suggestions 中 mode 值为有效模式 (如 "acceptEdits")

### TC-INT-PLAN-06: control_request 的 tool_use_id 与 tool_use 块一致
- 前置: 收到 assistant 消息中的 tool_use 块, 之后收到 control_request
- 断言: control_request["request"]["tool_use_id"] == assistant tool_use["id"]

### TC-INT-PLAN-07: allow 响应中修改 updatedInput (修改文件内容)
- 前置: 收到 Write 的 control_request, 原始 content="hello"
- 操作: 回复 allow, updatedInput 中 content 改为 "modified content"
- 断言: 文件创建成功
- 断言: 文件实际内容为 "modified content" (而非 "hello")

### TC-INT-PLAN-08: 连续多个 control_request (多工具调用)
- 前置: 已启动 plan 模式实例
- 操作: 发送 "创建文件 a.txt 内容 aaa, 然后创建文件 b.txt 内容 bbb"
- 断言: 收到至少 2 个 control_request (Write a.txt, Write b.txt)
- 操作: 依次 approve 两个 control_request
- 断言: 两个文件都创建成功
- 断言: 收到 result 完成事件

### TC-INT-PLAN-09: plan 模式 Bash 工具触发 control_request
- 前置: 已启动 plan 模式实例
- 操作: 发送 "执行 ls -la 命令"
- 断言: 收到 control_request, tool_name == "Bash"
- 操作: approve
- 断言: tool_result 包含命令输出

---

## test_real_cli_default_mode.py — 真实 CLI default 模式审批 (集成测试)

> 全部标记 `@pytest.mark.integration`

### TC-INT-DEF-01: default 模式下所有需要权限的工具都发 control_request
- 前置: 启动 permission_mode="default" 的实例
- 操作: 发送 "创建文件 test_default.txt 内容 hello"
- 断言: 收到 control_request, tool_name == "Write"
- (对比 plan 模式: plan 下 Read 不发 control_request, default 下可能所有都发)

### TC-INT-DEF-02: default 模式审批 allow 完整流程
- 前置: 收到 control_request
- 操作: 回复 allow
- 断言: 工具执行成功
- 断言: 收到 result
- 断言: 文件已创建

### TC-INT-DEF-03: default 模式审批 deny 完整流程
- 前置: 收到 control_request
- 操作: 回复 deny, message="用户拒绝"
- 断言: 工具未执行
- 断言: result 中可能包含 permission_denials

### TC-INT-DEF-04: default 模式 Read 工具行为
- 前置: 启动 default 模式实例
- 操作: 发送 "读取 README.md"
- 断言: 可能收到 control_request (Read 在 default 下需要审批) 或自动执行
- (PoC 验证: default 模式下 Read 可能自动执行, 需实际测试确认)

### TC-INT-DEF-05: default 模式连续审批
- 前置: 已启动 default 实例
- 操作: 发送 "创建文件 a.txt, 然后创建文件 b.txt"
- 断言: 收到至少 2 个 control_request
- 操作: 第一个 allow, 第二个 deny
- 断言: a.txt 创建成功, b.txt 未创建
- 断言: 收到 result

### TC-INT-DEF-06: control_response 缺少 updatedInput 导致错误
- 前置: 收到 control_request
- 操作: 回复 allow 但不包含 updatedInput
- 断言: CLI 报错或行为异常 (验证 updatedInput 是必需的)
- 断言: 进程可能崩溃或输出错误

### TC-INT-DEF-07: control_response 缺少 message (deny 时) 导致错误
- 前置: 收到 control_request
- 操作: 回复 deny 但不包含 message
- 断言: CLI 报错或行为异常 (验证 message 是必需的)

### TC-INT-DEF-08: request_id 不匹配导致错误
- 前置: 收到 control_request, request_id="abc-123"
- 操作: 回复 control_response, request_id="wrong-id"
- 断言: CLI 不处理该响应 (request_id 不匹配)
- 断言: 可能超时或忽略

---

## test_real_cli_edge_cases.py — 真实 CLI 边界情况 (集成测试)

> 全部标记 `@pytest.mark.integration`

### TC-INT-EDGE-01: control_request 60 秒超时
- 前置: 收到 control_request, 不回复
- 操作: 等待 65 秒
- 断言: CLI 超时处理 (进程崩溃 / 报错 / 自动 deny)
- 断言: 进程状态变化 (可能 CRASHED)
- 注意: 此用例执行时间约 65 秒, 标记 `@pytest.mark.slow`

### TC-INT-EDGE-02: 发送格式错误的 JSON
- 前置: 已启动实例
- 操作: 向 stdin 写入 "not a json{{{" + 换行
- 断言: CLI 不崩溃 或 报错后继续运行
- 断言: 进程仍然存活 (或优雅退出)

### TC-INT-EDGE-03: 发送缺少 type 字段的消息
- 前置: 已启动实例
- 操作: 向 stdin 写入 {"message":{"role":"user","content":[{"type":"text","text":"hi"}]}}
- 断言: CLI 可能报错或忽略
- 断言: 进程仍然存活

### TC-INT-EDGE-04: 发送未知 type 的消息
- 前置: 已启动实例
- 操作: 向 stdin 写入 {"type":"unknown_type","data":"test"}
- 断言: CLI 忽略或报错
- 断言: 进程仍然存活

### TC-INT-EDGE-05: 在没有 control_request 时发送 control_response
- 前置: 已启动实例, 未收到任何 control_request
- 操作: 向 stdin 写入 control_response (request_id="fake-id", behavior="allow")
- 断言: CLI 忽略或报错
- 断言: 进程仍然存活

### TC-INT-EDGE-06: 多条 system/init 消息 (模型 fallback)
- 前置: 已启动实例
- 操作: 读取 stdout 前 N 条消息
- 断言: 可能收到多条 system/init (因模型 fallback 重试)
- 断言: 只有第一条 system/init 有效
- 断言: 后续 system/init 的 session_id 可能不同

### TC-INT-EDGE-07: 大量消息压力测试
- 前置: 已启动实例
- 操作: 快速连续发送 5 条 user 消息
- 断言: CLI 不崩溃
- 断言: 至少处理了第一条 (可能排队处理或只处理最后一条)
- 断言: 进程仍然存活

### TC-INT-EDGE-08: stdin 管道关闭后 CLI 行为
- 前置: 已启动实例, 完成一轮对话
- 操作: 关闭 stdin (proc.stdin.close())
- 断言: CLI 检测到 stdin 关闭
- 断言: CLI 优雅退出 或 报错
- 断言: 进程退出 (proc.poll() is not None)

### TC-INT-EDGE-09: stderr 输出捕获
- 前置: 已启动实例
- 操作: 读取 stderr 输出
- 断言: stderr 可能包含调试信息 / warning
- 断言: thinking_tokens 相关的 stderr 行可被过滤
- 断言: stderr 不影响 stdout 的 NDJSON 流
