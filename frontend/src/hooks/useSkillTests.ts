import { skillTestApi } from '@/api/skillTests'
import { usePolling } from '@/hooks/usePolling'

/** skill 测试列表轮询 (默认 5s). */
export function useSkillTests(interval = 5_000) {
  const state = usePolling(() => skillTestApi.list(), interval)
  return {
    items: state.data?.items ?? [],
    total: state.data?.total ?? 0,
    loading: state.loading,
    error: state.error,
    refresh: state.refresh,
  }
}