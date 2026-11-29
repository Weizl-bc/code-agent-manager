import { Alert, App, Button, Input, Select, Skeleton, Spin, Tooltip } from 'antd'
import {
  AppstoreOutlined,
  ArrowDownOutlined,
  ClockCircleOutlined,
  CloseCircleOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  SyncOutlined,
} from '@ant-design/icons'
import { useEffect, useRef, useState } from 'react'

import CreateInstanceModal from '@/components/create-instance-modal'
import InstanceCard from '@/components/instance-card'
import PageHeader from '@/components/page-header'
import { useInstances } from '@/hooks/useInstances'
import { openInstanceTab } from '@/store/appTabs'
import { useInstanceStore } from '@/store/instanceStore'
import type { CreateInstancePayload, InstanceStatus } from '@/types'

const STATUS_OPTIONS: { value: InstanceStatus; label: string }[] = [
  { value: 'starting', label: '启动中' },
  { value: 'idle', label: '空闲' },
  { value: 'running', label: '运行中' },
  { value: 'waiting_approval', label: '等待审批' },
  { value: 'crashed', label: '已崩溃' },
  { value: 'stopped', label: '已停止' },
]

/** 距底部多少像素内即触发加载更多 */
const LOAD_MORE_THRESHOLD = 240
/** 下拉超过该距离(px)松开即触发刷新 */
const PULL_REFRESH_THRESHOLD = 70
/** 下拉最大行程(px) */
const PULL_MAX_DISTANCE = 120

export default function InstanceList() {
  const { instances, total, hasMore, loading, error, refresh, loadMore, setFilters } = useInstances()
  const createInstance = useInstanceStore((s) => s.createInstance)
  const restartInstance = useInstanceStore((s) => s.restartInstance)
  const terminateInstance = useInstanceStore((s) => s.terminateInstance)
  const purgeInstance = useInstanceStore((s) => s.purgeInstance)
  const currentFilters = useInstanceStore((s) => s.filters)
  const [createOpen, setCreateOpen] = useState(false)
  const { message } = App.useApp()

  const scrollRef = useRef<HTMLDivElement>(null)
  // 下拉刷新手势状态: pull 为当前下拉偏移, 松开 ≥ 阈值时保持阈值并显示"刷新中"
  const gestureRef = useRef({ startY: 0, pulling: false, enough: false })
  const [pull, setPull] = useState(0)

  // 查询控件本地状态 (初值取自 store, 跨标签/导航保持筛选)
  const [keyword, setKeyword] = useState(currentFilters.q ?? '')
  const [selectedStatus, setSelectedStatus] = useState<InstanceStatus | undefined>(
    currentFilters.status,
  )

  // 条件变化 → 防抖 300ms 后提交筛选 (输入过程中不频繁请求)
  useEffect(() => {
    const timer = window.setTimeout(
      () => setFilters({ q: keyword.trim() || undefined, status: selectedStatus }),
      300,
    )
    return () => window.clearTimeout(timer)
  }, [keyword, selectedStatus, setFilters])

  const hasFilter = Boolean(keyword.trim() || selectedStatus)

  // 加载窗口未填满可视区时自动补足 (数据过少不会出现滚动条触发不了 onScroll)
  useEffect(() => {
    if (!hasMore || loading || instances.length === 0) return
    const el = scrollRef.current
    if (el && el.scrollHeight <= el.clientHeight + 8) void loadMore()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasMore, loading, instances.length])

  const handleScroll = () => {
    const el = scrollRef.current
    if (!el || !hasMore || loading) return
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - LOAD_MORE_THRESHOLD) {
      void loadMore()
    }
  }

  const handleRefresh = () => {
    setPull(0)
    void refresh()
  }

  const handleClearFilters = () => {
    setKeyword('')
    setSelectedStatus(undefined)
  }

  // ---- 下拉刷新 (触屏) ----
  const handleTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    const el = scrollRef.current
    if (!el || el.scrollTop > 0) return // 仅置顶时允许下拉
    gestureRef.current = { startY: e.touches[0].clientY, pulling: true, enough: false }
  }
  const handleTouchMove = (e: React.TouchEvent<HTMLDivElement>) => {
    const g = gestureRef.current
    if (!g.pulling) return
    const dy = e.touches[0].clientY - g.startY
    if (dy <= 0) {
      setPull(0)
      return
    }
    g.enough = dy >= PULL_REFRESH_THRESHOLD
    setPull(Math.min(dy, PULL_MAX_DISTANCE))
  }
  const handleTouchEnd = () => {
    const g = gestureRef.current
    if (!g.pulling) return
    g.pulling = false
    if (g.enough) {
      setPull(PULL_REFRESH_THRESHOLD) // 保持指示器, 显示"刷新中"
      void refresh().finally(() => setPull(0))
    } else {
      setPull(0)
    }
  }

  // 统计行: 总数取后端 total (精确), 分状态计数取当前已加载窗口 (随加载/轮询更新)
  const counts = {
    total,
    running: instances.filter((i) => i.status === 'running').length,
    waiting: instances.filter((i) => i.status === 'waiting_approval').length,
    crashed: instances.filter((i) => i.status === 'crashed').length,
  }
  /** 已达单次加载上限 (后端 page_size≤100), 但仍有未加载数据 */
  const capped = total > instances.length && !hasMore

  const handleCreate = async (payload: CreateInstancePayload) => {
    const instance = await createInstance(payload)
    setCreateOpen(false)
    // 立即进入详情: 后台准备中的实例也能看到 starting/start_error
    openInstanceTab(instance.id, instance.name)
  }

  // 对已停止/已崩溃实例, restart 即"按记录重新拉起进程" (后端无活进程可停)
  const handleStart = async (instanceId: string) => {
    try {
      await restartInstance(instanceId)
      message.success('已发起启动')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '启动失败')
    }
  }

  const handleTerminate = async (instanceId: string) => {
    try {
      await terminateInstance(instanceId)
      message.success('已发起终止')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '终止失败')
    }
  }

  const handlePurge = async (instanceId: string) => {
    try {
      await purgeInstance(instanceId)
      message.success('已彻底删除')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '删除失败')
    }
  }

  return (
    <div className="app-page app-page--fill instance-page">
      <PageHeader
        icon={<AppstoreOutlined />}
        title="实例列表"
        crumb="~/instances $ ps --watch"
        description="创建、启动并监控本机的 Claude Code 实例"
        extra={
          <>
            <span className="app-pill">
              <span className={`app-live-dot${loading ? ' is-busy' : ''}`} />
              每 5 秒自动刷新
            </span>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
              创建实例
            </Button>
          </>
        }
      />

      <div className="app-surface instance-toolbar">
        <div className="instance-toolbar-main">
          <Input
            allowClear
            prefix={<SearchOutlined />}
            placeholder="按名称或 ID 搜索"
            className="instance-search"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
          />
          <Select
            allowClear
            placeholder="全部状态"
            style={{ width: 150 }}
            value={selectedStatus}
            onChange={(value) => setSelectedStatus(value as InstanceStatus | undefined)}
            options={STATUS_OPTIONS}
          />
          <Tooltip title="刷新列表">
            <Button icon={<ReloadOutlined />} onClick={handleRefresh} loading={loading} />
          </Tooltip>
        </div>
        <span className="instance-toolbar-meta">
          {hasFilter ? `${total} 个匹配实例` : `共 ${total} 个实例`}
        </span>
      </div>

      {error && (
        <Alert
          className="instance-alert"
          type="error"
          showIcon
          title="实例列表加载失败"
          description={error}
          action={
            <Button size="small" onClick={handleRefresh}>
              重试
            </Button>
          }
        />
      )}

      <div className="instance-stats">
        <div className="instance-stat">
          <span className="instance-stat-icon tone-blue">
            <AppstoreOutlined />
          </span>
          <div>
            <div className="instance-stat-label">实例总数</div>
            <div className="instance-stat-value">{counts.total}</div>
          </div>
        </div>
        <div className="instance-stat">
          <span className="instance-stat-icon tone-green">
            <PlayCircleOutlined />
          </span>
          <div>
            <div className="instance-stat-label">运行中</div>
            <div className="instance-stat-value">{counts.running}</div>
          </div>
        </div>
        <div className="instance-stat">
          <span className="instance-stat-icon tone-orange">
            <ClockCircleOutlined />
          </span>
          <div>
            <div className="instance-stat-label">等待审批</div>
            <div className="instance-stat-value">{counts.waiting}</div>
          </div>
        </div>
        <div className="instance-stat">
          <span className="instance-stat-icon tone-red">
            <CloseCircleOutlined />
          </span>
          <div>
            <div className="instance-stat-label">已崩溃</div>
            <div className="instance-stat-value">{counts.crashed}</div>
          </div>
        </div>
      </div>

      {loading && instances.length === 0 ? (
        <div className="instance-grid">
          {Array.from({ length: 6 }).map((_, index) => (
            <div key={index} className="instance-card instance-card--skeleton">
              <Skeleton active avatar paragraph={{ rows: 4 }} />
            </div>
          ))}
        </div>
      ) : instances.length === 0 ? (
        <div className="app-surface">
          <div className="app-empty">
            <span className="app-empty-icon">
              <AppstoreOutlined />
            </span>
            <div className="app-empty-title">
              {hasFilter ? '没有匹配当前条件的实例' : '还没有实例'}
            </div>
            <div className="app-empty-desc">
              {hasFilter
                ? '试试更换关键词或状态筛选，也可以清除后查看全部实例。'
                : '创建实例后，Claude Code 会在指定项目目录中启动，并在这里持续汇报状态与用量。'}
            </div>
            {hasFilter ? (
              <Button onClick={handleClearFilters}>清除筛选</Button>
            ) : (
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
                创建实例
              </Button>
            )}
          </div>
        </div>
      ) : (
        <div
          ref={scrollRef}
          className="instance-scroll"
          onScroll={handleScroll}
          onTouchStart={handleTouchStart}
          onTouchMove={handleTouchMove}
          onTouchEnd={handleTouchEnd}
        >
          {/* 下拉刷新指示器 */}
          <div
            className="instance-pull"
            style={{
              height: pull,
              transition: pull === 0 ? 'height 0.2s' : 'none',
            }}
          >
            {pull > 0 && (
              <span className="instance-pull-text">
                {pull >= PULL_REFRESH_THRESHOLD ? (
                  <ReloadOutlined spin={loading} />
                ) : (
                  <ArrowDownOutlined />
                )}
                {pull >= PULL_REFRESH_THRESHOLD
                  ? loading
                    ? '刷新中…'
                    : '释放立即刷新'
                  : '下拉刷新'}
              </span>
            )}
          </div>

          <div className="instance-grid">
            {instances.map((instance) => (
              <InstanceCard
                key={instance.id}
                instance={instance}
                onStart={handleStart}
                onTerminate={handleTerminate}
                onPurge={handlePurge}
              />
            ))}
          </div>

          <div className="instance-foot">
            {loading ? (
              <span className="instance-foot-loading">
                <Spin size="small" />
                加载中…
              </span>
            ) : capped ? (
              '已达单次加载上限, 请使用筛选缩小范围'
            ) : hasMore ? (
              <span>
                <SyncOutlined /> 滚动加载更多 · 下拉刷新
              </span>
            ) : total > 0 ? (
              `已展示全部 ${instances.length} 条`
            ) : null}
          </div>
        </div>
      )}

      <CreateInstanceModal open={createOpen} onClose={() => setCreateOpen(false)} onCreate={handleCreate} />
    </div>
  )
}
