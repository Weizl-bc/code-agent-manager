import { App, Button, Segmented, Space, Table, Tag, Tooltip, Typography } from 'antd'
import { ExperimentOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons'
import { useState } from 'react'

import { skillIterationApi } from '@/api/skillIterations'
import { skillTestApi } from '@/api/skillTests'
import CreateIterationModal from '@/components/create-iteration-modal'
import PageHeader from '@/components/page-header'
import { usePolling } from '@/hooks/usePolling'
import { useSkillIterations } from '@/hooks/useSkillIterations'
import { openSkillIterationTab, openSkillTestTab } from '@/store/appTabs'
import type { CreateSkillIterationPayload, SkillIterationSummary, SkillTestStatus, SkillTestSummary } from '@/types'
import { formatCost, formatTime } from '@/utils/format'

const STATUS_META: Record<SkillTestStatus, { color: string; label: string }> = {
  preparing: { color: 'default', label: '准备中' },
  running: { color: 'processing', label: '运行中' },
  succeeded: { color: 'success', label: '成功' },
  failed: { color: 'error', label: '失败' },
  timeout: { color: 'warning', label: '超时' },
  stopped: { color: 'default', label: '已停止' },
}

const VERDICT_META: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '待判定' },
  pass: { color: 'success', label: '通过' },
  fail: { color: 'error', label: '未通过' },
}

export default function SkillTestList() {
  const { message, modal } = App.useApp()
  const [segment, setSegment] = useState<'iterations' | 'legacy'>('iterations')
  const [createOpen, setCreateOpen] = useState(false)
  const iterations = useSkillIterations()
  const legacy = usePolling(() => skillTestApi.list({ legacy: true }), 5_000, segment === 'legacy')

  const handleCreate = async (payload: CreateSkillIterationPayload) => {
    const it = await skillIterationApi.create(payload)
    openSkillIterationTab(it.id, it.name)
    message.success('迭代已创建，含初版 v1 与默认测试集')
    void iterations.refresh()
  }

  const handleDeleteIteration = (it: SkillIterationSummary) => {
    modal.confirm({
      title: `删除迭代「${it.name}」？`,
      content: `将删除全部 ${it.version_count} 个版本、${it.set_count} 个测试集与 ${it.run_count} 次运行记录，不可恢复。`,
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await skillIterationApi.remove(it.id)
          message.success('已删除')
          await iterations.refresh()
        } catch (err) {
          message.error(err instanceof Error ? err.message : '删除失败')
        }
      },
    })
  }

  const handleRerun = async (run: SkillTestSummary) => {
    try {
      const next = await skillTestApi.rerun(run.id)
      openSkillTestTab(next.id, next.name)
      message.success('已发起重跑')
      void legacy.refresh()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '重跑失败')
    }
  }

  const handleDeleteRun = (run: SkillTestSummary) => {
    modal.confirm({
      title: `删除测试「${run.name}」？`,
      content: '将同时清理其工作区与实例记录，不可恢复。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await skillTestApi.remove(run.id)
          message.success('已删除')
          await legacy.refresh()
        } catch (err) {
          message.error(err instanceof Error ? err.message : '删除失败')
        }
      },
    })
  }

  const legacyItems = legacy.data?.items ?? []

  return (
    <div className="app-page app-page--fill instance-page">
      <PageHeader
        icon={<ExperimentOutlined />}
        title="Skill 迭代"
        crumb="~/skill-tests $ iterate --versioned"
        description="版本化迭代 skill：固定入参 schema，测试集管理取值，按版本批量运行并对比指标"
        tone="violet"
        extra={
          <>
            <span className="app-pill">
              <span className={`app-live-dot${iterations.loading ? ' is-busy' : ''}`} />
              每 5 秒自动刷新
            </span>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>
              新建迭代
            </Button>
          </>
        }
      />

      <div className="app-surface instance-toolbar">
        <div className="instance-toolbar-main">
          <Segmented
            value={segment}
            onChange={(v) => setSegment(v as 'iterations' | 'legacy')}
            options={[
              { label: `迭代任务 (${iterations.total})`, value: 'iterations' },
              { label: `历史运行 (${legacy.data?.total ?? 0})`, value: 'legacy' },
            ]}
          />
        </div>
        <Tooltip title="刷新列表">
          <Button
            icon={<ReloadOutlined />}
            onClick={() => void (segment === 'iterations' ? iterations.refresh() : legacy.refresh())}
            loading={segment === 'iterations' ? iterations.loading : legacy.loading}
          />
        </Tooltip>
      </div>

      {segment === 'iterations' && iterations.error && (
        <div className="app-surface" style={{ padding: 12, color: 'var(--t-red)' }}>
          列表加载失败：{iterations.error}
        </div>
      )}

      <div className="instance-scroll" style={{ padding: '0 4px' }}>
        {segment === 'iterations' ? (
          <Table<SkillIterationSummary>
            rowKey="id"
            size="small"
            loading={iterations.loading && iterations.items.length === 0}
            dataSource={iterations.items}
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            onRow={(record) => ({
              onClick: () => openSkillIterationTab(record.id, record.name),
              style: { cursor: 'pointer' },
            })}
            columns={[
              {
                title: '名称',
                dataIndex: 'name',
                render: (name: string, r) => (
                  <Space direction="vertical" size={0}>
                    <Typography.Text strong>{name}</Typography.Text>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.slug}</Typography.Text>
                  </Space>
                ),
              },
              {
                title: '最新版本',
                dataIndex: 'latest_version',
                width: 100,
                render: (v: number) => <Tag color="purple">v{v}</Tag>,
              },
              { title: '版本数', dataIndex: 'version_count', width: 80 },
              { title: '测试集', dataIndex: 'set_count', width: 80 },
              { title: '运行数', dataIndex: 'run_count', width: 80 },
              {
                title: '最近运行',
                dataIndex: 'last_run_status',
                width: 100,
                render: (s: SkillTestStatus | null) =>
                  s ? <Tag color={STATUS_META[s]?.color}>{STATUS_META[s]?.label ?? s}</Tag> : <Typography.Text type="secondary">-</Typography.Text>,
              },
              {
                title: '创建时间',
                dataIndex: 'created_at',
                width: 170,
                render: (t: string) => <Typography.Text type="secondary" style={{ fontSize: 12 }}>{formatTime(t)}</Typography.Text>,
              },
              {
                title: '操作',
                width: 80,
                render: (_, r) => (
                  <Space size={4} onClick={(e) => e.stopPropagation()}>
                    <Button size="small" type="link" danger onClick={() => handleDeleteIteration(r)}>删除</Button>
                  </Space>
                ),
              },
            ]}
          />
        ) : (
          <Table<SkillTestSummary>
            rowKey="id"
            size="small"
            loading={legacy.loading && legacyItems.length === 0}
            dataSource={legacyItems}
            pagination={{ pageSize: 20, hideOnSinglePage: true }}
            onRow={(record) => ({
              onClick: () => openSkillTestTab(record.id, record.name),
              style: { cursor: 'pointer' },
            })}
            columns={[
              {
                title: '名称',
                dataIndex: 'name',
                render: (name: string, r) => (
                  <Space direction="vertical" size={0}>
                    <Typography.Text strong>{name}</Typography.Text>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>{r.skill_slug}</Typography.Text>
                  </Space>
                ),
              },
              {
                title: '状态', dataIndex: 'status', width: 100,
                render: (s: SkillTestStatus) => <Tag color={STATUS_META[s]?.color}>{STATUS_META[s]?.label ?? s}</Tag>,
              },
              {
                title: '判定', dataIndex: 'verdict', width: 90,
                render: (v: string) => <Tag color={VERDICT_META[v]?.color}>{VERDICT_META[v]?.label ?? v}</Tag>,
              },
              { title: '费用', dataIndex: 'cost_usd', width: 100, render: (c: number) => formatCost(c) },
              { title: '轮数', dataIndex: 'num_turns', width: 70 },
              {
                title: '创建时间', dataIndex: 'created_at', width: 170,
                render: (t: string) => <Typography.Text type="secondary" style={{ fontSize: 12 }}>{formatTime(t)}</Typography.Text>,
              },
              {
                title: '操作', width: 130,
                render: (_, r) => (
                  <Space size={4} onClick={(e) => e.stopPropagation()}>
                    <Button size="small" type="link" onClick={() => void handleRerun(r)}>重跑</Button>
                    <Button size="small" type="link" danger onClick={() => handleDeleteRun(r)}>删除</Button>
                  </Space>
                ),
              },
            ]}
          />
        )}
      </div>

      <CreateIterationModal open={createOpen} onClose={() => setCreateOpen(false)} onCreate={handleCreate} />
    </div>
  )
}