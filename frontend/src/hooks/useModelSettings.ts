import { useEffect, useState } from 'react'

import { settingsApi } from '@/api/settings'
import type { ModelSettings } from '@/types'

/**
 * 系统模型配置 hook: 维护【可用模型清单 + 默认模型】这一单一事实来源。
 * 由系统设置页负责编辑, 实例创建弹窗与详情页读取 — 挂载即自动拉取
 * (调用方拿到 settings 前为 null, 消费端需自行处理空态; 全局刷新会 remount 重拉)。
 */
export function useModelSettings() {
  const [settings, setSettings] = useState<ModelSettings | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await settingsApi.getModelSettings()
      setSettings(data)
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载模型设置失败')
    } finally {
      setLoading(false)
    }
  }

  /** 保存并同步本地状态; 失败时向上抛出由调用方提示 */
  const save = async (
    values: Pick<ModelSettings, 'available_models' | 'default_model' | 'model_pricing'>,
  ) => {
    setSaving(true)
    try {
      const data = await settingsApi.updateModelSettings(values)
      setSettings(data)
    } finally {
      setSaving(false)
    }
  }

  // 挂载即拉取: 消费端 (创建弹窗/详情页) 只读不拉, 避免各页面漏调造成空清单。
  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return { settings, loading, saving, error, load, save }
}