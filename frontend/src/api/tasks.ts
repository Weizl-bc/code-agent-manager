import type { TasksSnapshot } from '@/types'
import { get } from '@/utils/request'

/** GET /api/instances/{id}/tasks — 子 agent 任务快照 (列表 + 活跃数 + 聚合) */
export const taskApi = {
  list: (id: string) => get<TasksSnapshot>(`/instances/${id}/tasks`),
}