import { useCallback, useEffect, useState } from 'react'

import { settingsApi } from '@/api/settings'
import type { SkillSummary } from '@/types'

/**
 * skill 库列表 hook: 维护库里可挂载的 skill/command 清单 (不含正文, 详情按需拉)。
 *
 * 库是全局资源 (系统设置页编辑, 创建弹窗/挂载弹窗读), 故不做缓存共享 ——
 * 各处按需挂载拉取, 写操作后调 reload() 收敛。列表项不含正文, 拉取很轻。
 */
export function useSkillLibrary() {
  const [items, setItems] = useState<SkillSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const reload = useCallback(async () => {
    setLoading(true)
    try {
      const data = await settingsApi.listSkills()
      setItems(data.items)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : '技能库加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  return { items, loading, error, reload }
}