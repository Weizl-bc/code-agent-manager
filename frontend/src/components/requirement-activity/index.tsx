import { Empty, Tag, Timeline, Typography } from 'antd'
import { HistoryOutlined } from '@ant-design/icons'

import { requirementApi } from '@/api/requirements'
import { usePolling } from '@/hooks/usePolling'
import type { RequirementEvent } from '@/types'
import { formatTime } from '@/utils/format'
import { REQUIREMENT_EVENT_LABEL } from '@/utils/requirement'

function describe(event: RequirementEvent): string {
  const parts: string[] = []
  if (event.child_name) parts.push(String(event.child_name))
  if (event.worker_role) parts.push(`[${event.worker_role}]`)
  if (event.task_status) parts.push(`任务: ${event.task_status}`)
  if (event.outcome) parts.push(`结果: ${event.outcome}`)
  if (event.error) parts.push(String(event.error))
  if (event.preview) parts.push(String(event.preview))
  if (event.note) parts.push(String(event.note))
  if (event.chars) parts.push(`${event.chars} 字符`)
  return parts.join(' · ')
}

export default function RequirementActivity({ requirementId }: { requirementId: string }) {
  const { data, error, loading } = usePolling(
    () => requirementApi.events(requirementId, 0, 300),
    5_000,
    Boolean(requirementId),
  )
  const events = [...(data ?? [])].reverse()

  if (error) {
    return <div className="req-activity-error">{error}</div>
  }
  if (!loading && events.length === 0) {
    return (
      <Empty
        image={<HistoryOutlined style={{ fontSize: 40, color: '#bfbfbf' }} />}
        description="暂无需求动态"
      />
    )
  }

  return (
    <Timeline
      className="req-activity"
      items={events.map((event) => {
        const detail = describe(event)
        const tone =
          event.type.includes('failed') || event.type.includes('crashed')
            ? 'red'
            : event.type.includes('completed') || event.type.includes('done')
              ? 'green'
              : 'blue'
        return {
          key: event.seq,
          color: tone,
          children: (
            <div className="req-event">
              <div className="req-event-head">
                <Tag bordered={false} color={tone}>
                  {REQUIREMENT_EVENT_LABEL[event.type] ?? event.type}
                </Tag>
                <Typography.Text type="secondary" className="req-event-time">
                  #{event.seq} · {formatTime(event.created_at)}
                </Typography.Text>
              </div>
              {detail && (
                <Typography.Text type="secondary" className="req-event-detail">
                  {detail}
                </Typography.Text>
              )}
            </div>
          ),
        }
      })}
    />
  )
}
