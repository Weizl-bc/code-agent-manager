import { useCallback, useEffect, useRef } from 'react'

import { instanceApi } from '@/api/instances'
import { usePolling } from '@/hooks/usePolling'
import { useInstanceStore } from '@/store/instanceStore'
import type { InstanceListParams } from '@/types'

/** 筛选键: 只取影响"列表内容"的键, 不含 page/page_size (窗口变化由 loadMore 处理) */
function filterKey(f: InstanceListParams): string {
  return `${f.q ?? ''}|${f.status ?? ''}`
}

/**
 * 实例列表实时视图: 每 5s 按当前 filters 的"渐进加载窗口"轮询最新列表并写入共享 store,
 * 供列表页展示与增删操作统一刷新 (增删也按当前筛选刷新).
 *
 * - q/status 筛选变化时立即拉取一次, 并重置加载窗口 (useInstanceStore.setFilters)
 * - loadMore 扩大窗口后自行 fetch, 这里收到 page_size 变化时不重复拉取
 */
export function useInstances(interval = 5_000) {
  const setListPage = useInstanceStore((s) => s.setListPage)
  const instances = useInstanceStore((s) => s.instances)
  const total = useInstanceStore((s) => s.total)
  const hasMore = useInstanceStore((s) => s.hasMore)
  const filters = useInstanceStore((s) => s.filters)
  const setFilters = useInstanceStore((s) => s.setFilters)
  const loadMore = useInstanceStore((s) => s.loadMore)

  // 每次请求时读取 store 中最新筛选: loadMore 扩大窗口后, 轮询立即跟进最新窗口,
  // 不会被旧闭包里较小的 page_size 覆盖回去 (竞态窗口极窄且下个周期自愈)
  const list = useCallback(() => {
    const f = useInstanceStore.getState().filters
    return instanceApi.list(f)
  }, [])
  const { data, error, loading, refresh } = usePolling(list, interval)

  // 筛选键 (q/status) 变化 → 立即刷新 (首次挂载由 usePolling 负责, 跳过).
  // 仅 page_size/窗口变化时保持不变, 由 loadMore 自行拉取, 避免重复请求.
  const skipFirst = useRef(true)
  const prevKey = useRef('')
  useEffect(() => {
    if (skipFirst.current) {
      skipFirst.current = false
      prevKey.current = filterKey(filters)
      return
    }
    const next = filterKey(filters)
    if (next === prevKey.current) return
    prevKey.current = next
    void refresh()
  }, [filters, refresh])

  // 轮询/刷新结果 → 写入共享 store (items + total, 推导 hasMore)
  useEffect(() => {
    if (data) setListPage(data)
  }, [data, setListPage])

  return { instances, total, hasMore, loading, error, refresh, loadMore, setFilters }
}