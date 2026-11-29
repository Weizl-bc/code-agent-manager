# Code Agent Manager

通过钉钉接入 Hermes Agent，统一管理多个 Claude CLI 实例的代理管理系统。

## 项目简介

Code Agent Manager 是一个 Claude CLI 多实例管理平台，核心能力：

- **钉钉接入**：用户通过钉钉与系统交互，下发任务、审批工具调用、查看状态
- **多实例管理**：创建、监控、管理多个 Claude CLI 实例，每个实例绑定独立项目
- **需求编排**：按需求组织一个编排实例与多个子实例，由编排实例通过受控 MCP 工具拆解、派活、监听与验收
- **多 Git 仓库工作区**：新建需求时可配置多个 Git 仓库，后端分别克隆到需求工作区的独立子目录
- **项目配置**：维护常用 Git 仓库的「中文名 + 地址 + 默认分支」，创建实例/需求时直接选择
- **任务路由**：用户在钉钉指定目标实例，系统将任务路由到对应 Claude CLI
- **审批推送**：Claude CLI 触发 plan 模式的 control_request 时，自动推送到钉钉让用户选择
- **状态看板**：查看所有实例的运行状态、权限模式、累计费用、当前任务

## 技术栈

| 层 | 技术 | 说明 |
|----|------|------|
| 消息网关 | Hermes Agent + 钉钉 Stream Mode | 钉钉消息收发、agent 循环 |
| 后端 | Python + FastAPI | 实例管理 API、Claude CLI 进程管理、NDJSON 协议处理 |
| 前端 | React 19 + Vite + TypeScript | 状态看板 Web UI |
| 数据存储 | SQLite | 实例状态、会话历史、审批记录 |
| 进程通信 | stdin/stdout NDJSON | 与 Claude CLI 子进程双向通信 |

## 项目结构

```
code-agent-manager/
├── docs/                   # 项目文档
│   ├── implementation-path.md   # 实施路径
│   ├── architecture.md          # 架构设计
│   └── ndjson-protocol.md      # NDJSON 协议参考
├── backend/                # 后端服务
│   ├── app/
│   │   ├── api/            # API 路由
│   │   ├── core/           # 核心逻辑（实例管理、进程生命周期）
│   │   ├── models/         # 数据模型
│   │   ├── services/       # 业务服务（NDJSON 通信、审批队列、状态追踪）
│   │   ├── utils/          # 工具方法
│   │   └── config/         # 配置
│   ├── tests/              # 测试
│   └── scripts/           # 运维脚本
├── frontend/               # 前端看板 (React + TypeScript)
│   ├── src/
│   │   ├── components/     # 通用组件
│   │   ├── pages/          # 页面组件
│   │   ├── hooks/          # 自定义 Hooks
│   │   ├── api/            # API 调用
│   │   ├── store/          # 状态管理 (Zustand)
│   │   ├── types/          # TypeScript 类型定义
│   │   └── utils/          # 工具方法
│   └── public/            # 静态资源
├── deployment/             # 部署配置
└── scripts/                # 顶层脚本
```

## 异步创建

- **创建实例**：点击创建立即返回 `starting` 占位并打开实例详情；Git 克隆与 Claude CLI 启动在后台完成。成功转为 `idle`，失败显示 `start_error`。
- **创建需求**：立即返回需求并打开详情；多 Git 仓库克隆在后台完成，详情显示「准备工作区」。完成前不能启动编排/创建子实例；失败可点击「重试准备」。
- 因此可以连续创建多个实例/需求，不需要等待前一个克隆结束。

## 项目配置

左侧「项目配置」维护常用 Git 仓库：

- 每个项目包含中文名（唯一）、Git 地址、可选默认分支；
- 配置文件：`backend/config/projects.json`（与 providers/models 同目录）；
- 创建实例时选择「已配置项目」即可按中文名选取；
- 创建需求时，每个 Git 仓库行都可以从项目配置选择，并自动回填地址与分支；
- 删除项目配置不会影响已创建的实例/需求（它们保留创建时的地址快照）。

## 需求编排（v1）

Web UI 左侧「需求列表」按需求组织工作：

1. 新建需求时填写需求正文，并配置**一个或多个 Git 仓库**（URL + 可选分支）。
   后端把每个仓库浅克隆到 `data/repos/requirements/req-<shortid>/<repo-name>/`，
   该目录是编排实例的工作区根。
2. 启动编排实例：它是一个普通 `Instance`，额外挂载 CAM HTTP MCP 控制面
   （`/mcp/orchestrator`，Bearer capability token）与编排系统提示词。
3. 在需求详情中创建前端/后端等子实例，可直接从需求工作区已克隆的仓库中选择目录；
   同一需求内活动子实例不能共用同一仓库根目录。
4. 编排实例通过 8 个窄工具工作：
   `get_requirement` / `list_children` / `send_task` / `watch_children` /
   `get_child_output` / `update_child_task` / `update_plan` / `finish_requirement`。
   子实例完成一轮后，结果监听器通过 queue 消息唤醒编排实例。
5. 全部子任务完成后编排实例提交 `review`，由用户点击「验收完成」或重新打开。

安全边界：每个需求的 token 独立，库中只存 SHA-256；编排实例没有创建/终止实例、
任意 HTTP 或文件系统 API 权限。完整设计见
[docs/requirements-orchestration-plan.md](docs/requirements-orchestration-plan.md)。

## 编码规范

- **多文件、小文件**：一个文件不超过 200 行，逻辑拆分到独立模块
- **utils 优先**：可复用的逻辑提取为 utils 方法，避免重复代码
- **单一职责**：每个模块/文件只负责一件事
- **类型标注**：Python 使用 type hints，TypeScript 使用 interface/type

## 快速开始

> 文档待补充，详见 [实施路径](docs/implementation-path.md)

## License

MIT
