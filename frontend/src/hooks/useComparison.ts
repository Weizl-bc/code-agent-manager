import { useCallback, useEffect, useState } from 'react'

import { skillIterationApi } from '@/api/skillIterations'
import type { SkillIterationComparison } from '@/types'

/** 版本对比: 一次性加载 + 手动刷新 (选择测试集/基准/对比版本变化时重拉). */
export function useComparison(
  id: string,
  setId: string | undefined,
  base: string | undefined,
  target: string | undefined,
) {
  const [data, setData] = useState<SkillIterationComparison | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!id || !setId) {
      setData(null)
      return
    }
    setLoading(true)
    try {
      const d = await skillIterationApi.comparison(id, {
        test_set_id: setId,
        base_version_id: base,
        target_version_id: target,
      })
      setData(d)
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载失败')
    } finally {
      setLoading(false)
    }
  }, [id, setId, base, target])

  useEffect(() => {
    void load()
  }, [load])

  return { data, loading, error, reload: load }
}