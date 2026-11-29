import { useCallback, useEffect, useRef, useState } from 'react'

import { contextApi } from '@/api/context'
import type { ContextDetail, ContextUsage } from '@/types'

/**
 * 上下文用量查询 (实例详情页).
 *
 * 与其它轮询 hook 不同: 每次查询都会向 CLI 发一条控制请求, 因此不做定时轮询,
 * 只在 enabled 打开 (Tab 激活) / detail 变化时拉一次, 其余交给手动 refresh。
 * 实例停止调用方应传 enabled=false, 避免对死进程发请求。
 */
export function useContextUsage(
  instanceId: string | undefined,
  enabled = true,
  detail: ContextDetail = 'summary',
) {
  const [data, setData] = useState<ContextUsage | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const seqRef = useRef(0)

  // 换实例: 丢弃旧快照并让在途响应失效, 避免闪现上一个实例的占用
  useEffect(() => {
    seqRef.current += 1
    setData(null)
    setLoading(false)
    setError(null)
  }, [instanceId])

  const refresh = useCallback(async () => {
    if (!instanceId || !enabled) return
    const seq = ++seqRef.current
    setLoading(true)
    try {
      const next = await contextApi.get(instanceId, detail)
      if (seq !== seqRef.current) return
      setData(next)
      setError(null)
    } catch (err) {
      if (seq !== seqRef.current) return
      setError(err instanceof Error ? err.message : '获取上下文用量失败')
    } finally {
      if (seq === seqRef.current) setLoading(false)
    }
  }, [instanceId, enabled, detail])

  useEffect(() => {
    if (!enabled || !instanceId) return
    void refresh()
  }, [enabled, instanceId, detail, refresh])

  return { data, loading, error, refresh }
}
