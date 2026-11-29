import { useEffect, useRef } from 'react'

import { requirementApi } from '@/api/requirements'
import { usePolling } from '@/hooks/usePolling'
import type { RequirementListParams } from '@/types'

function filterKey(params: RequirementListParams): string {
  return `${params.q ?? ''}|${params.status ?? ''}|${params.page ?? 1}|${params.page_size ?? 100}`
}

/** 需求列表轮询 (默认 5s); 筛选变化立即刷新一次. */
export function useRequirements(params: RequirementListParams, interval = 5_000) {
  const { data, error, loading, refresh } = usePolling(
    () => requirementApi.list(params),
    interval,
  )
  const key = filterKey(params)
  const prevKey = useRef('')
  const skipFirst = useRef(true)

  useEffect(() => {
    if (skipFirst.current) {
      skipFirst.current = false
      prevKey.current = key
      return
    }
    if (key === prevKey.current) return
    prevKey.current = key
    void refresh()
  }, [key, refresh])

  return {
    items: data?.items ?? [],
    total: data?.total ?? 0,
    loading,
    error,
    refresh,
  }
}
