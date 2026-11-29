# 阶段6 — 稳定性 + 部署

## 目标
生产级稳定性保障和部署配置。

## 前置条件
- 阶段 1-5 功能完成

## 任务清单 (7项)

| ID | 任务 | 状态 |
|----|------|------|
| p6-1 | 实现 CrashRecovery — 子进程崩溃自动重启+状态恢复 | pending |
| p6-2 | 实现 ApprovalTimeoutHandler — 超时deny+钉钉通知+重试队列 | pending |
| p6-3 | 实现 Logger — 结构化JSON日志+按实例分割+轮转 | pending |
| p6-4 | 实现 ErrorHandler — 启动失败/管道断裂/读取超时/网络重试 | pending |
| p6-5 | 编写部署配置 — Dockerfile + docker-compose + .env.example | pending |
| p6-6 | 实现 /health endpoint + 监控指标 | pending |
| p6-7 | 验证 — 崩溃恢复、日志隔离、Docker一键启动、健康检查 | pending |

## 产出文件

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

## 验证标准
- [ ] 子进程崩溃能自动恢复
- [ ] 日志按实例隔离可查
- [ ] Docker 部署可一键启动
- [ ] 健康检查 endpoint 正常响应
