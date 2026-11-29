import { useCallback, useEffect, useRef, useState } from 'react'

export interface PollingState<T> {
  data: T | null
  error: string | null
  loading: boolean
  refresh: () => Promise<void>
}

/**
 * 通用轮询 hook: 按间隔重复调用 fetcher.
 *
 * - fetcher 每次渲染可新建, 内部用 ref 拿最新闭包, 不会重置定时器
 * - 竞态安全: 并发请求中仅最新一次的结果会被接收, 过期响应(慢回包)直接丢弃
 * - enabled=false 时停止轮询并清理定时器
 */
export function usePolling<T>(
  fetcher: () => Promise<T>,
  interval = 5_000,
  enabled = true,
): PollingState<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const fetcherRef = useRef(fetcher)
  fetcherRef.current = fetcher
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const stop = useCallback(() => {
    if (timerRef.current !== null) {
      clearInterval(timerRef.current)
      timerRef.current = null
    }
  }, [])

  const seqRef = useRef(0)
  const inFlightRef = useRef(false)
  const refresh = useCallback(async () => {
    // 上一次请求未结束就跳过本轮: 慢接口下每 2-3s 重叠发起会让所有响应都过期,
    // loading 永远为 true (页面卡在加载态), 也会把公网带宽打满。
    if (inFlightRef.current) return
    inFlightRef.current = true
    const mySeq = ++seqRef.current
    setLoading(true)
    try {
      const next = await fetcherRef.current()
      if (mySeq !== seqRef.current) return // 过期响应 → 丢弃
      setData(next)
      setError(null)
    } catch (err) {
      if (mySeq !== seqRef.current) return
      setError(err instanceof Error ? err.message : '加载失败')
    } finally {
      inFlightRef.current = false
      if (mySeq === seqRef.current) setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!enabled) {
      stop()
      return
    }
    // 页面切后台 (隐藏标签) 暂停轮询, 回到前台补拉一次: 省资源也省后端读锁
    const tick = () => {
      if (typeof document !== 'undefined' && document.hidden) return
      void refresh()
    }
    void refresh()
    timerRef.current = setInterval(tick, interval)
    const onVisibility = () => {
      if (!document.hidden) void refresh()
    }
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      stop()
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [enabled, interval, refresh, stop])

  return { data, error, loading, refresh }
}