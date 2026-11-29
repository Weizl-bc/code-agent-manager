import {
  Alert,
  App,
  Button,
  Input,
  Modal,
  Popconfirm,
  Select,
  Skeleton,
  Space,
  Tabs,
  Tag,
  Typography,
} from 'antd'
import axios from 'axios'
import {
  ArrowLeftOutlined,
  BranchesOutlined,
  ClockCircleOutlined,
  DeleteOutlined,
  InfoCircleOutlined,
  PictureOutlined,
  ReloadOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SendOutlined,
  SettingOutlined,
  StopOutlined,
  SyncOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import ApprovalCard from '@/components/approval-card'
import CompactionList from '@/components/compaction-list'
import ContextUsagePanel from '@/components/context-usage-panel'
import InstanceSkillsCard from '@/components/instance-skills-card'
import MessageLog from '@/components/message-log'
import { splitRounds } from '@/components/message-log'
import PageHeader from '@/components/page-header'
import SkillCommandChips from '@/components/skill-command-chips'
import StatusBadge from '@/components/status-badge'
import SubagentStrip from '@/components/subagent-strip'
import { instanceApi } from '@/api/instances'
import { messageApi } from '@/api/messages'
import { settingsApi } from '@/api/settings'
import { useApprovals } from '@/hooks/useApprovals'
import { useCompactions } from '@/hooks/useCompactions'
import { useModelSettings } from '@/hooks/useModelSettings'
import { usePolling } from '@/hooks/usePolling'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import { useTasks } from '@/hooks/useTasks'
import { closeInstanceTab } from '@/store/appTabs'
import { useInstanceStore } from '@/store/instanceStore'
import type {
  ChatMessage,
  ImageAttachment,
  PermissionMode,
  ProviderListResponse,
  ResolveApprovalBody,
  SendMessageMode,
} from '@/types'
import { isQuestionApproval } from '@/utils/approvalQuestions'
import { formatCost, formatTime, formatTokens } from '@/utils/format'
import { leadingSkillSlug, toggleSkillToken } from '@/utils/skillToken'
import type { TextAreaRef } from 'antd/es/input/TextArea'

const PERMISSION_OPTIONS: { value: PermissionMode; label: string }[] = [
  { value: 'plan', label: 'plan' },
  { value: 'default', label: 'default' },
  { value: 'auto', label: 'auto' },
  { value: 'acceptEdits', label: 'acceptEdits' },
  { value: 'bypass', label: 'bypass' },
]

/** 审批提交后的提示文案: 问询类 (AskUserQuestion) 与工具授权分开措辞 */
const RESOLVE_TEXT = {
  allow: { tool: '已允许工具调用', question: '已提交答案' },
  deny: { tool: '已拒绝工具调用', question: '已拒绝回答' },
} as const

/** 首屏消息窗口: 只拉最近 N 条, 避免老实例挂载时一次灌入全部历史 */
const FIRST_PAGE = 200
/** 内存窗口上限: 长会话里增量累积也封顶, DOM 与内存不随轮次无限增长 */
const MAX_WINDOW = 600

export default function InstanceDetail({ instanceId }: { instanceId: string }) {
  const id = instanceId
  const { message, modal } = App.useApp()
  const restartInstance = useInstanceStore((s) => s.restartInstance)
  const purgeInstance = useInstanceStore((s) => s.purgeInstance)

  // 实例快照轮询 (5s): 状态/会话信息/费用
  const {
    data: instance,
    error: instanceError,
    loading,
    refresh: refreshInstance,
  } = usePolling(() => instanceApi.get(id ?? ''), 5_000, Boolean(id))

  // 挂起审批轮询 (5s)
  const { approvals, error: approvalsError, refresh: refreshApprovals } = useApprovals(id)

  // 子 agent 任务轮询 (4s)
  const { tasks, activeCount, error: tasksError, loading: tasksLoading } = useTasks(id)

  // 上下文压缩历史 (10s; 压缩中/完成后由实例快照的 compacting/count 驱动展示)
  const {
    items: compactions,
    count: compactionTotal,
    error: compactionsError,
    loading: compactionsLoading,
  } = useCompactions(id)
  const compacting = instance?.compacting ?? false
  const compactionCount = Math.max(instance?.compaction_count ?? 0, compactionTotal)

  // 可选模型档位 (系统设置; 挂载即拉取)
  const { settings: modelSettings } = useModelSettings()
  // 后端强校验非空模型, 没有"自动/默认"档位; 可用模型清单即下拉选项。
  // 实例可能运行在已移出清单的档位上 — 保留当前值选项, 避免 Select 显示空。
  const modelOptions = (() => {
    const base = modelSettings?.available_models ?? []
    const cur = instance?.model
    const list = cur && !base.includes(cur) ? [cur, ...base] : [...base]
    return list.map((m) => ({ value: m, label: m }))
  })()

  // Claude Code 连接配置 (Provider): 详情页可直接切换, 在运行的实例会就地重启生效
  const [providers, setProviders] = useState<ProviderListResponse | null>(null)
  const [providerSwitching, setProviderSwitching] = useState(false)
  useEffect(() => {
    let cancelled = false
    settingsApi
      .listProviders()
      .then((data) => {
        if (!cancelled) setProviders(data)
      })
      .catch(() => {
        /* 列表拉取失败不阻断详情页; 无配置时展示"未配置" */
      })
    return () => {
      cancelled = true
    }
  }, [])
  const providerOptions = useMemo(() => {
    const list = providers?.providers ?? []
    const mapped = list.map((p) => ({
      value: p.id,
      label: p.id === providers?.active_id ? `${p.name} (默认)` : p.name,
    }))
    // 绑定项已从设置里删除时仍显示其记录值, 避免下拉空白
    const current = instance?.provider_id
    if (current && !list.some((p) => p.id === current)) {
      mapped.unshift({ value: current, label: instance?.provider_name ?? current })
    }
    return mapped
  }, [providers, instance?.provider_id, instance?.provider_name])

  // 对话消息轮询 (3s): 首屏走 tail 窗口, 之后按 after 游标增量追加
  const [messages, setMessages] = useState<ChatMessage[]>([])
  // 技能挂载以弹窗展示: 顶部按钮触发, 关闭即卸载内容 (destroyOnHidden)
  const [skillsCardOpen, setSkillsCardOpen] = useState(false)
  // 顶部信息栏: 常驻只展示 模型/权限模式/项目路径; 其余字段收进"查看更多", 默认折叠
  const [moreInfoOpen, setMoreInfoOpen] = useState(false)
  const lastSeqRef = useRef(0)
  // 在途守卫: 上一次请求未回时跳过本 tick, 不给慢请求叠罗汉
  const inFlightRef = useRef(false)
  // 实例代际: 切换实例后迟到的旧响应按代际号丢弃, 不污染新实例的消息流
  const epochRef = useRef(0)

  const loadMessages = useCallback(async () => {
    if (!id || inFlightRef.current) return
    inFlightRef.current = true
    const epoch = epochRef.current
    try {
      // 首拉 (游标为 0) 用 tail 限体量; 有游标后一律增量, 此时 tail 已被后端忽略
      const next =
        lastSeqRef.current === 0
          ? await messageApi.list(id, 0, undefined, FIRST_PAGE)
          : await messageApi.list(id, lastSeqRef.current)
      if (epoch !== epochRef.current) return // 已切实例: 丢弃迟到响应
      if (next.length > 0) {
        // 后端按 seq 升序返回, 末条即最新; 取 max 防御乱序/回退
        lastSeqRef.current = Math.max(lastSeqRef.current, next[next.length - 1].seq)
        // seq 全局单调递增, 按 seq 去重保持幂等 (StrictMode 并发首拉/重试不会重复追加)
        setMessages((prev) => {
          const known = new Set(prev.map((m) => m.seq))
          const fresh = next.filter((m) => !known.has(m.seq))
          if (!fresh.length) return prev
          const merged = [...prev, ...fresh]
          // 只保留最近 MAX_WINDOW 条: 更早的消息已滚出视野, 交给 next 次首屏窗口按需重拉
          return merged.length > MAX_WINDOW ? merged.slice(merged.length - MAX_WINDOW) : merged
        })
      }
    } finally {
      // 代际已变时不要把新实例请求的锁提前释放
      if (epoch === epochRef.current) inFlightRef.current = false
    }
  }, [id])

  useEffect(() => {
    epochRef.current += 1
    inFlightRef.current = false
    lastSeqRef.current = 0
    setMessages([])
    if (!id) return
    void loadMessages().catch(() => {})
    const timer = setInterval(() => {
      void loadMessages().catch(() => {})
    }, 3_000)
    return () => clearInterval(timer)
  }, [id, loadMessages])

  // 历史轮次 = 全部轮次 - 当前轮 (最后一轮视为进行中的当前对话)
  const historyCount = useMemo(() => Math.max(0, splitRounds(messages).length - 1), [messages])

  // ------------------------------------------------------------ 操作

  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [sendChoiceOpen, setSendChoiceOpen] = useState(false)
  const [cancelingQueued, setCancelingQueued] = useState<string | null>(null)
  /** 当前待发送的图片附件 (base64 数据, 不含 data: 前缀) */
  const [attachedImages, setAttachedImages] = useState<ImageAttachment[]>([])
  const fileInputRef = useRef<HTMLInputElement>(null)
  /** 当前轮进行中 (含等待审批): 发送按钮切停止, 有输入时先选择排队/引导 */
  const running = instance?.conversation_active ?? false
  const starting = instance?.status === 'starting'
  const queuedMessages = instance?.queued_messages ?? []

  // 调用技能选择器 (输入框上方): 库清单只用于标签与悬浮说明, 能力范围以实例挂载为准。
  const { items: skillLibrary } = useSkillLibrary()
  const mountedSkills = instance?.skills ?? []
  // 选中态从消息开头解析, 不另存: 手敲/删除令牌都会即时反映到高亮
  const activeSkill = leadingSkillSlug(draft, mountedSkills)

  // 点标签后把光标送到末尾, 让用户接着写参数 (令牌已在最前)
  const draftRef = useRef<TextAreaRef>(null)
  const [focusTick, setFocusTick] = useState(0)
  useEffect(() => {
    if (!focusTick) return
    const textarea = draftRef.current?.resizableTextArea?.textArea
    draftRef.current?.focus()
    const end = textarea?.value.length ?? 0
    textarea?.setSelectionRange(end, end)
  }, [focusTick])

  const handleToggleSkill = (slug: string) => {
    setDraft((prev) => toggleSkillToken(prev, slug, mountedSkills))
    setFocusTick((n) => n + 1)
  }

  const sendText = async (mode: SendMessageMode) => {
    const text = draft.trim()
    if (
      (!text && attachedImages.length === 0) ||
      !id ||
      sending ||
      stopping ||
      starting
    ) {
      return
    }
    setSending(true)
    try {
      await instanceApi.sendMessage(id, text, mode, attachedImages.length > 0 ? attachedImages : undefined)
      setDraft('')
      setAttachedImages([])
      if (mode === 'queue') message.success('已加入排队，当前轮结束后自动发送')
      else if (mode === 'steer') message.success('已中断当前轮并发送指令')
      else message.success('指令已发送')
      await Promise.all([
        refreshInstance(),
        mode === 'steer' ? refreshApprovals() : Promise.resolve(),
      ])
    } catch (err) {
      message.error(err instanceof Error ? err.message : '发送失败')
    } finally {
      setSending(false)
    }
  }

  /** 运行中有输入时先让用户选择排队/直接引导; 空闲时直接发送 */
  const handleSendClick = () => {
    if (
      (!draft.trim() && attachedImages.length === 0) ||
      !id ||
      sending ||
      stopping ||
      starting
    ) {
      return
    }
    if (running) {
      setSendChoiceOpen(true)
      return
    }
    void sendText('send')
  }

  // ------------------------------------------------------------ 图片处理

  const decodeBase64Image = (file: File): Promise<ImageAttachment> =>
    new Promise((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => {
        const dataUrl = reader.result as string
        // data:image/png;base64,iVBOR...
        const commaIndex = dataUrl.indexOf(',')
        const header = dataUrl.slice(0, commaIndex)
        const mt = /data:(image\/[a-z]+);/.exec(header)?.[1] ?? 'image/png'
        const data = dataUrl.slice(commaIndex + 1)
        resolve({ data, media_type: mt })
      }
      reader.onerror = () => reject(new Error('图片读取失败'))
      reader.readAsDataURL(file)
    })

  const addImages = async (files: FileList | File[]) => {
    const items: ImageAttachment[] = []
    for (const f of files) {
      try {
        items.push(await decodeBase64Image(f))
      } catch {
        message.warning(`${f.name ?? '图片'} 读取失败`)
      }
    }
    if (items.length > 0) setAttachedImages((prev) => [...prev, ...items])
  }

  const handlePaste = (e: React.ClipboardEvent) => {
    const items = e.clipboardData?.items
    if (!items) return
    const files: File[] = []
    for (let i = 0; i < items.length; i++) {
      if (items[i].type.startsWith('image/')) {
        const file = items[i].getAsFile()
        if (file) files.push(file)
      }
    }
    if (files.length > 0) {
      e.preventDefault()
      void addImages(files)
    }
  }

  const handleFileSelect = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files
    if (files && files.length > 0) void addImages(files)
    // reset so the same file reselected triggers onChange
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const handleRemoveImage = (index: number) => {
    setAttachedImages((prev) => prev.filter((_, i) => i !== index))
  }

  const handleStopClick = () => {
    if (!id || stopping) return
    modal.confirm({
      title: '确认停止当前轮会话？',
      content: (
        <Space direction="vertical" size={4}>
          <Typography.Text>
            将中断本轮对话和进行中的工具调用，已经产生的修改不会回滚。
          </Typography.Text>
          <Typography.Text type="secondary">
            只停止本轮，实例进程与会话上下文都会保留，可以继续发送新指令。
          </Typography.Text>
          {queuedMessages.length > 0 && (
            <Typography.Text type="secondary">
              停止后，排队中的 {queuedMessages.length} 条消息会继续按序发送。
            </Typography.Text>
          )}
        </Space>
      ),
      okText: '停止',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        setStopping(true)
        try {
          await instanceApi.interrupt(id)
          message.success('已请求停止当前轮')
          await Promise.all([refreshInstance(), refreshApprovals()])
        } catch (err) {
          message.error(err instanceof Error ? err.message : '停止失败')
        } finally {
          setStopping(false)
        }
      },
    })
  }

  const handleCancelQueued = async (messageId: string) => {
    if (!id || cancelingQueued) return
    setCancelingQueued(messageId)
    try {
      await instanceApi.cancelQueuedMessage(id, messageId)
      message.success('已取消排队消息')
      await refreshInstance()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '取消失败')
    } finally {
      setCancelingQueued(null)
    }
  }

  const [permSwitching, setPermSwitching] = useState(false)
  const handlePermissionChange = async (value: PermissionMode) => {
    if (!id) return
    setPermSwitching(true)
    try {
      await instanceApi.setPermissionMode(id, value)
      message.success(`权限模式已切换为 ${value}`)
    } catch (err) {
      message.error(err instanceof Error ? err.message : '切换失败')
    } finally {
      setPermSwitching(false)
    }
  }

  // 模型热切换: 以 CLI 裁决为准 — 只有确认成功才 200; 拒绝(502)/超时(504)等在
  // axios 异常分支处理。请求期间/失败后下拉框回弹 (value 由服务端快照驱动, 无乐观写)。
  const [modelSwitching, setModelSwitching] = useState(false)
  const handleModelChange = async (value: string) => {
    if (!id || modelSwitching) return
    setModelSwitching(true)
    try {
      const res = await instanceApi.setModel(id, value)
      message.success(`模型已切换为 ${res.model ?? value}`)
    } catch (err) {
      // 504 特判: CLI 超时未裁决 ≠ 失败 — 在途登记保留, 迟到的裁决仍会落账
      const status = axios.isAxiosError(err) ? err.response?.status : undefined
      if (status === 504) {
        message.warning(err instanceof Error ? err.message : 'CLI 未在时限内确认切换')
      } else {
        message.error(err instanceof Error ? err.message : '切换失败')
      }
    } finally {
      setModelSwitching(false)
      await refreshInstance() // 立即补拉, 下拉框与服务端真值收敛 (含迟到裁决场景)
    }
  }

  const handleRestart = async () => {
    if (!id) return
    try {
      await restartInstance(id)
      message.success('已发起重启')
      await refreshInstance()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '重启失败')
    }
  }

  // Provider 切换: 后端在进程运行时就地重启以注入新环境变量, 故先确认再切
  const handleProviderChange = async (value: string | null) => {
    if (!id || providerSwitching) return
    if ((value ?? null) === (instance?.provider_id ?? null)) return
    const wasRunning =
      instance != null && instance.status !== 'stopped' && instance.status !== 'crashed'
    setProviderSwitching(true)
    message.open({
      key: 'provider',
      type: 'loading',
      content: wasRunning ? '正在重启实例以应用配置…' : '正在保存配置…',
      duration: 0,
    })
    try {
      const updated = await instanceApi.setProvider(id, value)
      const label = updated.provider_name ? `「${updated.provider_name}」` : '进程环境'
      message.open({
        key: 'provider',
        type: 'success',
        content: wasRunning
          ? `已切换为 ${label}, 实例已重启 (CLI 为全新会话)`
          : `已切换为 ${label}, 下次启动生效`,
        duration: 4,
      })
    } catch (err) {
      message.open({
        key: 'provider',
        type: 'error',
        content: err instanceof Error ? err.message : '切换配置失败',
        duration: 5,
      })
    } finally {
      setProviderSwitching(false)
      await refreshInstance()
    }
  }

  const confirmProviderChange = (value: string | null) => {
    const running =
      instance != null && instance.status !== 'stopped' && instance.status !== 'crashed'
    modal.confirm({
      title: '切换 Claude Code 配置?',
      content: running ? (
        <div>
          实例将就地重启以注入新的连接配置: CLI 侧为
          <strong>全新会话 (无 resume)</strong>, 管理侧消息日志保留。
        </div>
      ) : (
        '实例当前未运行, 切换将在下次启动时生效。'
      ),
      okText: running ? '切换并重启' : '切换',
      onOk: () => handleProviderChange(value),
    })
  }

  const handlePurge = async () => {
    if (!id) return
    try {
      await purgeInstance(id)
      message.success('已彻底删除')
      closeInstanceTab(id)
    } catch (err) {
      message.error(err instanceof Error ? err.message : '删除失败')
    }
  }

  const handleResolve = async (requestId: string, body: ResolveApprovalBody) => {
    if (!id) return
    await instanceApi.resolveApproval(id, requestId, body)
    // 问询类审批 (AskUserQuestion) 提交的是答案而非授权, 文案要分开
    const isQuestion = approvals.some(
      (a) => a.request_id === requestId && isQuestionApproval(a),
    )
    message.success(RESOLVE_TEXT[body.behavior][isQuestion ? 'question' : 'tool'])
    await refreshApprovals()
  }

  // ------------------------------------------------------------ 渲染

  if (!instance) {
    if (instanceError) {
      return (
        <div className="app-page">
          <PageHeader
            icon={<RobotOutlined />}
            title="实例详情"
            description={id ? `#${id}` : '加载实例信息'}
          />
          <div className="app-surface detail-error-surface">
            <Alert
              type="error"
              showIcon
              title="加载实例失败"
              description={instanceError}
              action={<Button onClick={() => closeInstanceTab(id)}>关闭标签</Button>}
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

  const headerTone =
    instance.status === 'running'
      ? 'green'
      : instance.status === 'waiting_approval'
        ? 'orange'
        : instance.status === 'crashed'
          ? 'red'
          : 'blue'

  return (
    <div className="app-page app-page--fill detail-page">
      <PageHeader
        icon={<RobotOutlined />}
        tone={headerTone}
        crumb={`~/instances/${id} $ attach`}
        title={
          <>
            {instance.name}
            <StatusBadge status={instance.status} />
            {compacting && (
              <Tag color="processing" icon={<SyncOutlined spin />}>
                上下文压缩中
              </Tag>
            )}
          </>
        }
        description={
          <span className="detail-subline">
            <span className="detail-id">#{instance.id}</span>
            {instance.conversation_active && (
              <>
                <span className="detail-sep" />
                <span className="detail-turn">
                  <SyncOutlined spin /> {instance.turn_activity}
                </span>
              </>
            )}
          </span>
        }
        extra={
          <>
            <Button icon={<ArrowLeftOutlined />} onClick={() => closeInstanceTab(id)}>
              关闭
            </Button>
            <Button
              type="primary"
              icon={<SettingOutlined />}
              onClick={() => setSkillsCardOpen(true)}
            >
              管理技能挂载
            </Button>
            <Popconfirm
              title="确认重启该实例？"
              description="重启会结束当前会话并启动新会话,未保存上下文将丢失"
              okText="重启"
              okButtonProps={{ danger: true }}
              cancelText="取消"
              onConfirm={() => void handleRestart()}
            >
              <Button icon={<ReloadOutlined />} danger disabled={starting}>
                重启
              </Button>
            </Popconfirm>
            <Popconfirm
              title="确认彻底删除该实例？"
              description="此操作不可恢复: 将清除记录、事件/任务/审批历史与插件目录"
              okText="删除"
              okButtonProps={{ danger: true }}
              cancelText="取消"
              onConfirm={() => void handlePurge()}
            >
              <Button icon={<DeleteOutlined />} danger>
                清除
              </Button>
            </Popconfirm>
          </>
        }
      />

      {starting && (
        <Alert
          type="info"
          showIcon
          icon={<SyncOutlined spin />}
          className="instance-alert"
          title="实例正在后台创建"
          description={
            instance.git_url
              ? `正在克隆 ${instance.git_url} 并启动 Claude CLI，完成后状态会自动更新。`
              : '正在启动 Claude CLI，完成后状态会自动更新。'
          }
        />
      )}
      {instance.start_error && (
        <Alert
          type="error"
          showIcon
          className="instance-alert"
          title="实例创建失败"
          description={instance.start_error}
        />
      )}

      <section className="app-surface detail-overview">
        <div className="detail-runtime">
          <div className="detail-runtime-fields">
            <div className="detail-field">
              <span className="detail-label">权限模式</span>
              <Select
                size="small"
                className="detail-select"
                value={instance.permission_mode}
                loading={permSwitching}
                options={PERMISSION_OPTIONS}
                onChange={(value) => void handlePermissionChange(value)}
              />
            </div>
            <div className="detail-field">
              <span className="detail-label">模型</span>
              {/* 运行中热切换 (set_model control_request)。真值只有 CLI 裁决成功才落
                  instance.model; 切换请求在途时无中间态可显示, 下拉框保持当前值回弹。 */}
              <Select
                size="small"
                className="detail-select"
                value={instance.model ?? modelSettings?.default_model ?? ''}
                loading={modelSwitching}
                options={modelOptions}
                disabled={instance.status === 'stopped'}
                onChange={(value) => void handleModelChange(value)}
              />
            </div>
            <div className="detail-field">
              <span className="detail-label">Claude Code 配置</span>
              {/* 连接配置只在启动时以环境变量注入 → 切换会让后端就地重启 */}
              {providerOptions.length > 0 ? (
                <Select
                  size="small"
                  className="detail-select"
                  value={instance.provider_id ?? undefined}
                  placeholder="沿用进程环境"
                  allowClear
                  loading={providerSwitching}
                  options={providerOptions}
                  onChange={(value) => confirmProviderChange(value ?? null)}
                />
              ) : (
                <span className="detail-value is-muted">未配置 (沿用进程环境)</span>
              )}
            </div>
          </div>
          <div className="detail-runtime-actions">
            <Typography.Text type="secondary" className="detail-runtime-hint">
              运行参数可实时调整
            </Typography.Text>
            <Button
              type="text"
              size="small"
              icon={<InfoCircleOutlined />}
              onClick={() => setMoreInfoOpen(true)}
            >
              更多信息
            </Button>
          </div>
        </div>
      </section>

      <Modal
        title={
          <div className="app-modal-title">
            <span>实例信息</span>
            <Typography.Text type="secondary">
              {instance.name} · #{instance.id}
            </Typography.Text>
          </div>
        }
        open={moreInfoOpen}
        onCancel={() => setMoreInfoOpen(false)}
        footer={null}
        width={760}
        destroyOnHidden
      >
        <div className="detail-more detail-more--modal">
          <div className="detail-field">
            <span className="detail-label">Git 来源</span>
            {instance.git_url ? (
              <span className="detail-value detail-value--git">
                <BranchesOutlined />
                <a href={instance.git_url} target="_blank" rel="noreferrer" title={instance.git_url}>
                  {instance.git_url}
                </a>
                <span className="detail-branch">@ {instance.git_branch || '默认分支'}</span>
              </span>
            ) : (
              <span className="detail-value is-muted">— (本地目录)</span>
            )}
          </div>
          <div className="detail-field">
            <span className="detail-label">累计费用</span>
            <span className="detail-value">{formatCost(instance.total_cost_usd)}</span>
          </div>
          <div className="detail-field">
            <span className="detail-label">会话 ID</span>
            {instance.session_id ? (
              <Typography.Text copyable code className="detail-code">
                {instance.session_id}
              </Typography.Text>
            ) : (
              <span className="detail-value is-muted">-</span>
            )}
          </div>
          <div className="detail-field">
            <span className="detail-label">PID</span>
            <span className="detail-value">{instance.pid ?? '-'}</span>
          </div>
          <div className="detail-field">
            <span className="detail-label">创建时间</span>
            <span className="detail-value">{formatTime(instance.created_at)}</span>
          </div>
          <div className="detail-field">
            <span className="detail-label">上次活跃</span>
            <span className="detail-value">{formatTime(instance.last_active_at)}</span>
          </div>
          <div className="detail-field">
            <span className="detail-label">对话轮次</span>
            <span className="detail-value">{instance.num_turns} 轮</span>
          </div>
          <div className="detail-field">
            <span className="detail-label">上下文压缩</span>
            <span className="detail-value">
              {instance.compaction_count
                ? `${instance.compaction_count} 次${instance.compacting ? ' (进行中)' : ''}`
                : '暂无'}
            </span>
          </div>
          <div className="detail-field">
            <span className="detail-label">最近 Token 用量</span>
            {instance.last_usage ? (
              <span className="detail-token-line">
                <span>输入 {formatTokens(instance.last_usage.input_tokens)}</span>
                <span>输出 {formatTokens(instance.last_usage.output_tokens)}</span>
                <strong>上下文 {formatTokens(instance.last_usage.context_tokens)}</strong>
              </span>
            ) : (
              <span className="detail-value is-muted">— (尚无帧)</span>
            )}
          </div>
        </div>
      </Modal>

      <Modal
        title={
          <div className="app-modal-title">
            <span>管理技能挂载</span>
            <Typography.Text type="secondary">
              挂载集在实例启动时读取，保存后会就地重启实例
            </Typography.Text>
          </div>
        }
        open={skillsCardOpen}
        onCancel={() => setSkillsCardOpen(false)}
        footer={null}
        width={720}
        destroyOnHidden
      >
        <InstanceSkillsCard instance={instance} onChanged={() => void refreshInstance()} />
      </Modal>

      <Modal
        title={
          <div className="app-modal-title">
            <span>实例正在运行中</span>
            <Typography.Text type="secondary">
              当前轮尚未结束，请选择这条指令的发送方式
            </Typography.Text>
          </div>
        }
        open={sendChoiceOpen}
        onCancel={() => setSendChoiceOpen(false)}
        footer={null}
        width={520}
        destroyOnHidden
      >
        <div className="send-choice">
          <button
            type="button"
            className="send-choice-option"
            onClick={() => {
              setSendChoiceOpen(false)
              void sendText('queue')
            }}
          >
            <span className="send-choice-icon tone-blue">
              <ClockCircleOutlined />
            </span>
            <span className="send-choice-text">
              <strong>排队发送</strong>
              <span>等当前轮结束后自动发送，不打断正在执行的任务</span>
            </span>
          </button>
          <button
            type="button"
            className="send-choice-option is-steer"
            onClick={() => {
              setSendChoiceOpen(false)
              void sendText('steer')
            }}
          >
            <span className="send-choice-icon tone-red">
              <ThunderboltOutlined />
            </span>
            <span className="send-choice-text">
              <strong>直接引导</strong>
              <span>立即中断当前轮，并把这条指令作为新一轮发送</span>
            </span>
          </button>
        </div>
      </Modal>

      <div className="app-surface detail-workspace">
        <Tabs
          className="instance-detail-tabs"
          items={[
          {
            key: 'log',
            label: `实时日志 (${messages.length})`,
            children: (
              <div className="detail-pane detail-chat-pane">
                {/* 当前对话: 占满剩余高度, 消息过多时内部滚动; 输入框始终钉在底部 */}
                <div className="detail-pane-body">
                  <MessageLog variant="current" messages={messages} loading={loading} />
                </div>
                <div className="detail-composer">
                  <SkillCommandChips
                    mounted={mountedSkills}
                    library={skillLibrary}
                    active={activeSkill}
                    onToggle={handleToggleSkill}
                  />
                  {queuedMessages.length > 0 && (
                    <div className="composer-queue">
                      <Space size={[6, 6]} wrap>
                        <Typography.Text type="secondary" className="composer-queue-label">
                          <ClockCircleOutlined /> 排队中 ({queuedMessages.length}) · 当前轮结束后按序发送
                        </Typography.Text>
                        {queuedMessages.map((item, index) => (
                          <Tag
                            key={item.id}
                            color="processing"
                            closable={!cancelingQueued}
                            onClose={(e) => {
                              e.preventDefault()
                              void handleCancelQueued(item.id)
                            }}
                            title={item.text}
                          >
                            {index + 1}.{' '}
                            {item.text.length > 30
                              ? `${item.text.slice(0, 30)}…`
                              : item.text}
                            {item.images?.length ? ` +${item.images.length}图` : ''}
                          </Tag>
                        ))}
                      </Space>
                    </div>
                  )}
                  {attachedImages.length > 0 && (
                    <div className="composer-attachments">
                      {attachedImages.map((img, i) => (
                        <div key={i} className="composer-thumb">
                          <img
                            src={`data:${img.media_type};base64,${img.data}`}
                            alt={`附件 ${i + 1}`}
                          />
                          <Button
                            size="small"
                            type="text"
                            danger
                            icon={<DeleteOutlined />}
                            aria-label="移除附件"
                            onClick={() => handleRemoveImage(i)}
                            className="composer-thumb-remove"
                          />
                        </div>
                      ))}
                    </div>
                  )}
                  <div className="composer-row">
                    <Input.TextArea
                      ref={draftRef}
                      className="composer-input"
                      value={draft}
                      disabled={starting}
                      onChange={(e) => setDraft(e.target.value)}
                      onPaste={handlePaste}
                      placeholder={
                        starting
                          ? '实例正在后台创建，请稍候…'
                          : running
                            ? '实例正在运行 — 输入指令后可选择排队或直接引导… (Enter 发送, Shift+Enter 换行)'
                            : '给 Claude 发送一条指令… (Enter 发送, Shift+Enter 换行)'
                      }
                      autoSize={{ minRows: 2, maxRows: 6 }}
                      onPressEnter={(e) => {
                        if (!e.shiftKey) {
                          e.preventDefault()
                          handleSendClick()
                        }
                      }}
                    />
                    <Button
                      icon={<PictureOutlined />}
                      disabled={starting}
                      onClick={() => fileInputRef.current?.click()}
                      title="上传图片"
                    />
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept="image/png,image/jpeg,image/gif,image/webp"
                      multiple
                      style={{ display: 'none' }}
                      onChange={handleFileSelect}
                    />
                    {running && !draft.trim() && attachedImages.length === 0 ? (
                      <Button
                        type="primary"
                        danger
                        icon={<StopOutlined />}
                        loading={stopping}
                        onClick={handleStopClick}
                      >
                        停止
                      </Button>
                    ) : (
                      <Button
                        type="primary"
                        icon={<SendOutlined />}
                        loading={sending}
                        disabled={
                          (!draft.trim() && attachedImages.length === 0) ||
                          stopping ||
                          starting
                        }
                        onClick={handleSendClick}
                      >
                        发送
                      </Button>
                    )}
                  </div>
                </div>
              </div>
            ),
          },
          {
            key: 'history',
            label: `历史轮次${historyCount ? ` (${historyCount})` : ''}`,
            children: (
              <div className="detail-pane">
                {/* 历史轮次: 默认折叠摘要, 点击展开详情; 整列内部滚动 */}
                <MessageLog variant="history" messages={messages} loading={loading} />
              </div>
            ),
          },
          {
            key: 'subagents',
            label: `子任务${activeCount ? ` (${activeCount})` : ''}`,
            children: (
              <div className="detail-pane detail-pane--scroll">
                <SubagentStrip tasks={tasks} loading={tasksLoading} error={tasksError} />
              </div>
            ),
          },
          {
            key: 'compactions',
            label: (
              <Space size={4}>
                上下文压缩{compactionCount ? ` (${compactionCount})` : ''}
                {compacting && <SyncOutlined spin />}
              </Space>
            ),
            children: (
              <div className="detail-pane detail-pane--scroll">
                <CompactionList
                  items={compactions}
                  count={compactionCount}
                  compacting={compacting}
                  startedAt={instance.compaction_started_at}
                  loading={compactionsLoading}
                  error={compactionsError}
                />
              </div>
            ),
          },
          {
            key: 'context',
            label: '上下文占用',
            children: (
              <div className="detail-pane detail-pane--scroll">
                <ContextUsagePanel
                  instanceId={id}
                  enabled={instance.status !== 'stopped' && instance.status !== 'crashed'}
                />
              </div>
            ),
          },
          {
            key: 'approvals',
            label: `待审批 (${approvals.length})`,
            children: (
              <div className="detail-pane detail-pane--scroll">
                {approvalsError ? (
                  <Alert type="error" title={approvalsError} showIcon />
                ) : approvals.length === 0 ? (
                  <div className="app-empty">
                    <span className="app-empty-icon">
                      <SafetyCertificateOutlined />
                    </span>
                    <div className="app-empty-title">当前没有挂起的审批</div>
                    <div className="app-empty-desc">
                      需要授权的工具调用会出现在这里
                    </div>
                  </div>
                ) : (
                  <Space direction="vertical" size={12} style={{ width: '100%' }}>
                    {approvals.map((a) => (
                      <ApprovalCard key={a.request_id} approval={a} onResolve={handleResolve} />
                    ))}
                  </Space>
                )}
              </div>
            ),
          },
          ]}
        />
      </div>
    </div>
  )
}