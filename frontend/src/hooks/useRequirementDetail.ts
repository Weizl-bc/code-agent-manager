import { requirementApi } from '@/api/requirements'
import { usePolling } from '@/hooks/usePolling'

/** 需求详情轮询 (默认 3s). */
export function useRequirementDetail(id: string, interval = 3_000) {
  return usePolling(() => requirementApi.get(id), interval, Boolean(id))
}
