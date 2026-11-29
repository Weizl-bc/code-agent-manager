import { Progress, Tag, Tooltip } from 'antd'
import {
  ClockCircleOutlined,
  FolderOpenOutlined,
  WarningOutlined,
} from '@ant-design/icons'


import type { Requirement } from '@/types'
import { formatCost, formatTime } from '@/utils/format'
import {
  REQUIREMENT_STATUS_COLOR,
  REQUIREMENT_STATUS_LABEL,
} from '@/utils/requirement'

export default function RequirementCard({
  requirement,
  onOpen,
}: {
  requirement: Requirement
  onOpen: (id: string) => void
}) {
  return (
    <article
      className="instance-card req-card"
      role="button"
      tabIndex={0}
      onClick={() => onOpen(requirement.id)}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') onOpen(requirement.id)
      }}
    >
      <div className="instance-card-head">
        <div className="instance-card-identity">
          <div className="instance-card-name" title={requirement.title}>
            {requirement.title}
          </div>
          <div className="req-card-tags">
            <Tag bordered={false} color={REQUIREMENT_STATUS_COLOR[requirement.status]} className="status-chip">
              {REQUIREMENT_STATUS_LABEL[requirement.status]}
            </Tag>
            {requirement.provisioning && (
              <Tag bordered={false} color="processing" icon={<ClockCircleOutlined spin />}>
                准备工作区
              </Tag>
            )}
            {requirement.provision_error && (
              <Tag bordered={false} color="red" icon={<WarningOutlined />}>
                准备失败
              </Tag>
            )}
            {requirement.needs_resume && (
              <Tag bordered={false} color="orange" icon={<WarningOutlined />}>
                需要恢复
              </Tag>
            )}
            {requirement.pending_approval_count > 0 && (
              <Tag bordered={false} color="orange">
                待审批 {requirement.pending_approval_count}
              </Tag>
            )}
          </div>
        </div>
        {(requirement.worker_roles ?? []).map((role) => (
          <Tag key={role} color="blue">
            {role}
          </Tag>
        ))}
      </div>

      <div className="instance-card-path" title={requirement.workspace_path}>
        <FolderOpenOutlined />
        <span>{requirement.workspace_path}</span>
      </div>

      <div className="req-progress">
        <div className="req-progress-head">
          <span>子任务进度</span>
          <strong>
            {requirement.children_done}/{requirement.children_total}
          </strong>
        </div>
        <Progress
          percent={Math.round((requirement.progress ?? 0) * 100)}
          showInfo={false}
          size="small"
          strokeColor={{ from: '#1677ff', to: '#52c41a' }}
        />
        <div className="req-progress-meta">
          <span>活动 {requirement.children_active}</span>
          <span>失败 {requirement.children_failed}</span>
        </div>
      </div>

      <div className="instance-metrics req-metrics">
        <div className="instance-metric">
          <span>累计费用</span>
          <strong>{formatCost(requirement.total_cost_usd)}</strong>
        </div>
        <div className="instance-metric">
          <span>更新时间</span>
          <Tooltip title={formatTime(requirement.updated_at)}>
            <strong className="is-time">
              <ClockCircleOutlined /> {formatTime(requirement.updated_at)}
            </strong>
          </Tooltip>
        </div>
      </div>

      <div className="instance-card-foot">
        <span className="instance-perm">
          {requirement.git_repos?.length ?? 0} 个仓库 · 上限{' '}
          <Tag bordered={false}>{requirement.max_children}</Tag>
        </span>
        <span className="req-open-hint">打开详情 →</span>
      </div>
    </article>
  )
}
