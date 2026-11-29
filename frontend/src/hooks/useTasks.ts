import { useCallback } from 'react'

import { taskApi } from '@/api/tasks'
import { usePolling } from '@/hooks/usePolling'
import type { SubagentTask, TasksSnapshot } from '@/types'

/**
 * 实例子 agent 任务轮询 (实例详情页); instanceId 为空时不启用.
 * Snapshot 是整体快照, 轮询覆盖即得最新状态, 无需增量拼接.
 */
export function useTasks(instanceId?: string, interval = 4_000) {
  const fetcher = useCallback(
    () => (instanceId ? taskApi.list(instanceId) : Promise.resolve(null)),
    [instanceId],
  )
  const { data, error, loading, refresh } = usePolling<TasksSnapshot | null>(
    fetcher,
    interval,
    Boolean(instanceId),
  )
  const tasks: SubagentTask[] = data?.tasks ?? []
  return {
    tasks,
    activeCount: data?.active_count ?? 0,
    updatedAt: data?.updated_at ?? null,
    error,
    loading,
    refresh,
  }
}