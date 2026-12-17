import { Alert, Empty, List, Space, Tag, Tooltip, Typography } from 'antd'
import {
  CheckCircleOutlined,
  ClockCircleOutlined,
  CloseCircleOutlined,
  MinusCircleOutlined,
  StopOutlined,
  SyncOutlined,
} from '@ant-design/icons'
import type { ReactNode } from 'react'

import type { SubagentTask, SubagentTaskStatus } from '@/types'
import { formatTime } from '@/utils/format'

interface StatusMeta {
  color: string
  text: string
  icon: ReactNode
}

/** 任务状态 → 展示 (running/pending 为活跃; 其余终态; 未知状态回退 running 展示) */
const TASK_STATUS_META: Record<SubagentTaskStatus, StatusMeta> = {
  running: { color: 'blue', text: '运行中', icon: <SyncOutlined spin /> },
  pending: { color: 'cyan', text: '排队中', icon: <ClockCircleOutlined /> },
  completed: { color: 'green', text: '已完成', icon: <CheckCircleOutlined /> },
  failed: { color: 'red', text: '失败', icon: <CloseCircleOutlined /> },
  killed: { color: 'red', text: '已终止', icon: <StopOutlined /> },
  refused: { color: 'orange', text: '已拒绝', icon: <StopOutlined /> },
  cancelled: { color: 'orange', text: '已取消', icon: <StopOutlined /> },
  skipped: { color: 'default', text: '已跳过', icon: <MinusCircleOutlined /> },
}

const ACTIVE_TASK_STATUSES: SubagentTaskStatus[] = ['running', 'pending']

/** 耗时 ms → 人类可读 (组件内, 避免跨工具模块回流) */
function formatDuration(ms?: number | null): string {
  if (ms === null || ms === undefined) return ''
  if (ms < 1_000) return `${ms} ms`
  if (ms < 60_000) return `${(ms / 1_000).toFixed(1)} s`
  const m = Math.floor(ms / 60_000)
  const s = Math.round((ms % 60_000) / 1_000)
  return `${m} 分 ${s} 秒`
}

/** 数字紧凑化 (k/M) */
function formatCount(n?: number | null): string {
  if (n === null || n === undefined) return ''
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`
  return String(n)
}

function TaskRow({ task }: { task: SubagentTask }) {
  const depth = Math.min(typeof task.spawn_depth === 'number' ? task.spawn_depth : 0, 8)
  const meta = TASK_STATUS_META[task.status] ?? TASK_STATUS_META.running
  const active = ACTIVE_TASK_STATUSES.includes(task.status)
  const title =
    task.description || (task.subagent_type ? `子任务 ${task.subagent_type}` : task.task_id)

  return (
    <List.Item style={{ paddingBlock: 8, paddingLeft: depth * 20, paddingRight: 0 }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 2, width: '100%' }}>
        <Space
          size={8}
          wrap
          style={{ width: '100%', justifyContent: 'space-between', rowGap: 4 }}
        >
          <Space size={8} wrap>
            {task.subagent_type && <Tag color="geekblue">{task.subagent_type}</Tag>}
            <Typography.Text style={{ fontSize: 12, fontWeight: 600 }}>
              {title}
            </Typography.Text>
            <Tag color={meta.color} icon={meta.icon}>
              {meta.text}
            </Tag>
          </Space>
          <Space size={12} wrap>
            {task.duration_ms !== null && task.duration_ms !== undefined && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {formatDuration(task.duration_ms)}
              </Typography.Text>
            )}
            {task.total_tokens !== null && task.total_tokens !== undefined && (
              <Tooltip title={`累计 ${task.total_tokens.toLocaleString()} tokens`}>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {formatCount(task.total_tokens)} tok
                </Typography.Text>
              </Tooltip>
            )}
            {task.tool_uses !== null && task.tool_uses !== undefined && (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {task.tool_uses} 次工具
              </Typography.Text>
            )}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {formatTime(task.started_at)}
            </Typography.Text>
          </Space>
        </Space>

        {active && task.current_tool ? (
          <Space size={6} style={{ alignItems: 'center' }}>
            <SyncOutlined style={{ color: 'var(--t-blue)', fontSize: 11 }} />
            <Typography.Text code style={{ fontSize: 12 }}>
              {task.current_tool}
            </Typography.Text>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              执行中…
            </Typography.Text>
          </Space>
        ) : null}

        {task.description ? (
          <Typography.Text
            type="secondary"
            style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}
          >
            {task.description}
          </Typography.Text>
        ) : null}

        {!active &&
        task.summary !== null &&
        task.summary !== undefined &&
        task.summary !== '' ? (
          <Typography.Text type="secondary" style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>
            {task.summary}
          </Typography.Text>
        ) : null}

        {task.error ? (
          <Typography.Text type="danger" style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>
            {task.error}
          </Typography.Text>
        ) : null}
      </div>
    </List.Item>
  )
}

interface Props {
  tasks: SubagentTask[]
  loading?: boolean
  error?: string | null
}

/** 子 agent 任务列表: 按 spawn_depth 缩进, 展示状态/当前工具/耗时/用量; 活跃任务用蓝色 tag 突出 */
export default function SubagentStrip({ tasks, loading, error }: Props) {
  if (error) {
    return <Alert type="error" message={error} showIcon />
  }
  if (tasks.length === 0) {
    return <Empty description={loading ? '加载中…' : '暂无子任务'} style={{ padding: 32 }} />
  }
  return (
    <List
      size="small"
      dataSource={tasks}
      renderItem={(task) => <TaskRow task={task} />}
    />
  )
}