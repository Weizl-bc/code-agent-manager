# NDJSON 协议参考

Claude Code CLI 通过 NDJSON (换行分隔的 JSON) 协议在 stdin/stdout 上进行双向通信。
本文档记录已验证的消息格式，基于 4 个 PoC 的实际测试结果。

## CLI 启动参数

```bash
claude -p \
  --output-format stream-json \
  --input-format stream-json \
  --verbose \
  --permission-prompt-tool stdio \
  --permission-mode <mode>
```

| 参数 | 说明 |
|------|------|
| -p / --print | 非交互模式，不启动 TUI |
| --output-format stream-json | stdout 输出 NDJSON |
| --input-format stream-json | stdin 接收 NDJSON |
| --verbose | 输出完整消息流 |
| --permission-prompt-tool stdio | 通过 stdin/stdout 发起权限审批 (必须) |
| --permission-mode | 初始权限模式: plan / default / auto |

### Windows 特殊处理

```python
CLAUDE_BIN = r"C:\Users\<user>\AppData\Roaming\npm\claude.cmd"
```

必须用 `.cmd` 全路径，不能只写 `claude`。

### 权限模式说明

| 模式 | 行为 |
|------|------|
| plan | Read 类工具自动执行，Write/Bash 类需要审批 |
| default | 所有需要权限的工具都发 control_request |
| auto | 自动批准所有工具 (相当于 bypass) |

注意: `--dangerously-skip-permissions` 会抑制所有 control_request，如果要拦截审批就不能用这个 flag。

---

## stdout 消息 (CLI → 外部)

### 1. system/init — 会话初始化

CLI 启动后发送的第一条消息，包含会话信息。

```json
{
  "type": "system",
  "subtype": "init",
  "session_id": "2731b726-f9d4-...",
  "cwd": "C:\\Users\\18071",
  "model": "dashscope/glm-5.2[1m]",
  "permissionMode": "plan",
  "tools": ["Task","Bash","Read","Edit","Write","TodoWrite","Glob","Grep","WebFetch","WebSearch"],
  "mcp_servers": [],
  "slash_commands": ["deep-research","design-sync","dataviz","update-config","verify"],
  "agents": ["claude","Explore","general-purpose","Plan","statusline-setup"],
  "apiKeySource": "...",
  "output_style": "default"
}
```

**关键字段**:
- `session_id` — 会话唯一 ID，用于 --resume
- `permissionMode` — 当前权限模式
- `tools` — 可用工具列表

注意: CLI 可能因模型 fallback 发送多条 system/init，只有第一条有效。

### 2. assistant — Claude 回复

```json
{
  "type": "assistant",
  "message": {
    "role": "assistant",
    "content": [
      {"type": "text", "text": "我来读取这个文件的内容。"},
      {"type": "tool_use", "id": "toolu_xxx", "name": "Read", "input": {"file_path": "/path/to/file"}}
    ]
  }
}
```

content 数组可能包含:
- `text` 块 — Claude 的文本回复
- `tool_use` 块 — 工具调用请求

### 3. user (tool_result) — 工具执行结果

```json
{
  "type": "user",
  "message": {
    "role": "user",
    "content": [
      {
        "type": "tool_result",
        "tool_use_id": "toolu_xxx",
        "content": "文件内容..."
      }
    ]
  }
}
```

这是 CLI 内部执行工具后，把结果注入对话流的通知。

### 4. control_request — 权限审批请求

```json
{
  "type": "control_request",
  "request_id": "a925eb41-102e-4ad0-ab07-9246118ad6e9",
  "request": {
    "subtype": "can_use_tool",
    "tool_name": "Write",
    "display_name": "Write",
    "input": {
      "file_path": "C:\\Users\\18071\\test_poc.txt",
      "content": "Hello from proxy"
    },
    "description": "test_poc.txt",
    "permission_suggestions": [
      {"type": "setMode", "mode": "acceptEdits", "destination": "session"}
    ],
    "tool_use_id": "toolu_31c414660e77441d8e05cf6c"
  }
}
```

**关键约束**:
- 外部必须在 60 秒内回复 control_response
- 超时不回复: CLI 进程阻塞或报错

### 5. result — Turn 完成事件

```json
{
  "type": "result",
  "subtype": "success",
  "total_cost_usd": 0.04,
  "num_turns": 2,
  "duration_ms": 3500,
  "duration_api_ms": 3200
}
```

可能包含 `permission_denials` 字段 (如果审批被拒绝)。

### 6. stream_event — 原始 API 流 (可选)

需要 `--include-partial-messages` flag，默认不输出。

---

## stdin 消息 (外部 → CLI)

### 1. user — 发送用户消息

```json
{
  "type": "user",
  "message": {
    "role": "user",
    "content": [
      {"type": "text", "text": "你的提示词"}
    ]
  }
}
```

写入后 CLI 开始处理，输出会通过 stdout 流式返回。

### 2. control_response — 审批响应 (approve)

```json
{
  "type": "control_response",
  "response": {
    "subtype": "success",
    "request_id": "a925eb41-102e-4ad0-ab07-9246118ad6e9",
    "response": {
      "behavior": "allow",
      "updatedInput": {
        "file_path": "C:\\Users\\18071\\test_poc.txt",
        "content": "Hello from proxy"
      }
    }
  }
}
```

**关键**: `updatedInput` 不能省略，必须回显原始 input 或修改后的 input。

### 3. control_response — 审批响应 (deny)

```json
{
  "type": "control_response",
  "response": {
    "subtype": "success",
    "request_id": "a925eb41-102e-4ad0-ab07-9246118ad6e9",
    "response": {
      "behavior": "deny",
      "message": "用户拒绝了此操作"
    }
  }
}
```

**关键**: `message` 不能省略。

### 4. control_request — 主动控制请求

```json
{
  "type": "control_request",
  "request_id": "<unique-id>",
  "request": {
    "subtype": "set_permission_mode",
    "mode": "plan"
  }
}
```

用于主动切换权限模式。CLI 会回复一个 control_response 确认。

### 5. control_request / set_model — 会话内切换模型 ✅ 已实测 (PoC 5)

```json
{
  "type": "control_request",
  "request_id": "<unique-id>",
  "request": {
    "subtype": "set_model",
    "model": "sonnet"
  }
}
```

信封形状与 `set_permission_mode` **完全同构** (实测通过)。`model` 取 `--model` 接受的同一套写法
(别名 `sonnet`/`opus`/`haiku`, 或 `提供者/模型名称` 全名); `model` 传 `null` 表示「交还给默认」(二进制内
确实有该分支, 但**未实测**, 本项目一律发字符串)。

成功回执 —— **没有 payload, 不回显模型名**:

```json
{"type":"control_response","response":{"subtype":"success","request_id":"poc-1789985619"}}
```

失败回执 —— **`error` 是一段纯字符串** (这里直接是代理/网关的 400 文本, 不是 `{code:...}` 对象):

```json
{"type":"control_response","response":{"subtype":"error","request_id":"poc-1789985665","error":"API error: 400 {\"type\":\"error\",\"error\":{\"type\":\"invalid_request_error\",\"message\":\"模型名称格式无效，请使用 '提供商/模型名称' 格式，如 dashscope/qwen3.6-plus\"}}"}}
```

`request_id` 嵌在 `response` 里面 (不是顶层), 实测与我们的 id 精确匹配。

### 6. control_response (CLI → 我们)

上一节是唯一实测过的形态。二进制里还可能出现 `{request_id, response:{subtype, response:{...}}}`
(带 `response.response` 载荷的形态, 如 `initialize` 的 slash commands 回执) —— 因此 `request_id`
提取规则是**先顶层、再 `response.request_id`**, 判成功看 `response.subtype === "success"`。

---

## 消息类型速查表

| 方向 | type | subtype | 用途 |
|------|------|---------|------|
| stdout | system | init | 会话初始化 (实测**每轮**都发, 且首条输入前不发) |
| stdout | system | thinking_tokens | token 计数 (可忽略) |
| stdout | assistant | - | Claude 回复 (文本+工具) |
| stdout | user | - | 工具执行结果 |
| stdout | control_request | can_use_tool | 工具权限审批 |
| stdout | control_request | set_permission_mode | 模式切换请求 |
| stdout | control_response | success / error | 对我们 control_request 的回执 ✅ PoC 5 |
| stdout | result | success/error | Turn 完成摘要 (含 `modelUsage`, 可作模型生效证据) |
| stdout | stream_event | - | 原始 API 流 (可选) |
| stdin | user | - | 发送用户消息 |
| stdin | control_response | success | 回复审批 (allow/deny) |
| stdin | control_request | set_permission_mode | 主动切换模式 |
| stdin | control_request | set_model | 会话内切换模型 ✅ PoC 5 |

---

## PoC 验证记录

### PoC 1 — bypass 模式

- 启动: `--dangerously-skip-permissions` (无 permission-prompt-tool)
- 输入: "ls"
- 结果: Claude 执行 Bash 工具 → 返回文件列表 → cost=$0.14
- 验证: 基本消息收发 ✅

### PoC 2 — 无 bypass + permission-prompt-tool

- 启动: `--permission-prompt-tool stdio` (无 bypass)
- 输入: "ls"
- 结果: 自动执行 (未触发 control_request) → cost=$0.05
- 验证: permission-prompt-tool 不影响自动执行的工具 ✅

### PoC 3 — plan 模式

- 启动: `--permission-mode plan --permission-prompt-tool stdio`
- 输入: "Read the file .env"
- 结果: Read 工具自动执行 (plan 模式下) → cost=$0.05
- 验证: plan 模式 Read 自动执行 ✅

### PoC 4 — default 模式 + 权限审批

- 启动: `--permission-mode default --permission-prompt-tool stdio`
- 输入: "Create a new file called test_poc.txt"
- 结果: 收到 control_request (Write 工具) → 回复 allow → 文件创建成功 → cost=$0.04
- 验证: 完整审批流程 ✅

### PoC 5 — 会话内 set_model ✅ (2026-09-21, CLI 2.1.278)

代理环境 (`ANTHROPIC_BASE_URL` + `ANTHROPIC_DEFAULT_*_MODEL` 别名映射), 启动 `--model haiku`,
走与生产完全相同的 BASE_ARGS (含 `--permission-prompt-tool stdio --permission-mode default`)。

| 步骤 | 实测结果 |
|------|----------|
| 第一轮 (基线) | `init.model=dashscope/qwen3.8-flash`, `message.model=qwen3.8-flash`, `modelUsage=[dashscope/qwen3.8-flash]` |
| 发 E1 信封 | **20 ms** 后收到 `control_response{subtype:success, request_id:我们的 id}` |
| 第二轮 | `init.model=dashscope/deepseek-v4.1-flash[1M]`, `message.model=deepseek-v4.1-flash`, `modelUsage` 出现第二个键 |
| 负例 (`no-such-model-xyz`) | **60 ms** 后 `control_response{subtype:error, error:"API error: 400 …模型名称格式无效…"}`, 第二轮模型**未变** |

四条关键结论:

1. **`set_model` 真的能改正在跑的 CLI 会话的模型** —— 助手消息的 `model` 与 `result.modelUsage` 的键都变了, 不是空操作。
2. **回执亚秒级** (实测 20–60 ms) —— 后端同步等裁决完全可行, 15 s 超时极其宽裕。
3. **成功回执不回显模型名** —— 所以持久化只能存「我们请求的那个值」; 想拿 CLI 嘴里真实生效的名字只能看下一轮 `init.model`, 而那串是**解析后的全名** (`dashscope/deepseek-v4.1-flash[1M]`), 跟用户选的别名 `sonnet` 不是一回事 → **绝不能拿它覆盖 `Instance.model`** (前端的值会对不上选项)。
4. **失败时 `error` 是纯字符串** (本次是网关中文报错) —— 不是 `{code}` 对象, 所以 UI 只能原文展示 (截断)。二进制里那些 `unrecognized_model` / `model_not_available_for_org` 错误码**不走这条路径**, 别指望按码分支。

另记两个协议事实:

- **`system/init` 在收到第一条输入之前不会发** (进程刚起时干等 init 会永远等不到, 本 PoC 第一版就踩了)。
- **`system/init` 每轮都发一次**, 切模型后那一条带的是新模型 —— 印证了分发器「重复 init 不覆盖会话信息」这条防御的必要性。
- 切模型成功后紧跟了一条 `{"type":"user"}` 事件 (我们没发过的) —— 处理 user 事件的去重逻辑要能容忍这种无主 user。
- CLI 的 stdout 是 **UTF-8** (中文错误能完整穿过 `Popen(encoding="utf-8")`)。之前看到的乱码是我们自己 `print` 到 cp936 标准输出落盘造成的, 与协议无关。

### PoC 脚本位置

```
C:\Users\18071\AppData\Local\Temp\claude_proxy_poc.py   (PoC 1)
C:\Users\18071\AppData\Local\Temp\claude_proxy_poc2.py  (PoC 2)
C:\Users\18071\AppData\Local\Temp\claude_proxy_poc3.py  (PoC 3)
C:\Users\18071\AppData\Local\Temp\claude_proxy_poc4.py  (PoC 4)
C:\Users\18071\AppData\Local\Temp\claude_set_model_poc.py  (PoC 5: --envelope E1|E2|E3 --from-model --to-model)
```

---

## 常见陷阱

1. **`--permission-prompt-tool stdio` 必须加** — 否则 control_request 永远不会发送，工具在非交互模式下自动 deny
2. **`--dangerously-skip-permissions` 抑制 control_request** — 如果要拦截审批，不能用这个 flag
3. **allow 响应必须带 `updatedInput`** — 省略会导致错误
4. **deny 响应必须带 `message`** — 省略会导致错误
5. **request_id 必须完全匹配** — control_response 的 request_id 必须与 control_request 的一致
6. **plan 模式下 Read 工具自动执行** — 不发 control_request，只有 Write/Bash 等才发
7. **Windows 用 `claude.exe` 全路径** — `%APPDATA%\npm\node_modules\@anthropic-ai\claude-code\bin\claude.exe`。`claude.cmd` 包装会把 stdout 搞成一次性全给 (见 `utils/subprocess_utils.py` 注释), 不要用 .cmd
8. **多条 system/init** — 实测**每一轮都会发一条** (不只是 fallback 重试), 且第一条要等我们发出首条输入后才会有; 只有第一条的会话字段 (session_id/cwd/tools) 有意义, 但 `model` 字段**每轮都是当时真值**
9. **已有 TUI 会话无法接管** — 只能用 NDJSON flags 启动的新会话
10. **60 秒超时** — control_request 发出后 60 秒内必须回复，否则 CLI 报错
11. **`set_model` 成功回执不回显模型** — 只有 `{subtype:"success", request_id}`; 想确认生效要么看下一轮 `system/init.model`, 要么看 `result.modelUsage` 的键 (见 PoC 5)
12. **回执里的模型是「解析后的全名」** — 代理环境下别名 `sonnet` 会变成 `dashscope/deepseek-v4.1-flash[1M]` 这类字符串, 拿它覆盖我们自己存的别名会让前端选择框的值对不上选项
13. **失败回执的 `error` 是字符串不是对象** — 别写 `error.get("code")`, 要两种形态都兜 (本次 `AttributeError` 就是这么来的)
14. **control_request 失败会留下 pending 记录** — 同一个 request_id 不会重发就石沉大海; 实测亚秒回执, 所以「等不到」基本等价于「这个信封形状 CLI 不认」, 排查时先换信封而不是先加超时

---

## 参考链接

- 官方 Headless 文档: https://code.claude.com/docs/en/headless
- CLI 参考: https://code.claude.com/docs/en/cli-reference
- Agent SDK 权限: https://platform.claude.com/docs/en/agent-sdk/permissions
- Agent SDK 用户输入: https://platform.claude.com/docs/en/agent-sdk/user-input
- stream-json 协议 gist: https://gist.github.com/SamSaffron/603648958a8c18ceae34939a8951d417
- WebSocket 协议逆向文档: https://github.com/The-Vibe-Company/companion/blob/main/WEBSOCKET_PROTOCOL_REVERSED.md
- Companion 项目 (Web UI): https://github.com/The-Vibe-Company/companion
- Go SDK: https://github.com/Roasbeef/claude-agent-sdk-go
- Rust SDK: https://lib.rs/crates/apiari-claude-sdk
