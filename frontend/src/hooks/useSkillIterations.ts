import { skillIterationApi } from '@/api/skillIterations'
import { usePolling } from '@/hooks/usePolling'

/** 迭代任务列表轮询 (默认 5s). */
export function useSkillIterations(interval = 5_000) {
  const state = usePolling(() => skillIterationApi.list(), interval)
  return {
    items: state.data?.items ?? [],
    total: state.data?.total ?? 0,
    loading: state.loading,
    error: state.error,
    refresh: state.refresh,
  }
}