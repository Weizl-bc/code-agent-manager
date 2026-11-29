import { Alert, App, Button, Input, Select, Skeleton, Spin, Tooltip } from 'antd'
import {
  CheckCircleOutlined,
  ClockCircleOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ProfileOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons'
import { useEffect, useState } from 'react'

import { requirementApi } from '@/api/requirements'
import CreateRequirementModal from '@/components/create-requirement-modal'
import PageHeader from '@/components/page-header'
import RequirementCard from '@/components/requirement-card'
import { useRequirements } from '@/hooks/useRequirements'
import { openRequirementTab } from '@/store/appTabs'
import type { CreateRequirementPayload, RequirementStatus } from '@/types'
import { REQUIREMENT_STATUS_OPTIONS } from '@/utils/requirement'

export default function RequirementList() {
  const { message } = App.useApp()
  const [keyword, setKeyword] = useState('')
  const [debounced, setDebounced] = useState('')
  const [selectedStatus, setSelectedStatus] = useState<RequirementStatus | undefined>()
  const [createOpen, setCreateOpen] = useState(false)

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(keyword.trim()), 300)
    return () => window.clearTimeout(timer)
  }, [keyword])

  const { items, total, loading, error, refresh } = useRequirements({
    q: debounced || undefined,
    status: selectedStatus,
    page: 1,
    page_size: 100,
  })

  const counts = {
    running: items.filter((r) => r.status === 'running' || r.status === 'planning').length,
    waiting: items.filter((r) => r.pending_approval_count > 0).length,
    review: items.filter((r) => r.status === 'review').length,
  }
  const hasFilter = Boolean(debounced || selectedStatus)

  const handleCreate = async (payload: CreateRequirementPayload) => {
    const requirement = await requirementApi.create(payload)
    message.success(payload.auto_start ? '需求已创建并启动编排实例' : '需求已创建')
    await refresh()
    openRequirementTab(requirement.id, requirement.title)
  }

  const handleClear = () => {
    setKeyword('')
    setSelectedStatus(undefined)
  }

  return (
    <div className="app-page app-page--fill instance-page req-page">
      <PageHeader
        icon={<ProfileOutlined />}
        title="需求列表"
        crumb="~/requirements $ list --all"
        description="按需求组织多个子实例，由编排实例统一调度与验收"
        extra={
          <>
            <span className="app-pill">
              <span className={`app-live-dot${loading ? ' is-busy' : ''}`} />
              每 5 秒自动刷新
            </span>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
              新建需求
            </Button>
          </>
        }
      />

      <div className="app-surface instance-toolbar">
        <div className="instance-toolbar-main">
          <Input
            allowClear
            prefix={<SearchOutlined />}
            placeholder="按标题、描述或 ID 搜索"
            className="instance-search"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
          <Select
            allowClear
            placeholder="全部状态"
            style={{ width: 150 }}
            value={selectedStatus}
            onChange={(value) => setSelectedStatus(value as RequirementStatus | undefined)}
            options={REQUIREMENT_STATUS_OPTIONS}
          />
          <Tooltip title="刷新列表">
            <Button icon={<ReloadOutlined />} onClick={() => void refresh()} loading={loading} />
          </Tooltip>
        </div>
        <span className="instance-toolbar-meta">
          {hasFilter ? `${total} 个匹配需求` : `共 ${total} 个需求`}
        </span>
      </div>

      {error && (
        <Alert
          className="instance-alert"
          type="error"
          showIcon
          title="需求列表加载失败"
          description={error}
          action={<Button size="small" onClick={() => void refresh()}>重试</Button>}
        />
      )}

      <div className="instance-stats">
        <div className="instance-stat">
          <span className="instance-stat-icon tone-blue">
            <ProfileOutlined />
          </span>
          <div>
            <div className="instance-stat-label">需求总数</div>
            <div className="instance-stat-value">{total}</div>
          </div>
        </div>
        <div className="instance-stat">
          <span className="instance-stat-icon tone-green">
            <PlayCircleOutlined />
          </span>
          <div>
            <div className="instance-stat-label">进行中</div>
            <div className="instance-stat-value">{counts.running}</div>
          </div>
        </div>
        <div className="instance-stat">
          <span className="instance-stat-icon tone-orange">
            <ClockCircleOutlined />
          </span>
          <div>
            <div className="instance-stat-label">有待审批</div>
            <div className="instance-stat-value">{counts.waiting}</div>
          </div>
        </div>
        <div className="instance-stat">
          <span className="instance-stat-icon tone-violet">
            <CheckCircleOutlined />
          </span>
          <div>
            <div className="instance-stat-label">待验收</div>
            <div className="instance-stat-value">{counts.review}</div>
          </div>
        </div>
      </div>

      {loading && items.length === 0 ? (
        <div className="instance-grid">
          {Array.from({ length: 4 }).map((_, index) => (
            <div key={index} className="instance-card instance-card--skeleton">
              <Skeleton active paragraph={{ rows: 5 }} />
            </div>
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="app-surface">
          <div className="app-empty">
            <span className="app-empty-icon">
              <ProfileOutlined />
            </span>
            <div className="app-empty-title">
              {hasFilter ? '没有匹配当前条件的需求' : '还没有需求'}
            </div>
            <div className="app-empty-desc">
              {hasFilter
                ? '试试更换关键词或状态筛选。'
                : '创建需求后，由编排实例拆解计划，再为前端/后端等角色创建子实例。'}
            </div>
            {hasFilter ? (
              <Button onClick={handleClear}>清除筛选</Button>
            ) : (
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
                新建需求
              </Button>
            )}
          </div>
        </div>
      ) : (
        <div className="instance-scroll">
          <div className="instance-grid">
            {items.map((requirement) => (
              <RequirementCard
                key={requirement.id}
                requirement={requirement}
                onOpen={(id) => openRequirementTab(id, requirement.title)}
              />
            ))}
          </div>
          <div className="instance-foot">
            {loading ? (
              <span className="instance-foot-loading">
                <Spin size="small" /> 加载中…
              </span>
            ) : (
              `已展示 ${items.length} 条需求`
            )}
          </div>
        </div>
      )}

      <CreateRequirementModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreate={handleCreate}
      />
    </div>
  )
}
