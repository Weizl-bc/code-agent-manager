import { useEffect } from 'react'

import { instanceApi } from '@/api/instances'
import { messageApi } from '@/api/messages'
import { skillTestApi } from '@/api/skillTests'
import { usePolling } from '@/hooks/usePolling'
import type { ChatMessage, SkillTest, TokenUsage } from '@/types'

const TERMINAL = new Set(['succeeded', 'failed', 'timeout', 'stopped'])

/** skill 测试详情: 轮询轻量运行记录 + 实例对话消息 (复用 MessageLog 渲染各环节输入输出). */
export function useSkillTestDetail(id: string, interval = 2_500) {
  // 轮询只取轻量视图 (不含 params/rendered_prompt/脚本输出), 避免公网 MB 级响应超时
  const runState = usePolling(() => skillTestApi.get(id, true), interval, Boolean(id))
  const run: SkillTest | null = runState.data
  const instanceId = run?.instance_id ?? null
  const active = run ? !TERMINAL.has(run.status) : true

  const msgState = usePolling(
    () => messageApi.list(instanceId as string, 0, undefined, 200),
    interval,
    Boolean(instanceId) && active,
  )

  // 运行中轮询实例快照: 拿实时 token 用量与累计费用 (run 记录的费用只在终态落账)
  const instState = usePolling(
    () => instanceApi.get(instanceId as string),
    interval,
    Boolean(instanceId) && active,
  )
  const inst = instState.data

  // 运行刚落到终态时补拉一次消息: 终态前的最后一次轮询可能还没拿到最终答案
  const status = run?.status
  useEffect(() => {
    if (status && TERMINAL.has(status) && instanceId) void msgState.refresh()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, instanceId])

  return {
    run,
    messages: (msgState.data ?? []) as ChatMessage[],
    loading: runState.loading,
    error: runState.error,
    refresh: runState.refresh,
    refreshMessages: msgState.refresh,
    liveUsage: (inst?.last_usage ?? null) as TokenUsage | null,
    liveCost: inst?.total_cost_usd ?? null,
    liveTurns: inst?.num_turns ?? null,
  }
}