import { Button, Popconfirm, Tag, Tooltip } from 'antd'
import {
  BranchesOutlined,
  DeleteOutlined,
  FolderOpenOutlined,
  PlayCircleOutlined,
  RobotOutlined,
  StopOutlined,
  WarningOutlined,
} from '@ant-design/icons'
import { useState } from 'react'

import StatusBadge from '@/components/status-badge'
import { openInstanceTab } from '@/store/appTabs'
import type { Instance, InstanceStatus } from '@/types'
import { formatCost, formatTime, formatTokens } from '@/utils/format'

interface Props {
  instance: Instance
  onStart: (id: string) => Promise<void>
  onTerminate: (id: string) => void
  onPurge: (id: string) => void
}

const STATUS_TONE: Record<InstanceStatus, string> = {
  starting: 'blue',
  idle: 'slate',
  running: 'green',
  waiting_approval: 'orange',
  crashed: 'red',
  stopped: 'slate',
}

export default function InstanceCard({ instance, onStart, onTerminate, onPurge }: Props) {
  const approvalCount = instance.pending_approvals.length
  const [starting, setStarting] = useState(false)
  const canStart = instance.status === 'stopped' || instance.status === 'crashed'

  const handleStart = async () => {
    if (starting) return
    setStarting(true)
    try {
      await onStart(instance.id)
    } finally {
      setStarting(false)
    }
  }

  return (
    <article className="instance-card">
      <div className="instance-card-head">
        <span className={`instance-avatar tone-${STATUS_TONE[instance.status] ?? 'slate'}`}>
          <RobotOutlined />
        </span>
        <div className="instance-card-identity">
          <div className="instance-card-name" title={instance.name}>
            {instance.name}
          </div>
          <StatusBadge status={instance.status} />
        </div>
        {approvalCount > 0 && (
          <Tag bordered={false} color="orange" className="instance-approval">
            <WarningOutlined /> 待审批 {approvalCount}
          </Tag>
        )}
      </div>

      <div className="instance-card-path" title={instance.project_path}>
        <FolderOpenOutlined />
        <span>{instance.project_path}</span>
      </div>
      {instance.git_url && (
        <div className="instance-card-git">
          <BranchesOutlined />
          <span className="instance-card-git-url" title={instance.git_url}>
            {instance.git_url}
          </span>
          {instance.git_branch ? (
            <Tag bordered={false} color="blue" className="instance-branch-tag">
              {instance.git_branch}
            </Tag>
          ) : null}
        </div>
      )}

      <div className="instance-metrics">
        <div className="instance-metric">
          <span>累计费用</span>
          <strong>{formatCost(instance.total_cost_usd)}</strong>
        </div>
        <div className="instance-metric">
          <span>消息 / 轮次</span>
          <strong>
            {instance.message_count} · {instance.num_turns}
          </strong>
        </div>
        <div className="instance-metric">
          <span>上下文占用</span>
          <strong>
            {instance.last_usage ? formatTokens(instance.last_usage.context_tokens) : '—'}
          </strong>
        </div>
        <div className="instance-metric">
          <span>上次活跃</span>
          <strong className="is-time">{formatTime(instance.last_active_at)}</strong>
        </div>
      </div>

      <div className="instance-card-foot">
        <span className="instance-perm">
          权限
          <Tag bordered={false}>{instance.permission_mode}</Tag>
        </span>
        <div className="instance-card-actions">
          {canStart && (
            <Button
              size="small"
              icon={<PlayCircleOutlined />}
              loading={starting}
              onClick={() => void handleStart()}
            >
              启动
            </Button>
          )}
          <Button
            size="small"
            type="primary"
            onClick={() => openInstanceTab(instance.id, instance.name)}
          >
            详情
          </Button>
          <Popconfirm
            title="确认终止该实例？"
            description="终止后会话进程将被结束"
            okText="终止"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() => onTerminate(instance.id)}
          >
            <Tooltip title="终止实例">
              <Button
                size="small"
                type="text"
                aria-label="终止实例"
                icon={<StopOutlined />}
              />
            </Tooltip>
          </Popconfirm>
          <Popconfirm
            title="确认彻底删除该实例？"
            description="此操作不可恢复：将清除记录、事件/任务/审批历史与插件目录"
            okText="删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() => onPurge(instance.id)}
          >
            <Tooltip title="彻底删除">
              <Button
                size="small"
                type="text"
                danger
                aria-label="彻底删除"
                icon={<DeleteOutlined />}
              />
            </Tooltip>
          </Popconfirm>
        </div>
      </div>
    </article>
  )
}
