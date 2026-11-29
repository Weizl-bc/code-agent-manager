import { useCallback } from 'react'

import { approvalApi } from '@/api/approvals'
import { usePolling } from '@/hooks/usePolling'
import type { ApprovalRecord } from '@/types'

/** 实例挂起审批轮询 (实例详情页); instanceId 为空时不启用 */
export function useApprovals(instanceId?: string, interval = 5_000) {
  const fetcher = useCallback(
    () => (instanceId ? approvalApi.list(instanceId) : Promise.resolve([])),
    [instanceId],
  )
  const { data, error, loading, refresh } = usePolling<ApprovalRecord[]>(
    fetcher,
    interval,
    Boolean(instanceId),
  )
  return { approvals: data ?? [], error, loading, refresh }
}