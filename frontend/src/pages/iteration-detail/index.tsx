import {
  Alert, App, Button, Empty, Form, Input, InputNumber, Modal, Progress, Select,
  Space, Spin, Switch, Table, Tabs, Tag, Tooltip, Typography,
} from 'antd'
import {
  FolderOpenOutlined, PlusOutlined, ReloadOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import { useEffect, useMemo, useState } from 'react'

import { settingsApi } from '@/api/settings'
import { skillIterationApi } from '@/api/skillIterations'
import CaseEditorModal from '@/components/case-editor-modal'
import ArtifactViewer from '@/components/artifact-viewer'
import IterationComparisonCharts from '@/components/iteration-comparison-charts'
import VersionPreview from '@/components/version-preview'
import NewVersionModal from '@/components/new-version-modal'
import RunBatchModal from '@/components/run-batch-modal'
import { useComparison } from '@/hooks/useComparison'
import { useIterationDetail } from '@/hooks/useIterationDetail'
import { useIterationRuns } from '@/hooks/useIterationRuns'
import { useModelSettings } from '@/hooks/useModelSettings'
import { usePolling } from '@/hooks/usePolling'
import { openSkillTestsTab, openSkillTestTab } from '@/store/appTabs'
import type {
  ComparisonRun, ProviderProfile, SkillBatchStatus, SkillTestCase, SkillTestBatch,
  SkillTestStatus, SkillTestSummary, SkillTestVerdict, SkillVersion, VersionMetrics,
} from '@/types'
import { formatCost, formatDuration, formatTime, formatTokens } from '@/utils/format'

const STATUS_META: Record<SkillTestStatus, { color: string; label: string }> = {
  preparing: { color: 'default', label: '准备中' },
  running: { color: 'processing', label: '运行中' },
  succeeded: { color: 'success', label: '成功' },
  failed: { color: 'error', label: '失败' },
  timeout: { color: 'warning', label: '超时' },
  stopped: { color: 'default', label: '已停止' },
}

const BATCH_META: Record<SkillBatchStatus, { color: string; label: string }> = {
  preparing: { color: 'default', label: '准备中' },
  running: { color: 'processing', label: '运行中' },
  succeeded: { color: 'success', label: '成功' },
  failed: { color: 'error', label: '失败' },
  stopped: { color: 'default', label: '已停止' },
}

const VERDICT_META: Record<SkillTestVerdict, { color: string; label: string }> = {
  pending: { color: 'default', label: '待判定' },
  pass: { color: 'success', label: '通过' },
  fail: { color: 'error', label: '未通过' },
}

function verdictTag(verdict: SkillTestVerdict) {
  const meta = VERDICT_META[verdict] ?? VERDICT_META.pending
  return <Tag color={meta.color}>{meta.label}</Tag>
}

function scoreTag(score: number | null, scoredBy?: string | null) {
  if (score == null) return <Tag>未评分</Tag>
  const color = score >= 85 ? 'success' : score >= 60 ? 'warning' : 'error'
  return <Tag color={color}>{score.toFixed(0)} 分{scoredBy === 'manual' ? '·人工' : scoredBy === 'ai' ? '·AI' : ''}</Tag>
}

function deltaTag(value: number | null | undefined, lowerBetter: boolean, fmt: (n: number) => string) {
  if (value == null) return <Typography.Text type="secondary">-</Typography.Text>
  if (Math.abs(value) < 1e-9) return <Tag>持平</Tag>
  const improved = lowerBetter ? value < 0 : value > 0
  const sign = value > 0 ? '+' : ''
  return <Tag color={improved ? 'success' : 'error'}>{sign}{fmt(value)}</Tag>
}

export default function IterationDetail({ iterationId }: { iterationId: string }) {
  const { message, modal } = App.useApp()
  const { detail, loading, error, refresh } = useIterationDetail(iterationId)
  const [tab, setTab] = useState('versions')
  const [newVersionOpen, setNewVersionOpen] = useState(false)
  const [runOpen, setRunOpen] = useState(false)
  const [preview, setPreview] = useState<SkillVersion | null>(null)
  const [artifactRun, setArtifactRun] = useState<SkillTestSummary | null>(null)
  const [newSetOpen, setNewSetOpen] = useState(false)
  const [newSetName, setNewSetName] = useState('')
  const [addKeysOpen, setAddKeysOpen] = useState(false)
  const [newKeys, setNewKeys] = useState<string[]>([])
  const [selectedSet, setSelectedSet] = useState<string | null>(null)
  const [caseEditor, setCaseEditor] = useState<{ setId: string; editing: SkillTestCase | null } | null>(null)

  const [runVersion, setRunVersion] = useState<string | undefined>()
  const [runSet, setRunSet] = useState<string | undefined>()
  const [runBatch, setRunBatch] = useState<string | undefined>()
  const runFilters = useMemo(
    () => ({ version_id: runVersion, test_set_id: runSet, batch_id: runBatch }),
    [runVersion, runSet, runBatch],
  )
  const runsState = useIterationRuns(iterationId, runFilters)

  const [compSet, setCompSet] = useState<string | undefined>()
  const [compBase, setCompBase] = useState<string | undefined>()
  const [compTarget, setCompTarget] = useState<string | undefined>()
  const comp = useComparison(iterationId, compSet, compBase, compTarget)

  const casesState = usePolling(
    () => skillIterationApi.listCases(iterationId, selectedSet as string),
    4_000,
    Boolean(selectedSet),
  )

  const { settings: modelSettings } = useModelSettings()
  const [providers, setProviders] = useState<ProviderProfile[]>([])
  useEffect(() => {
    settingsApi.listProviders().then((r) => setProviders(r.providers ?? [])).catch(() => {})
  }, [])

  const [settingsForm] = Form.useForm()
  const [settingsInit, setSettingsInit] = useState(false)
  useEffect(() => {
    if (detail?.iteration && !settingsInit) {
      settingsForm.setFieldsValue(detail.iteration)
      setSettingsInit(true)
    }
  }, [detail, settingsInit, settingsForm])

  // 测试集被删除后(当前页或其他页面)清理失效的选中/筛选状态
  useEffect(() => {
    if (!detail) return
    const setIds = new Set(detail.test_sets.map((s) => s.id))
    if (selectedSet && !setIds.has(selectedSet)) setSelectedSet(null)
    if (runSet && !setIds.has(runSet)) setRunSet(undefined)
    if (compSet && !setIds.has(compSet)) setCompSet(undefined)
  }, [detail, selectedSet, runSet, compSet])

  if (loading && !detail) {
    return <div className="app-page app-page--fill" style={{ display: 'grid', placeItems: 'center' }}><Spin tip="加载迭代…" /></div>
  }
  if (error || !detail) {
    return (
      <div className="app-page app-page--fill" style={{ padding: 24 }}>
        <Alert type="error" showIcon message="迭代加载失败" description={error ?? '不存在'} />
        <Button style={{ marginTop: 12 }} onClick={() => openSkillTestsTab()}>返回列表</Button>
      </div>
    )
  }

  const it = detail.iteration
  const versions = detail.versions
  const latestText = versions[versions.length - 1]?.skill_text ?? ''
  const versionNo = (id: string | null) => versions.find((v) => v.id === id)?.version

  const confirmDelete = (title: string, content: string, fn: () => Promise<unknown>) => {
    modal.confirm({
      title, content, okText: '删除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: async () => {
        try { await fn(); message.success('已删除'); await refresh() }
        catch (err) { message.error(err instanceof Error ? err.message : '删除失败') }
      },
    })
  }

  const saveSettings = async () => {
    const values = settingsForm.getFieldsValue()
    try {
      await skillIterationApi.update(iterationId, values)
      message.success('已保存设置')
      await refresh()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '保存失败')
    }
  }

  const addParamKeys = async () => {
    const keys = newKeys.map((k) => k.trim()).filter(Boolean)
    if (keys.length === 0) {
      message.warning('请输入入参键')
      return
    }
    try {
      await skillIterationApi.addParamKeys(iterationId, keys)
      message.success('已新增入参键，已有用例已补空值')
      setAddKeysOpen(false)
      await refresh()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '新增入参键失败')
    }
  }

  const versionsTab = (
    <>
      <Space style={{ marginBottom: 12 }}>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setNewVersionOpen(true)}>新建版本</Button>
      </Space>
      <Table<SkillVersion>
        rowKey="id" size="small" dataSource={versions} pagination={false}
        columns={[
          { title: '版本', dataIndex: 'version', width: 80, render: (v: number) => <Tag color="purple">v{v}</Tag> },
          { title: '变更说明', dataIndex: 'change_note', render: (t: string) => t || <Typography.Text type="secondary">-</Typography.Text> },
          { title: '创建时间', dataIndex: 'created_at', width: 170, render: (t: string) => formatTime(t) },
          {
            title: '操作', width: 150,
            render: (_, v) => (
              <Space size={4}>
                <Button size="small" type="link" onClick={() => setPreview(v)}>预览</Button>
                <Button size="small" type="link" danger disabled={versions.length <= 1}
                  onClick={() => confirmDelete(`删除版本 v${v.version}？`, '已有运行记录的版本不可删除。', () => skillIterationApi.deleteVersion(iterationId, v.id))}>
                  删除
                </Button>
              </Space>
            ),
          },
        ]}
      />
    </>
  )

  const setsTab = (
    <>
      <Space style={{ marginBottom: 12 }} wrap>
        <Button type="primary" icon={<PlusOutlined />} onClick={() => { setNewSetName(''); setNewSetOpen(true) }}>新建测试集</Button>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>入参键：</Typography.Text>
        {it.param_keys.length === 0 ? (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>无</Typography.Text>
        ) : (
          it.param_keys.map((k) => <Tag key={k}>{k}</Tag>)
        )}
        <Tooltip title={detail.has_runs ? '已有运行记录，入参键不可再改' : '仅可追加，已有用例自动补空值'}>
          <Button
            size="small"
            icon={<PlusOutlined />}
            disabled={detail.has_runs}
            onClick={() => { setNewKeys([]); setAddKeysOpen(true) }}
          >
            新增入参键
          </Button>
        </Tooltip>
      </Space>
      <Table
        rowKey="id" size="small" dataSource={detail.test_sets} pagination={false}
        columns={[
          { title: '名称', dataIndex: 'name' },
          { title: '描述', dataIndex: 'description', render: (t: string) => t || '-' },
          { title: '用例数', dataIndex: 'case_count', width: 80 },
          {
            title: '操作', width: 200,
            render: (_, s) => (
              <Space size={4}>
                <Button size="small" type="link" onClick={() => setSelectedSet(s.id)}>管理用例</Button>
                <Button size="small" type="link" danger
                  onClick={() => confirmDelete(`删除测试集「${s.name}」？`, '已有运行记录的测试集不可删除。', async () => {
                    await skillIterationApi.deleteSet(iterationId, s.id)
                    if (selectedSet === s.id) setSelectedSet(null)
                    if (runSet === s.id) setRunSet(undefined)
                    if (compSet === s.id) setCompSet(undefined)
                  })}>
                  删除
                </Button>
              </Space>
            ),
          },
        ]}
      />
      {selectedSet && (
        <div className="app-surface" style={{ marginTop: 12, padding: 12 }}>
          <Space style={{ marginBottom: 8, width: '100%', justifyContent: 'space-between' }}>
            <Typography.Text strong>用例 — {detail.test_sets.find((s) => s.id === selectedSet)?.name}</Typography.Text>
            <Space>
              <Button size="small" icon={<PlusOutlined />} onClick={() => setCaseEditor({ setId: selectedSet, editing: null })}>新建用例</Button>
              <Button size="small" onClick={() => setSelectedSet(null)}>收起</Button>
            </Space>
          </Space>
          <Table<SkillTestCase>
            rowKey="id" size="small" dataSource={casesState.data?.items ?? []} pagination={false}
            columns={[
              { title: '名称', dataIndex: 'name', render: (t: string) => t || '-' },
              {
                title: '取值', dataIndex: 'params',
                render: (p: Record<string, string>) => (
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {Object.entries(p).map(([k, v]) => `${k}=${v.slice(0, 20)}`).join('；') || '-'}
                  </Typography.Text>
                ),
              },
              {
                title: '操作', width: 130,
                render: (_, c) => (
                  <Space size={4}>
                    <Button size="small" type="link" onClick={() => setCaseEditor({ setId: selectedSet, editing: c })}>编辑</Button>
                    <Button size="small" type="link" danger
                      onClick={() => confirmDelete('删除用例？', '', () => skillIterationApi.deleteCase(iterationId, selectedSet, c.id))}>
                      删除
                    </Button>
                  </Space>
                ),
              },
            ]}
          />
        </div>
      )}
    </>
  )

  const selectedBatch = detail.batches.find((b) => b.id === runBatch) ?? null
  const stopBatch = async (id: string) => {
    try { await skillIterationApi.stopBatch(iterationId, id); message.success('已停止批次'); await refresh() }
    catch (err) { message.error(err instanceof Error ? err.message : '停止失败') }
  }

  const runsTab = (
    <>
      <Space style={{ marginBottom: 12 }} wrap>
        <Select allowClear placeholder="版本" style={{ width: 140 }} value={runVersion} onChange={setRunVersion}
          options={versions.map((v) => ({ value: v.id, label: `v${v.version}` }))} />
        <Select allowClear placeholder="测试集" style={{ width: 180 }} value={runSet} onChange={setRunSet}
          options={detail.test_sets.map((s) => ({ value: s.id, label: s.name }))} />
        <Button icon={<ReloadOutlined />} onClick={() => void runsState.refresh()} />
        {selectedBatch && (
          <Tag closable color="purple" onClose={() => setRunBatch(undefined)}>
            批次 v{versionNo(selectedBatch.version_id)} · {selectedBatch.finished_cases}/{selectedBatch.total_cases}
          </Tag>
        )}
      </Space>
      {detail.batches.length > 0 && (
        <Table<SkillTestBatch>
          className="batch-master-table"
          rowKey="id" size="small" style={{ marginBottom: 12 }}
          dataSource={detail.batches}
          pagination={{ pageSize: 5, hideOnSinglePage: true }}
          rowClassName={(b) => (b.id === runBatch ? 'batch-row-active' : '')}
          onRow={(b) => ({ onClick: () => setRunBatch(runBatch === b.id ? undefined : b.id) })}
          columns={[
            { title: '版本', dataIndex: 'version_id', width: 70, render: (id: string) => <Tag color="purple">v{versionNo(id)}</Tag> },
            {
              title: '测试集', dataIndex: 'test_set_id', width: 160, ellipsis: true,
              render: (id: string) => detail.test_sets.find((s) => s.id === id)?.name ?? id.slice(0, 8),
            },
            {
              title: '进度', width: 150,
              render: (_, b) => (
                <Progress
                  percent={b.total_cases ? Math.round((b.finished_cases / b.total_cases) * 100) : 0}
                  size="small" format={() => `${b.finished_cases}/${b.total_cases}`}
                />
              ),
            },
            {
              title: '状态', dataIndex: 'status', width: 90,
              render: (s: SkillBatchStatus) => <Tag color={BATCH_META[s]?.color}>{BATCH_META[s]?.label ?? s}</Tag>,
            },
            { title: '发起时间', dataIndex: 'created_at', width: 150, render: (t: string) => formatTime(t) },
            {
              title: '操作', width: 70,
              render: (_, b) => (b.status === 'running' || b.status === 'preparing') ? (
                <Button size="small" type="link" danger onClick={(e) => { e.stopPropagation(); void stopBatch(b.id) }}>停止</Button>
              ) : null,
            },
          ]}
        />
      )}
      <Typography.Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 6 }}>
        {runBatch
          ? '下方为选中批次的运行记录，再次点击批次行或关闭上方标签可取消筛选'
          : `共 ${runsState.total} 条运行记录，点击批次行可按批次筛选，点击运行行查看详情`}
      </Typography.Text>
      <Table
        rowKey="id" size="small" dataSource={runsState.items}
        loading={runsState.loading && runsState.items.length === 0}
        pagination={{ pageSize: 20, hideOnSinglePage: true }}
        onRow={(r) => ({ onClick: () => openSkillTestTab(r.id, r.name), style: { cursor: 'pointer' } })}
        columns={[
          { title: '名称', dataIndex: 'name' },
          { title: '版本', dataIndex: 'version_id', width: 70, render: (id: string | null) => id ? <Tag color="purple">v{versionNo(id)}</Tag> : '-' },
          {
            title: '模型', dataIndex: 'model', width: 150, ellipsis: true,
            render: (m: string | null) => (m ? <Typography.Text style={{ fontSize: 12 }}>{m}</Typography.Text> : <Typography.Text type="secondary">-</Typography.Text>),
          },
          { title: '状态', dataIndex: 'status', width: 90, render: (s: SkillTestStatus) => <Tag color={STATUS_META[s]?.color}>{STATUS_META[s]?.label ?? s}</Tag> },
          { title: '通过', dataIndex: 'verdict', width: 90, render: (v: SkillTestVerdict) => verdictTag(v) },
          { title: '评分', dataIndex: 'score', width: 110, render: (s: number | null, r) => scoreTag(s, r.scored_by) },
          { title: '费用', dataIndex: 'cost_usd', width: 90, render: (c: number) => formatCost(c) },
          { title: 'Token', width: 90, render: (_, r) => formatTokens(r.input_tokens + r.output_tokens) },
          { title: '耗时', dataIndex: 'duration_ms', width: 90, render: (d: number) => formatDuration(d) },
          { title: '创建时间', dataIndex: 'created_at', width: 150, render: (t: string) => formatTime(t) },
          {
            title: '操作', width: 80,
            render: (_, r) => (
              <Button
                size="small" type="link" icon={<FolderOpenOutlined />}
                onClick={(e) => { e.stopPropagation(); setArtifactRun(r) }}
              >
                产物
              </Button>
            ),
          },
        ]}
      />
    </>
  )

  const comparisonTab = (
    <>
      <Space style={{ marginBottom: 12 }} wrap>
        <Select placeholder="测试集" style={{ width: 180 }} value={compSet} onChange={setCompSet}
          options={detail.test_sets.map((s) => ({ value: s.id, label: s.name }))} />
        <Select allowClear placeholder="基准版本" style={{ width: 140 }} value={compBase} onChange={setCompBase}
          options={versions.map((v) => ({ value: v.id, label: `v${v.version}` }))} />
        <Select allowClear placeholder="对比版本" style={{ width: 140 }} value={compTarget} onChange={setCompTarget}
          options={versions.map((v) => ({ value: v.id, label: `v${v.version}` }))} />
        <Button icon={<ReloadOutlined />} onClick={() => void comp.reload()} loading={comp.loading} />
      </Space>
      {!compSet ? (
        <Empty description="请选择测试集以查看版本对比" />
      ) : comp.error ? (
        <Alert type="error" showIcon message={comp.error} />
      ) : (
        <>
          {comp.data?.coverage_mismatch && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message={
                comp.data.aligned_case_count > 0
                  ? `版本间用例覆盖不一致，指标已按公共 ${comp.data.aligned_case_count} 个用例对齐`
                  : '版本间用例覆盖不一致且无公共用例，指标不可直接比较'
              }
            />
          )}
          <IterationComparisonCharts versions={comp.data?.versions ?? []} />
          <Table<VersionMetrics>
            rowKey="version_id" size="small" dataSource={comp.data?.versions ?? []} pagination={false}
            style={{ marginBottom: 16 }}
            columns={[
              { title: '版本', dataIndex: 'version', width: 90, render: (v: number, r) => <Space><Tag color="purple">v{v}</Tag>{r.is_base && <Tag>基准</Tag>}</Space> },
              { title: '运行数', dataIndex: 'run_count', width: 70 },
              { title: '平均分', dataIndex: 'avg_score', width: 120, render: (s: number | null, r) => s == null ? '-' : <Space>{s.toFixed(1)}{!r.is_base && deltaTag(r.deltas?.score, false, (n) => n.toFixed(1))}</Space> },
              { title: '成功率', dataIndex: 'success_rate', width: 90, render: (s: number | null) => s == null ? '-' : `${(s * 100).toFixed(0)}%` },
              { title: '平均耗时', dataIndex: 'avg_duration_ms', width: 150, render: (d: number | null, r) => <Space>{formatDuration(d)}{!r.is_base && deltaTag(r.deltas?.duration_ms, true, (n) => formatDuration(Math.abs(n)))}</Space> },
              { title: '总 Token', dataIndex: 'total_tokens', width: 150, render: (t: number, r) => <Space>{formatTokens(t)}{!r.is_base && deltaTag(r.deltas?.tokens, true, (n) => formatTokens(Math.abs(n)))}</Space> },
              { title: '平均费用', dataIndex: 'avg_cost_usd', width: 150, render: (c: number | null, r) => <Space>{formatCost(c)}{!r.is_base && deltaTag(r.deltas?.cost_usd, true, (n) => formatCost(Math.abs(n)))}</Space> },
            ]}
          />
          <Typography.Title level={5}>用例级对比{compTarget ? '' : '（选择对比版本后展示）'}</Typography.Title>
          <Table
            rowKey="case_id" size="small" dataSource={comp.data?.cases ?? []} pagination={false}
            columns={[
              { title: '用例', dataIndex: 'case_name' },
              {
                title: '基准', width: 180,
                render: (_, row) => {
                  const base = row.base
                  return base ? (
                    <Space size={4}>
                      <Button size="small" type="link" onClick={() => openSkillTestTab(base.run_id)}>{base.score == null ? '未评分' : `${base.score.toFixed(0)}分`}</Button>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>{formatDuration(base.duration_ms)}</Typography.Text>
                    </Space>
                  ) : '-'
                },
              },
              {
                title: '对比', width: 180,
                render: (_, row) => {
                  const target = row.target
                  return target ? (
                    <Space size={4}>
                      <Button size="small" type="link" onClick={() => openSkillTestTab(target.run_id)}>{target.score == null ? '未评分' : `${target.score.toFixed(0)}分`}</Button>
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>{formatDuration(target.duration_ms)}</Typography.Text>
                    </Space>
                  ) : '-'
                },
              },
              { title: 'Δ评分', dataIndex: 'score_delta', width: 100, render: (d: number | null) => deltaTag(d, false, (n) => n.toFixed(1)) },
            ]}
          />
          <Typography.Title level={5} style={{ marginTop: 16 }}>运行明细（每一次运行的分数）</Typography.Title>
          <Table<ComparisonRun>
            rowKey="run_id" size="small" dataSource={comp.data?.runs ?? []}
            pagination={{ pageSize: 10, hideOnSinglePage: true }}
            onRow={(r) => ({ onClick: () => openSkillTestTab(r.run_id, r.name), style: { cursor: 'pointer' } })}
            columns={[
              { title: '版本', dataIndex: 'version', width: 70, render: (v: number | null) => v == null ? '-' : <Tag color="purple">v{v}</Tag> },
              { title: '用例', dataIndex: 'case_name', render: (t: string) => t || '-' },
              { title: '状态', dataIndex: 'status', width: 90, render: (s: SkillTestStatus) => <Tag color={STATUS_META[s]?.color}>{STATUS_META[s]?.label ?? s}</Tag> },
              { title: '通过', dataIndex: 'verdict', width: 90, render: (v: SkillTestVerdict) => verdictTag(v) },
              { title: '分数', dataIndex: 'score', width: 110, render: (s: number | null, r) => scoreTag(s, r.scored_by) },
              { title: '耗时', dataIndex: 'duration_ms', width: 90, render: (d: number) => formatDuration(d) },
              { title: '时间', dataIndex: 'created_at', width: 150, render: (t: string) => formatTime(t) },
            ]}
          />
        </>
      )}
    </>
  )

  const settingsTab = (
    <Form form={settingsForm} layout="vertical" style={{ maxWidth: 640 }}>
      <Form.Item name="name" label="迭代名称"><Input /></Form.Item>
      <Form.Item name="description" label="描述"><Input.TextArea rows={2} /></Form.Item>
      <Form.Item name="template" label="任务模板" extra="占位符解析为工作区 inputs/ 内的入参文件路径；修改模板会影响跨版本可比性">
        <Input.TextArea rows={5} style={{ fontFamily: 'monospace', fontSize: 12 }} />
      </Form.Item>
      <Form.Item name="default_model" label="默认模型">
        <Select allowClear options={(modelSettings?.available_models ?? []).map((m) => ({ value: m, label: m }))} />
      </Form.Item>
      <Form.Item name="default_provider_id" label="默认 Provider">
        <Select allowClear options={providers.map((p) => ({ value: p.id, label: p.name }))} />
      </Form.Item>
      <Form.Item name="timeout_seconds" label="单用例超时（秒）"><InputNumber min={30} style={{ width: '100%' }} /></Form.Item>
      <Form.Item name="context_window" label="上下文窗口" extra="声明实例上下文窗口，同时作为自动压缩阈值；实际可用上限受模型真实窗口约束。发起运行时可按批次覆盖。">
        <Select
          allowClear
          placeholder="默认（跟随模型）"
          options={[
            { value: 200_000, label: '200K' },
            { value: 500_000, label: '500K' },
            { value: 1_000_000, label: '1M' },
          ]}
        />
      </Form.Item>
      <Typography.Title level={5}>AI 评判</Typography.Title>
      <Form.Item name="judge_enabled" label="启用自动评判" valuePropName="checked"><Switch /></Form.Item>
      <Form.Item name="judge_model" label="评判模型（缺省用运行模型）">
        <Select allowClear options={(modelSettings?.available_models ?? []).map((m) => ({ value: m, label: m }))} />
      </Form.Item>
      <Form.Item name="judge_provider_id" label="评判 Provider（缺省用运行 Provider）">
        <Select allowClear options={providers.map((p) => ({ value: p.id, label: p.name }))} />
      </Form.Item>
      <Form.Item name="judge_rubric" label="评判标准"><Input.TextArea rows={4} placeholder="留空使用内置标准（正确性/完整性/遵循指引/产物质量）" /></Form.Item>
      <Button type="primary" onClick={() => void saveSettings()}>保存设置</Button>
    </Form>
  )

  return (
    <div className="app-page app-page--fill instance-page">
      <div className="app-surface" style={{ padding: '8px 12px', marginBottom: 8 }}>
        <Space size={10} wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space size={8} wrap>
            <Button size="small" onClick={() => openSkillTestsTab()}>← 列表</Button>
            <ThunderboltOutlined style={{ color: '#722ed1' }} />
            <Typography.Text strong>{it.name}</Typography.Text>
            <Tag color="purple">v{versions[versions.length - 1]?.version ?? 1}</Tag>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {it.slug} · {it.param_keys.length} 入参 · {versions.length} 版本
            </Typography.Text>
          </Space>
          <Space size={6}>
            <Button size="small" icon={<ReloadOutlined />} onClick={() => void refresh()} />
            <Button size="small" type="primary" icon={<ThunderboltOutlined />} onClick={() => setRunOpen(true)}>发起运行</Button>
          </Space>
        </Space>
      </div>

      <div className="app-surface" style={{ flex: 1, minHeight: 0, padding: 12, overflow: 'auto' }}>
        <Tabs
          activeKey={tab}
          onChange={setTab}
          items={[
            { key: 'versions', label: '版本', children: versionsTab },
            { key: 'sets', label: '测试集', children: setsTab },
            { key: 'runs', label: '运行记录', children: runsTab },
            { key: 'comparison', label: '版本对比', children: comparisonTab },
            { key: 'settings', label: '设置', children: settingsTab },
          ]}
        />
      </div>

      <NewVersionModal open={newVersionOpen} iteration={it} latestText={latestText}
        onClose={() => setNewVersionOpen(false)} onCreated={() => void refresh()} />
      <RunBatchModal open={runOpen} iterationId={iterationId} versions={versions} testSets={detail.test_sets}
        onClose={() => setRunOpen(false)}
        onStarted={() => { setTab('runs'); void refresh(); void runsState.refresh() }} />
      <CaseEditorModal
        open={Boolean(caseEditor)} iterationId={iterationId}
        setId={caseEditor?.setId ?? ''} paramKeys={it.param_keys} editing={caseEditor?.editing ?? null}
        onClose={() => setCaseEditor(null)}
        onSaved={() => { void casesState.refresh(); void refresh() }} />

      <Modal title="新建测试集" open={newSetOpen} onCancel={() => setNewSetOpen(false)}
        onOk={async () => {
          if (!newSetName.trim()) { message.error('请输入名称'); return }
          try { await skillIterationApi.addSet(iterationId, { name: newSetName.trim() }); message.success('已创建'); setNewSetOpen(false); await refresh() }
          catch (err) { message.error(err instanceof Error ? err.message : '创建失败') }
        }}>
        <Input placeholder="测试集名称" value={newSetName} onChange={(e) => setNewSetName(e.target.value)} />
      </Modal>

      <Modal title="新增入参键" open={addKeysOpen} onCancel={() => setAddKeysOpen(false)}
        okText="新增" destroyOnHidden onOk={() => void addParamKeys()}>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          仅支持追加，不能重命名/删除；已有用例会自动补空值。运行前每个入参原样写入工作区 inputs/，模板中的 {'{{键名}}'} 与 {'{{params_json}}'} 均解析为文件路径。
        </Typography.Paragraph>
        <Select
          mode="tags"
          style={{ width: '100%' }}
          placeholder="输入键名后回车，可一次多个"
          value={newKeys}
          onChange={(v) => setNewKeys(v as string[])}
          open={false}
          tokenSeparators={[',', '，', ' ']}
        />
      </Modal>

      <VersionPreview
        iterationId={iterationId}
        version={preview}
        open={Boolean(preview)}
        onClose={() => setPreview(null)}
      />

      <Modal
        title={`产物文件 — ${artifactRun?.name ?? ''}`}
        open={Boolean(artifactRun)}
        onCancel={() => setArtifactRun(null)}
        footer={null}
        width={960}
        styles={{ body: { maxHeight: '74vh', overflow: 'auto', padding: '16px 24px' } }}
      >
        {artifactRun && <ArtifactViewer runId={artifactRun.id} />}
      </Modal>
    </div>
  )
}