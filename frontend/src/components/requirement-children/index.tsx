import { Alert, App, Button, Popconfirm, Space, Tag, Tooltip, Typography } from 'antd'
import {
  DeleteOutlined,
  FolderOpenOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  RobotOutlined,
  StopOutlined,
} from '@ant-design/icons'

import { instanceApi } from '@/api/instances'
import StatusBadge from '@/components/status-badge'
import { openInstanceTab } from '@/store/appTabs'
import type { Instance, Requirement } from '@/types'
import { formatCost, formatTime } from '@/utils/format'
import { WORKER_TASK_COLOR, WORKER_TASK_LABEL } from '@/utils/requirement'

interface Props {
  requirement: Requirement
  children: Instance[]
  /** 工作区准备中/失败时禁止创建子实例 */
  disabled?: boolean
  onChanged: () => Promise<void> | void
  onCreate: () => void
}

export default function RequirementChildren({
  requirement,
  children,
  disabled = false,
  onChanged,
  onCreate,
}: Props) {
  const { message } = App.useApp()

  const run = async (action: () => Promise<unknown>, success: string) => {
    try {
      await action()
      message.success(success)
      await onChanged()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '操作失败')
    }
  }

  if (children.length === 0) {
    return (
      <div className="app-empty req-children-empty">
        <span className="app-empty-icon">
          <RobotOutlined />
        </span>
        <div className="app-empty-title">还没有子实例</div>
        <div className="app-empty-desc">
          为前端、后端、测试等角色分别创建子实例；每个子实例必须使用独立目录或仓库。
        </div>
        <Button
          type="primary"
          icon={<PlusOutlined />}
          disabled={disabled}
          onClick={onCreate}
        >
          创建子实例
        </Button>
      </div>
    )
  }

  return (
    <div className="req-children">
      <div className="req-children-head">
        <Typography.Text type="secondary">
          共 {children.length} 个子实例 · 上限 {requirement.max_children}
          {disabled ? ' · 工作区准备中' : ''}
        </Typography.Text>
        <Button
          type="primary"
          icon={<PlusOutlined />}
          disabled={disabled}
          onClick={onCreate}
        >
          创建子实例
        </Button>
      </div>
      {children.length > 1 && (
        <Alert
          type="info"
          showIcon
          className="req-children-tip"
          title="同一需求内的活动子实例不能共用同一仓库根目录"
          description="请为每个子实例准备独立目录；并行修改同一仓库会在 v1 被后端拦截。"
        />
      )}
      <div className="req-children-grid">
        {children.map((child) => {
          const active = child.status !== 'stopped' && child.status !== 'crashed'
          const taskStatus = child.task_status ?? 'none'
          return (
            <article key={child.id} className="req-child-card">
              <div className="req-child-head">
                <span className={`instance-avatar tone-${active ? 'blue' : 'slate'}`}>
                  <RobotOutlined />
                </span>
                <div className="req-child-identity">
                  <button
                    type="button"
                    className="req-child-name"
                    onClick={() => openInstanceTab(child.id, child.name)}
                    title={child.name}
                  >
                    {child.name}
                  </button>
                  <Space size={4} wrap>
                    <Tag color="blue">{child.worker_role || 'worker'}</Tag>
                    <Tag color={WORKER_TASK_COLOR[taskStatus]}>
                      {WORKER_TASK_LABEL[taskStatus]}
                    </Tag>
                    <StatusBadge status={child.status} />
                  </Space>
                </div>
              </div>

              <div className="instance-card-path" title={child.project_path}>
                <FolderOpenOutlined />
                <span>{child.project_path}</span>
              </div>

              {child.task_brief && (
                <Tooltip title={child.task_brief}>
                  <Typography.Paragraph
                    className="req-child-brief"
                    ellipsis={{ rows: 2 }}
                  >
                    {child.task_brief}
                  </Typography.Paragraph>
                </Tooltip>
              )}

              <div className="req-child-meta">
                <span>{formatCost(child.total_cost_usd)}</span>
                <span>{child.pending_approvals.length} 条待审批</span>
                <span>{formatTime(child.last_active_at)}</span>
              </div>

              <div className="req-child-actions">
                <Button
                  size="small"
                  type="text"
                  onClick={() => openInstanceTab(child.id, child.name)}
                >
                  打开
                </Button>
                {!active && (
                  <Button
                    size="small"
                    type="text"
                    icon={<PlayCircleOutlined />}
                    onClick={() => run(() => instanceApi.restart(child.id), '已发起启动')}
                  >
                    启动
                  </Button>
                )}
                {active && (
                  <Button
                    size="small"
                    type="text"
                    danger
                    icon={<StopOutlined />}
                    onClick={() => run(() => instanceApi.terminate(child.id), '已停止子实例')}
                  >
                    停止
                  </Button>
                )}
                <Popconfirm
                  title="彻底删除该子实例？"
                  description="将清除进程、记录与历史，不可恢复。"
                  okText="删除"
                  okButtonProps={{ danger: true }}
                  cancelText="取消"
                  onConfirm={() =>
                    run(() => instanceApi.purge(child.id), '已删除子实例')
                  }
                >
                  <Button size="small" type="text" danger icon={<DeleteOutlined />} />
                </Popconfirm>
              </div>
            </article>
          )
        })}
      </div>
    </div>
  )
}
