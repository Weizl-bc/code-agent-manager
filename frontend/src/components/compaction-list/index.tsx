import { useState, type ReactNode } from 'react'
import { Alert, Button, Card, Descriptions, Empty, Space, Tag, Typography } from 'antd'
import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  MinusCircleOutlined,
  SyncOutlined,
} from '@ant-design/icons'

import MarkdownContent from '@/components/markdown-content'
import type { CompactionRecord, CompactionStatus } from '@/types'
import { formatTime, formatTokens } from '@/utils/format'

interface Props {
  items: CompactionRecord[]
  /** 全量压缩次数 (items 只是最近 limit 条), 用于序号 */
  count: number
  compacting: boolean
  startedAt: string | null
  loading?: boolean
  error?: string | null
}

const STATUS_META: Record<
  CompactionStatus,
  { color: string; text: string; icon: ReactNode }
> = {
  running: { color: 'processing', text: '压缩中', icon: <SyncOutlined spin /> },
  success: { color: 'success', text: '成功', icon: <CheckCircleOutlined /> },
  failed: { color: 'error', text: '失败', icon: <CloseCircleOutlined /> },
  interrupted: { color: 'default', text: '中断', icon: <MinusCircleOutlined /> },
}

const TRIGGER_TEXT: Record<string, string> = { manual: '手动', auto: '自动' }

function summaryPreview(summary: string): string {
  return summary.replace(/\s+/g, ' ').trim().slice(0, 160)
}

function tokenDelta(r: CompactionRecord): string {
  const before = r.pre_tokens == null ? '?' : formatTokens(r.pre_tokens)
  const after = r.post_tokens == null ? '?' : formatTokens(r.post_tokens)
  return `${before} → ${after}`
}

function tokenOrDash(value: number | null): string {
  return value == null ? '-' : formatTokens(value)
}

function CompactionItem({ record, ordinal }: { record: CompactionRecord; ordinal: number }) {
  const [open, setOpen] = useState(false)
  const meta = STATUS_META[record.status] ?? STATUS_META.interrupted
  const running = record.status === 'running'
  const raw = record.metadata ?? {}

  return (
    <Card
      size="small"
      style={{
        borderColor: running ? 'var(--t-cyan)' : undefined,
        background: running ? 'var(--t-inline-bg)' : undefined,
      }}
    >
      <Space direction="vertical" size={6} style={{ width: '100%' }}>
        <Space size={8} wrap>
          <Tag color={meta.color} icon={meta.icon} style={{ marginInlineEnd: 0 }}>
            {meta.text}
          </Tag>
          <Typography.Text strong>第 {ordinal} 次压缩</Typography.Text>
          {record.trigger && <Tag>触发: {TRIGGER_TEXT[record.trigger] ?? record.trigger}</Tag>}
          {record.precomputed && <Tag color="purple">预计算摘要</Tag>}
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {formatTime(record.started_at)}
          </Typography.Text>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            Token {tokenDelta(record)}
          </Typography.Text>
          {record.dropped_tokens != null && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              丢弃 {formatTokens(record.dropped_tokens)}
            </Typography.Text>
          )}
          {record.duration_ms != null && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              耗时 {(record.duration_ms / 1000).toFixed(1)}s
            </Typography.Text>
          )}
          {!record.summary && !running && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              无摘要正文
            </Typography.Text>
          )}
        </Space>

        {!open && record.summary && (
          <Typography.Text type="secondary" style={{ display: 'block', fontSize: 12 }}>
            {summaryPreview(record.summary)}…
          </Typography.Text>
        )}

        <Button
          type="link"
          size="small"
          style={{ paddingInline: 0, alignSelf: 'flex-start' }}
          onClick={() => setOpen((v) => !v)}
        >
          {open ? '收起详情' : '展开详情'}
        </Button>

        {open && (
          <>
            <Descriptions
              size="small"
              column={{ xs: 1, sm: 2, lg: 3 }}
              items={[
                { key: 'started', label: '开始', children: formatTime(record.started_at) },
                { key: 'completed', label: '结束', children: formatTime(record.completed_at) },
                {
                  key: 'duration',
                  label: '耗时',
                  children: record.duration_ms != null ? `${(record.duration_ms / 1000).toFixed(1)}s` : '-',
                },
                { key: 'pre', label: '压缩前 Token', children: tokenOrDash(record.pre_tokens) },
                { key: 'post', label: '压缩后 Token', children: tokenOrDash(record.post_tokens) },
                {
                  key: 'dropped',
                  label: '累计丢弃 Token',
                  children: tokenOrDash(record.dropped_tokens),
                },
                {
                  key: 'messages',
                  label: '摘要消息数',
                  children: record.messages_summarized ?? '-',
                },
                { key: 'summary_seq', label: '摘要事件 seq', children: record.summary_seq ?? '-' },
                {
                  key: 'repeats',
                  label: '重复摘要',
                  children: record.summary_repeats ? '是' : '否',
                },
              ]}
            />
            {record.error && <Alert type="error" showIcon message={record.error} />}
            {record.summary && (
              <div>
                <Tag color="blue">压缩摘要</Tag>
                <div
                  style={{
                    marginTop: 6,
                    maxHeight: 360,
                    overflow: 'auto',
                    padding: '8px 10px',
                    background: 'var(--t-panel2)',
                    borderRadius: 6,
                  }}
                >
                  <MarkdownContent content={record.summary} />
                </div>
              </div>
            )}
            {Object.keys(raw).length > 0 && (
              <details>
                <summary style={{ cursor: 'pointer', fontSize: 12, color: 'var(--t-muted)' }}>
                  原始事件载荷 (boundary / status / summary)
                </summary>
                <pre
                  style={{
                    maxHeight: 280,
                    overflow: 'auto',
                    fontSize: 11,
                    background: 'var(--t-panel2)',
                    padding: 8,
                    borderRadius: 6,
                  }}
                >
                  {JSON.stringify(raw, null, 2)}
                </pre>
              </details>
            )}
          </>
        )}
      </Space>
    </Card>
  )
}

/** 上下文压缩历史: 逐次展示触发方式/Token 变化/耗时/摘要与原始载荷. */
export default function CompactionList({
  items,
  count,
  compacting,
  startedAt,
  loading,
  error,
}: Props) {
  if (error) return <Alert type="error" showIcon message="加载压缩历史失败" description={error} />
  if (!items.length && !compacting) {
    return <Empty description={loading ? '加载中…' : '暂无上下文压缩记录'} style={{ padding: 32 }} />
  }
  return (
    <Space direction="vertical" size={10} style={{ width: '100%' }}>
      {compacting && (
        <Alert
          type="info"
          showIcon
          icon={<SyncOutlined spin />}
          message="上下文压缩中…"
          description={
            startedAt
              ? `开始于 ${formatTime(startedAt)}, CLI 正在生成摘要并替换历史上下文`
              : 'CLI 正在生成摘要并替换历史上下文'
          }
        />
      )}
      {items.map((record, index) => (
        <CompactionItem
          key={record.id}
          record={record}
          ordinal={Math.max(1, count - index)}
        />
      ))}
    </Space>
  )
}
