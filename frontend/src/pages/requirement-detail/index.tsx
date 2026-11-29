import {
  Alert,
  App,
  Button,
  Divider,
  Modal,
  Skeleton,
  Tag,
  Tabs,
} from 'antd'
import {
  CheckCircleOutlined,
  ClockCircleOutlined,
  CloseCircleOutlined,
  DollarOutlined,
  ProfileOutlined,
  RobotOutlined,
  SyncOutlined,
  TeamOutlined,
  WarningOutlined,
} from '@ant-design/icons'
import { useState } from 'react'

import { requirementApi } from '@/api/requirements'
import CreateChildInstanceModal from '@/components/create-child-instance-modal'
import MarkdownContent from '@/components/markdown-content'
import PageHeader from '@/components/page-header'
import RequirementActivity from '@/components/requirement-activity'
import RequirementApprovals from '@/components/requirement-approvals'
import RequirementChat from '@/components/requirement-chat'
import RequirementChildren from '@/components/requirement-children'
import RequirementHeader from '@/components/requirement-header'
import StatusBadge from '@/components/status-badge'
import { useRequirementDetail } from '@/hooks/useRequirementDetail'
import { closeRequirementTab } from '@/store/appTabs'
import type { CreateChildPayload } from '@/types'
import { formatCost } from '@/utils/format'
import { REQUIREMENT_STATUS_LABEL } from '@/utils/requirement'

export default function RequirementDetail({ requirementId }: { requirementId: string }) {
  const { message } = App.useApp()
  const { data, error, loading, refresh } = useRequirementDetail(requirementId)
  const [busy, setBusy] = useState<string | null>(null)
  const [childModalOpen, setChildModalOpen] = useState(false)
  const [briefOpen, setBriefOpen] = useState(false)

  const run = async (name: string, action: () => Promise<unknown>): Promise<boolean> => {
    setBusy(name)
    try {
      await action()
      await refresh()
      return true
    } catch (err) {
      message.error(err instanceof Error ? err.message : '操作失败')
      return false
    } finally {
      setBusy(null)
    }
  }

  if (!data) {
    if (error) {
      return (
        <div className="app-page">
          <PageHeader
            icon={<ProfileOutlined />}
            title="需求详情"
            description={requirementId}
          />
          <div className="app-surface detail-error-surface">
            <Alert
              type="error"
              showIcon
              title="加载需求失败"
              description={error}
              action={
                <Button onClick={() => closeRequirementTab(requirementId)}>关闭标签</Button>
              }
            />
          </div>
        </div>
      )
    }
    return (
      <div className="app-page detail-loading">
        <Skeleton active paragraph={{ rows: 8 }} />
      </div>
    )
  }

  const orchestratorAlive = data.orchestrator_running
  const chatEnabled =
    orchestratorAlive && !['completed', 'cancelled'].includes(data.status)
  const queued = data.orchestrator?.queued_messages ?? []
  const description = data.description?.trim()
  const plan = data.plan?.trim()

  return (
    <div className="app-page app-page--fill detail-page req-detail-page">
      <RequirementHeader
        requirement={data}
        childCount={data.children.length}
        busy={busy}
        onStart={() => void run('start', () => requirementApi.start(data.id))}
        onResume={() => void run('resume', () => requirementApi.resume(data.id))}
        onCancel={() => void run('cancel', () => requirementApi.cancel(data.id))}
        onComplete={() => void run('complete', () => requirementApi.complete(data.id))}
        onReopen={() => void run('reopen', () => requirementApi.reopen(data.id))}
        onDelete={(cascade) => {
          void (async () => {
            if (await run('delete', () => requirementApi.remove(data.id, cascade))) {
              closeRequirementTab(data.id)
            }
          })()
        }}
        onClose={() => closeRequirementTab(data.id)}
        onShowBrief={description || plan ? () => setBriefOpen(true) : undefined}
      />

      {data.provisioning && (
        <Alert
          type="info"
          showIcon
          icon={<SyncOutlined spin />}
          className="req-alert"
          title="正在准备需求工作区"
          description="后台正在克隆 Git 仓库；完成后即可启动编排实例和创建子实例，无需停留在当前页等待。"
        />
      )}
      {data.provision_error && (
        <Alert
          type="error"
          showIcon
          className="req-alert"
          title="需求工作区准备失败"
          description={data.provision_error}
          action={
            <Button
              size="small"
              loading={busy === 'provision'}
              onClick={() =>
                void run('provision', () => requirementApi.retryProvision(data.id))
              }
            >
              重试准备
            </Button>
          }
        />
      )}
      {data.needs_resume && (
        <Alert
          type="warning"
          showIcon
          className="req-alert"
          icon={<WarningOutlined />}
          title="编排实例已停止或被崩溃"
          description="服务重启或进程退出后编排实例需要恢复；子实例不会自动重启，请在「子实例」中按需启动。"
        />
      )}
      {data.status === 'failed' && (
        <Alert
          type="error"
          showIcon
          className="req-alert"
          title="编排实例判定该需求失败"
          description={data.summary || '可重新打开需求后继续，或查看子实例输出定位原因。'}
        />
      )}

      <section className="app-surface detail-overview req-overview">
        <div className="instance-stats req-overview-stats">
          <div className="instance-stat">
            <span className="instance-stat-icon tone-blue">
              <TeamOutlined />
            </span>
            <div>
              <div className="instance-stat-label">子实例</div>
              <div className="instance-stat-value">
                {data.children_done}/{data.children_total}
              </div>
            </div>
          </div>
          <div className="instance-stat">
            <span className="instance-stat-icon tone-green">
              <RobotOutlined />
            </span>
            <div>
              <div className="instance-stat-label">活动实例</div>
              <div className="instance-stat-value">{data.children_active}</div>
            </div>
          </div>
          <div className="instance-stat">
            <span className="instance-stat-icon tone-orange">
              <ClockCircleOutlined />
            </span>
            <div>
              <div className="instance-stat-label">待审批</div>
              <div className="instance-stat-value">{data.pending_approval_count}</div>
            </div>
          </div>
          <div className="instance-stat">
            <span className="instance-stat-icon tone-red">
              <CloseCircleOutlined />
            </span>
            <div>
              <div className="instance-stat-label">失败子实例</div>
              <div className="instance-stat-value">{data.children_failed}</div>
            </div>
          </div>
          <div className="instance-stat">
            <span className="instance-stat-icon tone-violet">
              <DollarOutlined />
            </span>
            <div>
              <div className="instance-stat-label">累计费用</div>
              <div className="instance-stat-value req-cost-value">
                {formatCost(data.total_cost_usd)}
              </div>
            </div>
          </div>
        </div>
        <div className="req-overview-meta">
          <span>
            编排实例{' '}
            {data.orchestrator ? (
              <StatusBadge status={data.orchestrator.status} />
            ) : (
              <Tag>未创建</Tag>
            )}
          </span>
          <span>Git 仓库 {data.git_repos?.length ?? 0}</span>
          <span>默认模型 {data.default_model || '-'}</span>
          <span>权限 {data.default_permission_mode}</span>
          <span>状态 {REQUIREMENT_STATUS_LABEL[data.status]}</span>
        </div>
      </section>

      {data.status === 'review' && data.summary && (
        <section className="app-surface req-review">
          <div className="req-review-head">
            <CheckCircleOutlined />
            <strong>编排实例已提交验收</strong>
            <Button
              type="primary"
              size="small"
              loading={busy === 'complete'}
              onClick={() => void run('complete', () => requirementApi.complete(data.id))}
            >
              验收完成
            </Button>
          </div>
          <div className="req-review-body">
            <MarkdownContent content={data.summary} />
          </div>
        </section>
      )}

      <div className="app-surface detail-workspace req-workspace">
        <Tabs
          className="instance-detail-tabs"
          items={[
            {
              key: 'orchestrate',
              label: '编排',
              children: (
                <div className="detail-pane req-orchestrate-pane">
                  <RequirementChat
                    requirementId={data.id}
                    enabled={chatEnabled}
                    queuedMessages={queued}
                    onSent={() => refresh()}
                  />
                </div>
              ),
            },
            {
              key: 'children',
              label: `子实例 (${data.children.length})`,
              children: (
                <div className="detail-pane detail-pane--scroll">
                  <RequirementChildren
                    requirement={data}
                    children={data.children}
                    disabled={data.provisioning || Boolean(data.provision_error)}
                    onChanged={() => refresh()}
                    onCreate={() => setChildModalOpen(true)}
                  />
                </div>
              ),
            },
            {
              key: 'approvals',
              label: `待审批 (${data.approvals.length})`,
              children: (
                <div className="detail-pane detail-pane--scroll">
                  <RequirementApprovals
                    approvals={data.approvals}
                    onResolved={() => refresh()}
                  />
                </div>
              ),
            },
            {
              key: 'activity',
              label: '动态',
              children: (
                <div className="detail-pane detail-pane--scroll">
                  <RequirementActivity requirementId={data.id} />
                </div>
              ),
            },
          ]}
        />
      </div>

      <Modal
        open={briefOpen}
        title="需求描述"
        footer={null}
        width={720}
        onCancel={() => setBriefOpen(false)}
      >
        <div className="req-brief-modal-body">
          {description && <MarkdownContent content={description} />}
          {plan && (
            <>
              <Divider titlePlacement="left" plain>
                当前计划
              </Divider>
              <MarkdownContent content={plan} />
            </>
          )}
        </div>
      </Modal>

      <CreateChildInstanceModal
        open={childModalOpen}
        requirement={data}
        onClose={() => setChildModalOpen(false)}
        onCreate={async (payload: CreateChildPayload) => {
          await requirementApi.createChild(data.id, payload)
          await refresh()
        }}
      />

      {loading && <span className="req-loading-hint">同步中…</span>}
    </div>
  )
}
