import { skillIterationApi } from '@/api/skillIterations'
import { usePolling } from '@/hooks/usePolling'

/** 迭代详情轮询 (版本/测试集/批次一次 round-trip). */
export function useIterationDetail(id: string, interval = 4_000) {
  const state = usePolling(() => skillIterationApi.get(id), interval, Boolean(id))
  return {
    detail: state.data,
    loading: state.loading,
    error: state.error,
    refresh: state.refresh,
  }
}