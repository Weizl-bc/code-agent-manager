import { skillIterationApi, type IterationRunFilters } from '@/api/skillIterations'
import { usePolling } from '@/hooks/usePolling'

/** 迭代下运行记录轮询 (可按版本/测试集/批次过滤). */
export function useIterationRuns(id: string, filters: IterationRunFilters, interval = 4_000) {
  const state = usePolling(() => skillIterationApi.listRuns(id, filters), interval, Boolean(id))
  return {
    items: state.data?.items ?? [],
    total: state.data?.total ?? 0,
    loading: state.loading,
    error: state.error,
    refresh: state.refresh,
  }
}