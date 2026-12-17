import {
  Alert,
  App,
  Button,
  Descriptions,
  Modal,
  Space,
  Spin,
  Tabs,
  Tag,
  Typography,
} from 'antd'
import {
  ApartmentOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  CompressOutlined,
  DownloadOutlined,
  EditOutlined,
  ExperimentOutlined,
  ExportOutlined,
  FolderOpenOutlined,
  FullscreenOutlined,
  InfoCircleOutlined,
  NodeIndexOutlined,
  ReloadOutlined,
  StopOutlined,
} from '@ant-design/icons'
import { useEffect, useState } from 'react'

import { skillTestApi } from '@/api/skillTests'
import ArtifactViewer from '@/components/artifact-viewer'
import CompactionList from '@/components/compaction-list'
import MarkdownContent from '@/components/markdown-content'
import ManualScoreModal from '@/components/manual-score-modal'
import MessageLog from '@/components/message-log'
import SubagentStrip from '@/components/subagent-strip'
import TraceViewer from '@/components/trace-viewer'
import { useCompactions } from '@/hooks/useCompactions'
import { useSkillTestDetail } from '@/hooks/useSkillTestDetail'
import { useTasks } from '@/hooks/useTasks'
import { openInstanceTab, openSkillIterationTab, openSkillTestsTab, openSkillTestTab } from '@/store/appTabs'
import type { SkillTest, SkillTestStatus } from '@/types'
import { formatCost, formatDuration, formatTime, formatTokens } from '@/utils/format'
import { downloadTextFile } from '@/utils/download'

const STATUS_META: Record<SkillTestStatus, { color: string; label: string }> = {
  preparing: { color: 'default', label: '准备中' },
  running: { color: 'processing', label: '运行中' },
  succeeded: { color: 'success', label: '成功' },
  failed: { color: 'error', label: '失败' },
  timeout: { color: 'warning', label: '超时' },
  stopped: { color: 'default', label: '已停止' },
}

const TERMINAL = new Set(['succeeded', 'failed', 'timeout', 'stopped'])

/** 预览 SKILL.md 时剥掉 YAML frontmatter, 只渲染正文 (name/description 已在概览展示). */
function skillBody(text: string): string {
  return text.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, '')
}

/** 全量详情按需加载: 轮询视图不含入参/prompt/脚本输出等大字段. */
function FullDetailPlaceholder({
  loading,
  error,
  onRetry,
}: {
  loading: boolean
  error: string | null
  onRetry: () => void
}) {
  if (loading) {
    return (
      <div className="app-empty" style={{ padding: '32px 0' }}>
        <Spin />
        <div className="app-empty-title">加载完整详情…</div>
      </div>
    )
  }
  if (error) {
    return (
      <Alert
        type="error"
        showIcon
        message="完整详情加载失败"
        description={error}
        action={<Button size="small" onClick={onRetry}>重试</Button>}
      />
    )
  }
  return (
    <div style={{ padding: '24px 0', textAlign: 'center' }}>
      <Button onClick={onRetry}>加载完整详情</Button>
    </div>
  )
}

interface Props {
  runId: string
}

export default function SkillTestDetail({ runId }: Props) {
  const { message } = App.useApp()
  const { run, messages, loading, error, refresh, liveUsage, liveCost, liveTurns } =
    useSkillTestDetail(runId)
  const [infoOpen, setInfoOpen] = useState(false)
  const [skillPreviewOpen, setSkillPreviewOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [scoreOpen, setScoreOpen] = useState(false)
  const [traceOpen, setTraceOpen] = useState(false)
  const [artifactOpen, setArtifactOpen] = useState(false)
  const [compactionOpen, setCompactionOpen] = useState(false)
  const [subtaskOpen, setSubtaskOpen] = useState(false)

  // 全量详情只在打开「更多信息」时拉取: 轮询用轻量视图, 避免公网 MB 级响应超时
  const [fullRun, setFullRun] = useState<SkillTest | null>(null)
  const [fullLoading, setFullLoading] = useState(false)
  const [fullError, setFullError] = useState<string | null>(null)
  useEffect(() => {
    setFullRun(null)
    setFullError(null)
  }, [runId])

  const ensureFull = async () => {
    if (fullRun || fullLoading) return
    setFullLoading(true)
    try {
      setFullRun(await skillTestApi.get(runId))
      setFullError(null)
    } catch (err) {
      setFullError(err instanceof Error ? err.message : '加载完整详情失败')
    } finally {
      setFullLoading(false)
    }
  }

  const openInfo = () => {
    setInfoOpen(true)
    void ensureFull()
  }

  // 运行中: 从实例侧实时拉取压缩/子任务; 终态用运行记录里保存的快照
  const liveInstanceId = run?.status === 'running' ? (run.instance_id ?? undefined) : undefined
  const liveCompactions = useCompactions(liveInstanceId)
  const liveTasks = useTasks(liveInstanceId)

  const act = async (fn: () => Promise<unknown>, okMsg: string) => {
    setBusy(true)
    try {
      await fn()
      message.success(okMsg)
      await refresh()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '操作失败')
    } finally {
      setBusy(false)
    }
  }

  if (loading && !run) {
    return (
      <div className="app-page app-page--fill" style={{ display: 'grid', placeItems: 'center' }}>
        <Spin tip="加载测试运行…" />
      </div>
    )
  }
  if (error || !run) {
    return (
      <div className="app-page app-page--fill" style={{ padding: 24 }}>
        <Alert type="error" showIcon message="测试运行加载失败" description={error ?? '不存在'} />
        <Button style={{ marginTop: 12 }} onClick={() => openSkillTestsTab()}>
          返回列表
        </Button>
      </div>
    )
  }

  const terminal = TERMINAL.has(run.status)
  const meta = STATUS_META[run.status]
  const ev = run.evidence ?? {}
  // 运行中用实例快照的实时费用/轮数/token; 终态用 run 落账的最终值
  const cost = terminal ? run.cost_usd : (liveCost ?? run.cost_usd)
  const turns = terminal ? run.num_turns : (liveTurns ?? run.num_turns)
  const tokenTotal = liveUsage
    ? liveUsage.input_tokens + liveUsage.output_tokens
    : (run.input_tokens + run.output_tokens) || null
  const compactionItems = terminal ? (ev.compactions ?? []) : liveCompactions.items
  const compactionCount = terminal ? (ev.compaction_count ?? compactionItems.length) : liveCompactions.count
  const subtaskItems = terminal ? (ev.subtasks ?? []) : liveTasks.tasks
  const subtaskCount = terminal ? (ev.subtask_count ?? subtaskItems.length) : subtaskItems.length

  return (
    <div className="app-page app-page--fill instance-page">
      {/* 紧凑顶栏: 状态/判定/费用/操作, 把垂直空间让给日志 */}
      <div className="app-surface" style={{ padding: '8px 12px', marginBottom: 8 }}>
        <Space size={10} wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space size={8} wrap>
            <Button size="small" onClick={() => (run.iteration_id ? openSkillIterationTab(run.iteration_id, run.name) : openSkillTestsTab())}>
              ← {run.iteration_id ? '迭代' : '列表'}
            </Button>
            <ExperimentOutlined style={{ color: '#722ed1' }} />
            <Typography.Text strong>{run.name}</Typography.Text>
            <Tag color={meta?.color}>{meta?.label ?? run.status}</Tag>
            <Tag color={run.verdict === 'pass' ? 'success' : run.verdict === 'fail' ? 'error' : 'default'}>
              {run.verdict === 'pass' ? '通过' : run.verdict === 'fail' ? '未通过' : '待判定'}
            </Tag>
            {run.score != null && (
              <Tag color={run.score >= 85 ? 'success' : run.score >= 60 ? 'warning' : 'error'}>
                {run.score.toFixed(0)} 分{run.scored_by === 'manual' ? '·人工' : '·AI'}
              </Tag>
            )}
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {run.skill_slug} · {formatCost(cost)} · {turns} 轮
              {tokenTotal != null ? ` · Token ${formatTokens(tokenTotal)}` : ''}
              {run.duration_ms ? ` · ${formatDuration(run.duration_ms)}` : ''}
            </Typography.Text>
          </Space>
          <Space size={6} wrap>
            {terminal ? (
              <>
                <Button
                  size="small"
                  icon={<CheckCircleOutlined />}
                  loading={busy}
                  type={run.verdict === 'pass' ? 'primary' : 'default'}
                  onClick={() => void act(() => skillTestApi.setVerdict(run.id, 'pass'), '已判定通过')}
                >
                  通过
                </Button>
                <Button
                  size="small"
                  danger
                  icon={<CloseCircleOutlined />}
                  loading={busy}
                  type={run.verdict === 'fail' ? 'primary' : 'default'}
                  onClick={() => void act(() => skillTestApi.setVerdict(run.id, 'fail'), '已判定未通过')}
                >
                  未通过
                </Button>
                <Button
                  size="small"
                  icon={<ReloadOutlined />}
                  loading={busy}
                  onClick={() =>
                    void act(async () => {
                      const next = await skillTestApi.rerun(run.id)
                      openSkillTestTab(next.id, next.name)
                    }, '已发起重跑')
                  }
                >
                  重跑
                </Button>
                <Button size="small" icon={<EditOutlined />} onClick={() => setScoreOpen(true)}>
                  评分
                </Button>
                {run.iteration_id && (
                  <Button
                    size="small"
                    loading={busy}
                    onClick={() => void act(() => skillTestApi.judge(run.id), '已发起 AI 评判')}
                  >
                    AI 评判
                  </Button>
                )}
              </>
            ) : (
              <Button
                size="small"
                danger
                icon={<StopOutlined />}
                loading={busy}
                onClick={() => void act(() => skillTestApi.stop(run.id), '已停止')}
              >
                停止
              </Button>
            )}
            <Button size="small" icon={<NodeIndexOutlined />} onClick={() => setTraceOpen(true)}>
              执行过程
            </Button>
            <Button size="small" icon={<CompressOutlined />} onClick={() => setCompactionOpen(true)}>
              压缩{compactionCount ? ` (${compactionCount})` : ''}
            </Button>
            <Button size="small" icon={<ApartmentOutlined />} onClick={() => setSubtaskOpen(true)}>
              子任务{subtaskCount ? ` (${subtaskCount})` : ''}
            </Button>
            <Button size="small" icon={<FolderOpenOutlined />} onClick={() => setArtifactOpen(true)}>
              产物{run.evidence?.artifacts?.length ? ` (${run.evidence.artifacts.length})` : ''}
            </Button>
            <Button size="small" icon={<InfoCircleOutlined />} onClick={openInfo}>
              更多信息
            </Button>
            {run.instance_id && (
              <Button
                size="small"
                icon={<ExportOutlined />}
                onClick={() => openInstanceTab(run.instance_id as string, run.name)}
              >
                实例详情
              </Button>
            )}
          </Space>
        </Space>
      </div>

      {run.warnings?.length > 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 8 }}
          message={run.warnings.join('；')}
        />
      )}
      {run.error && (
        <Alert type="error" showIcon style={{ marginBottom: 8 }} message={run.error} />
      )}

      {/* 日志工作区占满剩余高度 */}
      <div className="app-surface" style={{ flex: 1, minHeight: 0, padding: 8 }}>
        {run.status === 'preparing' && messages.length === 0 ? (
          <div className="app-empty">
            <Spin />
            <div className="app-empty-title">准备工作区并启动实例…</div>
          </div>
        ) : (
          <MessageLog messages={messages} loading={loading} variant="current" />
        )}
      </div>

      <Modal
        title="更多信息"
        open={infoOpen}
        onCancel={() => setInfoOpen(false)}
        footer={null}
        width={800}
      >
        <Tabs
          defaultActiveKey="overview"
          items={[
            {
              key: 'overview',
              label: '概览',
              children: (
                <Descriptions column={1} size="small" bordered>
                  <Descriptions.Item label="Skill">{run.skill_name}（{run.skill_slug}）</Descriptions.Item>
                  <Descriptions.Item label="来源">{run.skill_source === 'library' ? '技能库' : '粘贴文本'}</Descriptions.Item>
                  <Descriptions.Item label="模型">{run.model ?? '系统默认'}</Descriptions.Item>
                  <Descriptions.Item label="上下文窗口">
                    {run.context_window ? `${run.context_window.toLocaleString()} tokens` : '未设置（跟随模型窗口）'}
                  </Descriptions.Item>
                  <Descriptions.Item label="实例">
                    {run.instance_id ? (
                      <Button
                        type="link"
                        size="small"
                        style={{ padding: 0, height: 'auto' }}
                        onClick={() => openInstanceTab(run.instance_id as string, run.name)}
                      >
                        {run.instance_id}
                      </Button>
                    ) : (
                      '-'
                    )}
                  </Descriptions.Item>
                  <Descriptions.Item label="工作区">{run.workspace_path}</Descriptions.Item>
                  <Descriptions.Item label="创建">{formatTime(run.created_at)}</Descriptions.Item>
                  <Descriptions.Item label="开始">{formatTime(run.started_at)}</Descriptions.Item>
                  <Descriptions.Item label="结束">{formatTime(run.finished_at)}</Descriptions.Item>
                  <Descriptions.Item label="skill 已加载">{ev.skill_loaded ? '是' : '否'}</Descriptions.Item>
                  <Descriptions.Item label="skill 被调用">{ev.skill_invoked ? '是' : '否'}</Descriptions.Item>
                  <Descriptions.Item label="result">{ev.result_subtype ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="产物文件">
                    {ev.artifacts?.length ? ev.artifacts.join('、') : '无'}
                  </Descriptions.Item>
                  <Descriptions.Item label="Token">{formatTokens(run.input_tokens + run.output_tokens)}</Descriptions.Item>
                  <Descriptions.Item label="耗时">{formatDuration(run.duration_ms)}</Descriptions.Item>
                  <Descriptions.Item label="版本">{run.version_id ?? '-'}</Descriptions.Item>
                  <Descriptions.Item label="用例">{run.case_id ?? '-'}</Descriptions.Item>
                </Descriptions>
              ),
            },
            {
              key: 'task',
              label: '入参与任务',
              children: fullRun ? (
                <>
                  <Typography.Title level={5} style={{ marginTop: 0 }}>入参</Typography.Title>
                  <pre style={preStyle}>{JSON.stringify(fullRun.params, null, 2)}</pre>
                  <Typography.Title level={5}>渲染后的任务</Typography.Title>
                  <pre style={{ ...preStyle, maxHeight: 320 }}>{fullRun.rendered_prompt}</pre>
                </>
              ) : (
                <FullDetailPlaceholder
                  loading={fullLoading || (!fullError && !fullRun)}
                  error={fullError}
                  onRetry={() => void ensureFull()}
                />
              ),
            },
            {
              key: 'scripts',
              label: '脚本调用',
              children: fullRun ? (
                (fullRun.evidence?.script_calls?.length ?? 0) > 0 ? (
                  <>
                    {fullRun.evidence?.script_calls?.map((c, i) => (
                      <div key={i} style={{ marginBottom: 12 }}>
                        <Space size={6} style={{ marginBottom: 4 }}>
                          <Tag color={c.is_error ? 'error' : 'success'}>{c.is_error ? '错误' : '正常'}</Tag>
                          <Typography.Text code style={{ fontSize: 12 }}>{c.command}</Typography.Text>
                        </Space>
                        <pre style={preStyle}>{c.output ?? ''}</pre>
                      </div>
                    ))}
                  </>
                ) : (
                  <Typography.Text type="secondary">本次运行没有脚本调用</Typography.Text>
                )
              ) : (
                <FullDetailPlaceholder
                  loading={fullLoading || (!fullError && !fullRun)}
                  error={fullError}
                  onRetry={() => void ensureFull()}
                />
              ),
            },
            {
              key: 'skill',
              label: 'SKILL.md',
              children: (
                <>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {run.skill_slug} · Markdown 预览
                    </Typography.Text>
                    <Space size={6}>
                      <Button
                        size="small"
                        icon={<DownloadOutlined />}
                        onClick={() => downloadTextFile(`${run.skill_slug || 'SKILL'}.md`, run.skill_text)}
                      >
                        下载
                      </Button>
                      <Button size="small" icon={<FullscreenOutlined />} onClick={() => setSkillPreviewOpen(true)}>
                        全屏预览
                      </Button>
                    </Space>
                  </div>
                  <div style={mdBoxStyle}>
                    <MarkdownContent content={skillBody(run.skill_text)} />
                  </div>
                </>
              ),
            },
            {
              key: 'score',
              label: '评分',
              children: (
                <>
                  <Descriptions column={1} size="small" bordered>
                    <Descriptions.Item label="评分">{run.score ?? '未评分'}</Descriptions.Item>
                    <Descriptions.Item label="来源">
                      {run.scored_by === 'manual' ? '人工' : run.scored_by === 'ai' ? 'AI 评委' : '-'}
                    </Descriptions.Item>
                    <Descriptions.Item label="评语">{run.score_reason || '-'}</Descriptions.Item>
                    <Descriptions.Item label="评判时间">{formatTime(run.judged_at)}</Descriptions.Item>
                  </Descriptions>
                  {run.judge_error && (
                    <Alert type="warning" showIcon style={{ marginTop: 8 }} message={run.judge_error} />
                  )}
                  <Typography.Title level={5} style={{ marginTop: 12 }}>最终输出</Typography.Title>
                  {fullRun ? (
                    <pre style={{ ...preStyle, maxHeight: 320 }}>{fullRun.final_output || '-'}</pre>
                  ) : (
                    <FullDetailPlaceholder
                      loading={fullLoading || (!fullError && !fullRun)}
                      error={fullError}
                      onRetry={() => void ensureFull()}
                    />
                  )}
                </>
              ),
            },
          ]}
        />
      </Modal>

      <Modal
        title={`SKILL.md — ${run.skill_name}`}
        open={skillPreviewOpen}
        onCancel={() => setSkillPreviewOpen(false)}
        footer={null}
        width="100vw"
        style={{ top: 0, margin: 0, maxWidth: '100vw' }}
        styles={{
          container: { height: '100vh', borderRadius: 0, padding: 0 },
          header: { padding: '12px 24px', margin: 0 },
          body: { height: 'calc(100vh - 56px)', overflow: 'auto', padding: '16px 32px' },
        }}
      >
        <MarkdownContent content={skillBody(run.skill_text)} />
      </Modal>

      <ManualScoreModal
        open={scoreOpen}
        run={run}
        onClose={() => setScoreOpen(false)}
        onSaved={() => void refresh()}
      />

      <Modal
        title="执行过程 · Trace"
        open={traceOpen}
        onCancel={() => setTraceOpen(false)}
        footer={null}
        width={920}
        styles={{ body: { maxHeight: '72vh', overflow: 'auto', padding: '16px 24px' } }}
      >
        {traceOpen && <TraceViewer runId={run.id} />}
      </Modal>

      <Modal
        title="产物文件"
        open={artifactOpen}
        onCancel={() => setArtifactOpen(false)}
        footer={null}
        width={960}
        styles={{ body: { maxHeight: '74vh', overflow: 'auto', padding: '16px 24px' } }}
      >
        {artifactOpen && <ArtifactViewer runId={run.id} />}
      </Modal>

      <Modal
        title={`上下文压缩记录${compactionCount ? `（${compactionCount} 次）` : ''}`}
        open={compactionOpen}
        onCancel={() => setCompactionOpen(false)}
        footer={null}
        width={920}
        styles={{ body: { maxHeight: '74vh', overflow: 'auto', padding: '16px 24px' } }}
      >
        <CompactionList
          items={compactionItems}
          count={compactionCount}
          compacting={!terminal && liveCompactions.compacting}
          startedAt={!terminal ? liveCompactions.startedAt : null}
          loading={!terminal && liveCompactions.loading}
          error={!terminal ? liveCompactions.error : null}
        />
      </Modal>

      <Modal
        title={`子任务${subtaskCount ? `（${subtaskCount} 个）` : ''}`}
        open={subtaskOpen}
        onCancel={() => setSubtaskOpen(false)}
        footer={null}
        width={920}
        styles={{ body: { maxHeight: '74vh', overflow: 'auto', padding: '16px 24px' } }}
      >
        {terminal && ev.subagent_stats && (
          <details style={{ marginBottom: 12 }}>
            <summary style={{ cursor: 'pointer', fontSize: 12, color: 'var(--t-dim)' }}>
              本轮子 agent 聚合用量
            </summary>
            <pre style={preStyle}>{JSON.stringify(ev.subagent_stats, null, 2)}</pre>
          </details>
        )}
        <SubagentStrip
          tasks={subtaskItems}
          loading={!terminal && liveTasks.loading}
          error={!terminal ? liveTasks.error : null}
        />
      </Modal>
    </div>
  )
}

const preStyle: React.CSSProperties = {
  background: 'var(--t-panel2)',
  border: '1px solid var(--t-border)',
  borderRadius: 6,
  padding: 10,
  fontSize: 12,
  maxHeight: 240,
  overflow: 'auto',
  whiteSpace: 'pre-wrap',
  color: 'var(--t-muted)',
}

const mdBoxStyle: React.CSSProperties = {
  maxHeight: '58vh',
  overflow: 'auto',
  border: '1px solid var(--t-border)',
  borderRadius: 8,
  padding: 16,
  background: 'var(--t-panel)',
}