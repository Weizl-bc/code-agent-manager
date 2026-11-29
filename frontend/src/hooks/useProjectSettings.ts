import { useCallback, useEffect, useState } from 'react'

import { settingsApi } from '@/api/settings'
import type { ProjectConfig } from '@/types'

/** 项目配置列表: 全局资源, 页面与创建弹窗各自按需拉取. */
export function useProjectSettings() {
  const [items, setItems] = useState<ProjectConfig[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const reload = useCallback(async () => {
    setLoading(true)
    try {
      const data = await settingsApi.listProjects()
      setItems(data.projects)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : '项目配置加载失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void reload()
  }, [reload])

  return { items, loading, error, reload }
}
