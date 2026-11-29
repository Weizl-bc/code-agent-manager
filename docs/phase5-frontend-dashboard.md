# 阶段5 — 状态看板 (前端)

## 目标
Web UI 看板，展示所有 Claude CLI 实例的实时状态。

## 前置条件
- 阶段 2-4 后端 API 已完成

## 任务清单 (8项)

| ID | 任务 | 状态 |
|----|------|------|
| p5-1 | 搭建 React 19 + Vite + TS 项目 (Ant Design v6 + Zustand + Axios) | pending |
| p5-2 | 实现实例列表页 InstanceList.tsx — 状态看板+颜色标识+操作按钮 | pending |
| p5-3 | 实现实例详情页 InstanceDetail.tsx — 消息历史+审批列表+实时日志 | pending |
| p5-4 | 实现创建实例弹窗 CreateInstanceModal.tsx | pending |
| p5-5 | 实现实时更新 — usePolling/useInstances/useApprovals Hooks | pending |
| p5-6 | 实现通用组件 InstanceCard/MessageLog/ApprovalCard/StatusBadge | pending |
| p5-7 | 实现 API 层 + types + store + utils | pending |
| p5-8 | 验证 — 看板展示、创建终止、消息历史、在线审批、近实时更新 | pending |

## 产出文件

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

## 验证标准
- [ ] 看板能展示所有实例状态
- [ ] 能创建和终止实例
- [ ] 能查看实例消息历史
- [ ] 能在线审批 control_request
- [ ] 状态变更能近实时更新 (延迟 < 5秒)
