import { Alert, Empty, Space, Spin, Tag, Timeline, Typography } from 'antd'
import { useEffect, useState } from 'react'

import { skillTestApi } from '@/api/skillTests'
import CodeBlock from '@/components/code-block'
import MarkdownContent from '@/components/markdown-content'
import type { SkillTestTrace, SkillTestTraceStage } from '@/types'
import { formatCost, formatDuration, formatTime, formatTokens } from '@/utils/format'

const KIND_META: Record<string, { label: string; color: string }> = {
  init: { label: '初始化', color: 'gray' },
  user_message: { label: '任务下发', color: 'blue' },
  assistant_text: { label: '模型输出', color: 'blue' },
  tool_call: { label: '工具调用', color: 'green' },
  result: { label: '结果', color: 'green' },
  compaction: { label: '上下文压缩', color: 'orange' },
  compaction_summary: { label: '压缩摘要', color: 'gold' },
  subtask: { label: '子任务', color: 'geekblue' },
}

function stageColor(s: SkillTestTraceStage): string {
  if (s.kind === 'tool_call') return s.is_error ? 'red' : 'green'
  if (s.kind === 'result') return s.subtype === 'success' ? 'green' : 'red'
  if (s.kind === 'subtask') {
    if (s.status === 'completed') return 'green'
    if (s.status === 'running' || s.status === 'pending') return 'blue'
    return 'red'
  }
  return KIND_META[s.kind]?.color ?? 'gray'
}

function toolInputCode(s: SkillTestTraceStage): { code: string; language: string } {
  const input = s.input ?? {}
  if (s.tool === 'Bash' && typeof input.command === 'string') {
    return { code: input.command, language: 'bash' }
  }
  return { code: JSON.stringify(input, null, 2), language: 'json' }
}

function StageBody({ s }: { s: SkillTestTraceStage }) {
  if (s.kind === 'init') {
    const skills = s.skills ?? []
    return (
      <Space direction="vertical" size={4} style={{ width: '100%' }}>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>加载 {skills.length} 个 skill</Typography.Text>
        <Space size={[4, 4]} wrap>
          {skills.map((sk) => <Tag key={sk}>{sk}</Tag>)}
        </Space>
      </Space>
    )
  }
  if (s.kind === 'user_message') {
    return <CodeBlock code={s.text ?? ''} language="text" label="任务 prompt" />
  }
  if (s.kind === 'assistant_text') {
    return <MarkdownContent content={s.text ?? ''} />
  }
  if (s.kind === 'result') {
    return (
      <Space size={8} wrap>
        <Tag color={s.subtype === 'success' ? 'success' : 'error'}>{s.subtype ?? 'result'}</Tag>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          费用 {formatCost(s.cost_usd)} · {s.num_turns ?? 0} 轮
          {s.duration_ms ? ` · ${formatDuration(s.duration_ms)}` : ''}
        </Typography.Text>
      </Space>
    )
  }
  if (s.kind === 'compaction') {
    return (
      <Space size={8} wrap>
        <Tag color="orange">{s.trigger === 'manual' ? '手动压缩' : s.trigger === 'auto' ? '自动压缩' : '上下文压缩'}</Tag>
        {s.precomputed && <Tag color="purple">预计算摘要</Tag>}
        {(s.pre_tokens != null || s.post_tokens != null) && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            Token {s.pre_tokens == null ? '?' : formatTokens(s.pre_tokens)} → {s.post_tokens == null ? '?' : formatTokens(s.post_tokens)}
          </Typography.Text>
        )}
        {s.dropped_tokens != null && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>累计丢弃 {formatTokens(s.dropped_tokens)}</Typography.Text>
        )}
        {s.duration_ms != null && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>耗时 {formatDuration(s.duration_ms)}</Typography.Text>
        )}
        {s.messages_summarized != null && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>摘要 {s.messages_summarized} 条消息</Typography.Text>
        )}
      </Space>
    )
  }
  if (s.kind === 'compaction_summary') {
    const text = s.text ?? ''
    return (
      <details>
        <summary style={{ cursor: 'pointer', fontSize: 12, color: 'var(--t-dim)' }}>
          压缩摘要{s.repeats ? '（重复帧）' : ''} · {text.length} 字
        </summary>
        <div style={{ marginTop: 8, maxHeight: 360, overflow: 'auto', border: '1px solid var(--t-border)', borderRadius: 6, padding: '8px 12px' }}>
          <MarkdownContent content={text} />
        </div>
      </details>
    )
  }
  if (s.kind === 'subtask') {
    const status = s.status ?? 'running'
    const color = status === 'completed' ? 'success' : status === 'running' || status === 'pending' ? 'processing' : 'error'
    return (
      <Space direction="vertical" size={4} style={{ width: '100%' }}>
        <Space size={6} wrap>
          <Tag color={color}>{status}</Tag>
          {s.subagent_type && <Tag color="geekblue">{s.subagent_type}</Tag>}
          {s.current_tool && <Tag>工具: {s.current_tool}</Tag>}
          {s.event_count != null && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>{s.event_count} 个事件</Typography.Text>
          )}
        </Space>
        {s.description && <Typography.Text style={{ fontSize: 13 }}>{s.description}</Typography.Text>}
        <Space size={10} wrap>
          {s.total_tokens != null && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>Token {formatTokens(s.total_tokens)}</Typography.Text>
          )}
          {s.duration_ms != null && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>{formatDuration(s.duration_ms)}</Typography.Text>
          )}
          {s.tool_uses != null && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>{s.tool_uses} 次工具调用</Typography.Text>
          )}
        </Space>
        {s.summary && (
          <Typography.Text type="secondary" style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>{s.summary}</Typography.Text>
        )}
        {s.error && <Typography.Text type="danger" style={{ fontSize: 12 }}>{s.error}</Typography.Text>}
      </Space>
    )
  }
  // tool_call
  const input = toolInputCode(s)
  return (
    <Space direction="vertical" size={6} style={{ width: '100%' }}>
      <Space size={6} wrap>
        <Tag color="purple">{s.tool ?? 'tool'}</Tag>
        {s.is_error != null && <Tag color={s.is_error ? 'error' : 'success'}>{s.is_error ? '错误' : '正常'}</Tag>}
      </Space>
      <CodeBlock code={input.code} language={input.language} label={`${s.tool ?? 'tool'} · 输入`} />
      {s.output != null && s.output !== '' && (
        <CodeBlock code={s.output} language="text" label={`${s.tool ?? 'tool'} · 输出`} />
      )}
    </Space>
  )
}

/** 执行过程时间线: 复用 /api/skill-tests/{id}/trace, 按阶段展示输入→输出. */
export default function TraceViewer({ runId }: { runId: string }) {
  const [trace, setTrace] = useState<SkillTestTrace | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    skillTestApi
      .trace(runId)
      .then((t) => { if (!cancelled) { setTrace(t); setError(null) } })
      .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : '加载失败') })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [runId])

  if (loading) return <div style={{ display: 'grid', placeItems: 'center', padding: 40 }}><Spin tip="加载执行过程…" /></div>
  if (error) return <Alert type="error" showIcon message="执行过程加载失败" description={error} />
  const stages = trace?.stages ?? []
  if (stages.length === 0) return <Empty description="暂无执行记录" />

  return (
    <Timeline
      items={stages.map((s, i) => ({
        key: i,
        color: stageColor(s),
        children: (
          <Space direction="vertical" size={4} style={{ width: '100%' }}>
            <Space size={8} wrap>
              <Typography.Text strong style={{ fontSize: 13 }}>{KIND_META[s.kind]?.label ?? s.kind}</Typography.Text>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>#{s.seq ?? i}</Typography.Text>
              {s.created_at && <Typography.Text type="secondary" style={{ fontSize: 12 }}>{formatTime(s.created_at)}</Typography.Text>}
            </Space>
            <StageBody s={s} />
          </Space>
        ),
      }))}
    />
  )
}