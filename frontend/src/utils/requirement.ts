import type { RequirementStatus, WorkerTaskStatus } from '@/types'

export const REQUIREMENT_STATUS_LABEL: Record<RequirementStatus, string> = {
  draft: '草稿',
  planning: '规划中',
  running: '进行中',
  review: '待验收',
  completed: '已完成',
  failed: '已失败',
  cancelled: '已取消',
}

export const REQUIREMENT_STATUS_COLOR: Record<RequirementStatus, string> = {
  draft: 'default',
  planning: 'blue',
  running: 'green',
  review: 'gold',
  completed: 'cyan',
  failed: 'red',
  cancelled: 'default',
}

export const WORKER_TASK_LABEL: Record<WorkerTaskStatus, string> = {
  none: '未分配',
  pending: '待派活',
  assigned: '已派活',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
}

export const WORKER_TASK_COLOR: Record<WorkerTaskStatus, string> = {
  none: 'default',
  pending: 'default',
  assigned: 'blue',
  done: 'green',
  failed: 'red',
  cancelled: 'default',
}

export const REQUIREMENT_STATUS_OPTIONS = (
  Object.keys(REQUIREMENT_STATUS_LABEL) as RequirementStatus[]
).map((value) => ({ value, label: REQUIREMENT_STATUS_LABEL[value] }))

export type HeaderTone = 'blue' | 'violet' | 'green' | 'orange' | 'red'

export function requirementTone(status: RequirementStatus): HeaderTone {
  if (status === 'running') return 'green'
  if (status === 'review') return 'orange'
  if (status === 'failed') return 'red'
  if (status === 'planning') return 'violet'
  return 'blue'
}

export const WORKER_ROLE_OPTIONS = [
  'frontend',
  'backend',
  'test',
  'review',
  'docs',
].map((value) => ({ value, label: value }))

export const REQUIREMENT_EVENT_LABEL: Record<string, string> = {
  created: '创建需求',
  updated: '编辑需求',
  provisioning_started: '开始准备工作区',
  provisioned: '工作区准备完成',
  provision_failed: '工作区准备失败',
  auto_start_failed: '自动启动编排实例失败',
  orchestrator_spawned: '启动编排实例',
  started: '编排实例已就绪',
  resumed: '恢复编排实例',
  cancelled: '取消需求',
  completed: '验收完成',
  reopened: '重新打开',
  child_created: '创建子实例',
  child_added_notified: '已通知编排实例',
  task_sent: '下发任务',
  child_turn_completed: '子实例完成一轮',
  child_crashed: '子实例崩溃',
  child_stopped: '子实例停止',
  child_notification_sent_turn_completed: '已唤醒编排实例',
  child_notification_sent_crashed: '已通知崩溃',
  child_notification_sent_stopped: '已通知停止',
  child_task_updated: '更新子任务状态',
  plan_updated: '更新计划',
  finish_requested: '提交验收',
  notification_failed: '唤醒/通知失败',
  initial_brief_failed: '初始消息发送失败',
  resume_brief_failed: '恢复消息发送失败',
  orchestrator_message: '用户消息',
  task_send_failed: '任务发送失败',
}
