import { useCallback } from 'react'

import { compactionApi } from '@/api/compactions'
import { usePolling } from '@/hooks/usePolling'
import type { CompactionRecord, CompactionsSnapshot } from '@/types'

/**
 * 上下文压缩历史轮询 (实例详情页); instanceId 为空时不启用.
 * 10s 比状态轮询慢一档: 压缩本身是低频事件, 列表里可能带大段摘要正文。
 */
export function useCompactions(instanceId?: string, interval = 10_000) {
  const fetcher = useCallback(
    () => (instanceId ? compactionApi.list(instanceId) : Promise.resolve(null)),
    [instanceId],
  )
  const { data, error, loading, refresh } = usePolling<CompactionsSnapshot | null>(
    fetcher,
    interval,
    Boolean(instanceId),
  )
  const items: CompactionRecord[] = data?.items ?? []
  return {
    items,
    count: data?.count ?? 0,
    compacting: data?.compacting ?? false,
    startedAt: data?.compaction_started_at ?? null,
    error,
    loading,
    refresh,
  }
}
