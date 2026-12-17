import { Button, List, Space, Tag, Typography } from 'antd'
import { HistoryOutlined, MessageOutlined } from '@ant-design/icons'
import { Fragment, useEffect, useMemo, useRef, useState } from 'react'

import CodeBlock from '@/components/code-block'
import MarkdownContent from '@/components/markdown-content'
import type { ChatMessage, ContentBlock } from '@/types'
import { formatTime } from '@/utils/format'

function TextBlock({ text }: { text: string }) {
  return <MarkdownContent content={text} />
}

/** 压缩摘要 user 帧: 默认折叠 (摘要通常很长), 不当作一轮新提问. */
function CompactSummaryMessage({ msg }: { msg: ChatMessage }) {
  const [open, setOpen] = useState(false)
  const text = msg.blocks
    .filter((b) => b.type === 'text' && typeof b.text === 'string')
    .map((b) => b.text as string)
    .join('\n')
  const preview = text.replace(/\s+/g, ' ').trim().slice(0, 120)
  return (
    <div
      style={{
        border: '1px dashed var(--t-cyan)',
        background: 'var(--t-inline-bg)',
        borderRadius: 8,
        padding: '8px 10px',
      }}
    >
      <Space size={8} wrap style={{ marginBottom: 4 }}>
        <Tag color="blue" style={{ marginInlineEnd: 0 }}>
          上下文压缩摘要
        </Tag>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          #{msg.seq} · {formatTime(msg.created_at)}
        </Typography.Text>
        <Button type="link" size="small" onClick={() => setOpen((v) => !v)}>
          {open ? '收起摘要' : '展开摘要'}
        </Button>
      </Space>
      {open ? (
        <div style={{ maxHeight: 420, overflow: 'auto' }}>
          <MarkdownContent content={text} />
        </div>
      ) : (
        <Typography.Text type="secondary" style={{ display: 'block', fontSize: 12 }}>
          {preview || '(空摘要)'}…
        </Typography.Text>
      )}
    </div>
  )
}

function ToolUseBlock({ block }: { block: ContentBlock }) {
  const name = typeof block.name === 'string' ? block.name : 'tool'
  const id = typeof block.id === 'string' ? block.id : ''
  return (
    <Space direction="vertical" size={2} style={{ width: '100%' }}>
      <Typography.Text type="secondary" style={{ fontSize: 12, fontFamily: 'monospace' }}>
        🔧 工具调用 {name}
        {id ? ` · ${id.slice(0, 10)}…` : ''}
      </Typography.Text>
      <CodeBlock
        code={JSON.stringify(block.input ?? {}, null, 2)}
        language="json"
        label={`${name}.input`}
      />
    </Space>
  )
}

function ToolResultBlock({ block }: { block: ContentBlock }) {
  const content = block.content
  const id = typeof block.tool_use_id === 'string' ? block.tool_use_id : ''
  if (typeof content === 'string') {
    const looksLikeJson = /^\s*[\[{]/.test(content)
    return (
      <CodeBlock
        code={content}
        language={looksLikeJson ? 'json' : null}
        label={`tool_result${id ? ` · ${id.slice(0, 8)}` : ''}`}
      />
    )
  }
  if (Array.isArray(content)) {
    return (
      <Space direction="vertical" size={4} style={{ width: '100%' }}>
        <Typography.Text type="secondary" style={{ fontSize: 12, fontFamily: 'monospace' }}>
          ✅ {block.tool_use_id ? '工具结果' : '结果'}{id ? ` · ${id.slice(0, 8)}` : ''}
        </Typography.Text>
        {content.map((item, i) => {
          if (typeof item === 'string') return <TextBlock key={i} text={item} />
          if (item.type === 'image') return <ImageBlock key={i} block={item} />
          if (item.type === 'text' && typeof item.text === 'string') return <TextBlock key={i} text={item.text} />
          return <JSONBlock key={i} block={item} />
        })}
      </Space>
    )
  }
  return <JSONBlock block={block} />
}

function JSONBlock({ block }: { block: ContentBlock }) {
  return <CodeBlock code={JSON.stringify(block, null, 2)} language="json" label="json" />
}

function ImageBlock({ block }: { block: ContentBlock }) {
  const source = block.source as Record<string, string> | undefined
  const data = source?.data
  const mediaType = source?.media_type ?? 'image/png'
  if (!data) return <JSONBlock block={block} />
  return (
    <div style={{ margin: '4px 0', maxWidth: 420 }}>
      <img
        src={`data:${mediaType};base64,${data}`}
        alt="用户上传图片"
        style={{ maxWidth: '100%', maxHeight: 300, borderRadius: 6, border: '1px solid var(--t-border)' }}
      />
    </div>
  )
}

function Block({ block }: { block: ContentBlock }) {
  if (block.type === 'thinking' && typeof block.thinking === 'string') {
    return <ThinkingBlock block={block} />
  }
  if (block.type === 'text' && typeof block.text === 'string') {
    return <TextBlock text={block.text} />
  }
  if (block.type === 'tool_use') return <ToolUseBlock block={block} />
  if (block.type === 'tool_result') return <ToolResultBlock block={block} />
  if (block.type === 'image') return <ImageBlock block={block} />
  return <JSONBlock block={block} />
}

// ---- AI 思考块 (thinking) ----

/** 思考块完整渲染 (灰色分隔条, 弱化于正文) */
function ThinkingBlock({ block }: { block: ContentBlock }) {
  const text = typeof block.thinking === 'string' ? block.thinking : ''
  return (
    <div style={{ borderLeft: '2px solid rgba(120,120,120,0.35)', paddingLeft: 10 }}>
      <Typography.Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 2 }}>
        💭 思考
      </Typography.Text>
      <MarkdownContent content={text} />
    </div>
  )
}

// ---- 工具调用 ----
// 工具调用摘要 (命令行/路径等字符串参数) 用作 WorkSection 内的标题提示.

const TOOL_HINT_MAX = 80

/** 从 tool_use 入参里提取一行摘要 (命令/路径等字符串参数), 作为折叠标题 */
function toolInputHint(block: ContentBlock): string {
  const input = block.input
  if (!input || typeof input !== 'object' || Array.isArray(input)) return ''
  const parts = (Object.values(input as Record<string, unknown>) as unknown[]).filter(
    (v): v is string => typeof v === 'string' && v.trim().length > 0,
  )
  if (parts.length === 0) return ''
  return parts
    .map((p) => p.replace(/\s+/g, ' ').trim())
    .join(' · ')
    .slice(0, TOOL_HINT_MAX)
}

/** 一轮对话: 从用户问题到助手最终答案 (end=null 表示该轮还在进行中) */
interface Round {
  /** 起始索引: 本轮用户问题消息 */
  start: number
  /** 结束索引: 最终答案的助手消息 */
  end: number | null
}

// ---- 已完成轮次折叠摘要 ----
// 一轮答完 (r.end !== null) 默认整轮折叠为下面这一个纯文本摘要行,
// 不渲染任何 MarkdownContent / CodeBlock / List.Item —— 折叠态下这些重组件
// 被 React unmount, DOM 节点与组件实例释放, 长会话下浏览器内存不随轮次增长.
// (messages 数据数组仍保留以便展开复现, 已受 MAX_WINDOW 封顶.)

const SUMMARY_MAX = 60

/** 从一条消息里提取纯文本摘要 (拼接所有 text 块, 压缩空白, 截断) */
function messageTextHint(msg: ChatMessage): string {
  const text = msg.blocks
    .filter((b) => b.type === 'text' && typeof b.text === 'string')
    .map((b) => b.text as string)
    .join(' ')
  return text.replace(/\s+/g, ' ').trim().slice(0, SUMMARY_MAX)
}

/** 统计一轮里 tool_use 块的个数 (中间过程的工具调用) */
function countToolUses(messages: ChatMessage[], start: number, end: number): number {
  let n = 0
  for (let i = start; i <= end; i++) {
    for (const b of messages[i].blocks) {
      if (b.type === 'tool_use') n += 1
    }
  }
  return n
}

interface RoundSummaryProps {
  round: Round
  index: number
  messages: ChatMessage[]
  onToggle: () => void
}

/** 折叠态: 整轮收成一行纯文本摘要, 点击展开才 mount 完整内容 */
function RoundSummary({ round, index, messages, onToggle }: RoundSummaryProps) {
  const question = messageTextHint(messages[round.start])
  const answer = round.end !== null ? messageTextHint(messages[round.end]) : ''
  const tools = round.end !== null ? countToolUses(messages, round.start, round.end) : 0
  return (
    <div
      onClick={onToggle}
      style={{
        cursor: 'pointer',
        padding: '6px 8px',
        margin: '2px 0',
        borderRadius: 4,
        background: 'rgba(0,0,0,0.02)',
      }}
    >
      <Space size={8} wrap>
        <Tag color="default">第 {index + 1} 轮</Tag>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          你: {question || '(非文本)'}
        </Typography.Text>
        {answer && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            AI: {answer}{round.end !== null && messages[round.end].blocks.some((b) => b.type === 'text' && (b.text as string).length > SUMMARY_MAX) ? '…' : ''}
          </Typography.Text>
        )}
        {tools > 0 && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            · {tools} 个工具调用
          </Typography.Text>
        )}
        <Typography.Link style={{ fontSize: 12 }}>展开 ▾</Typography.Link>
      </Space>
    </div>
  )
}

// ---- 工作区折叠 (WorkSection) ----
// 用户发送指令后, 助手思考 + 工具调用的中间过程折叠为一个可展开的"工作区":
// 第一层折叠整个工作区, 第二层折叠单个工具调用对 (tool_use + tool_result).

interface ToolPair {
  toolUseBlock: ContentBlock
  toolResultBlock?: ContentBlock
}

/** 从中间消息里提取工具调用对 (按 tool_use_id 配对) */
function buildToolPairs(messages: ChatMessage[]): {
  pairs: ToolPair[]
  thinkingBlocks: { block: ContentBlock }[]
  miscBlocks: { block: ContentBlock }[]
} {
  const toolUseMap = new Map<string, ContentBlock>()
  const pairs: ToolPair[] = []
  const thinkingBlocks: { block: ContentBlock }[] = []
  const miscBlocks: { block: ContentBlock }[] = []

  for (const msg of messages) {
    for (const block of msg.blocks) {
      if (block.type === 'thinking') {
        thinkingBlocks.push({ block })
      } else if (block.type === 'tool_use') {
        const id = typeof block.id === 'string' ? block.id : ''
        if (id) toolUseMap.set(id, block)
        else pairs.push({ toolUseBlock: block })
      } else if (block.type === 'tool_result') {
        const useId = typeof block.tool_use_id === 'string' ? block.tool_use_id : ''
        const toolUse = useId ? toolUseMap.get(useId) : undefined
        if (toolUse) {
          toolUseMap.delete(useId)
          pairs.push({ toolUseBlock: toolUse, toolResultBlock: block })
        } else {
          miscBlocks.push({ block })
        }
      } else if (block.type !== 'text') {
        miscBlocks.push({ block })
      }
    }
  }
  for (const block of toolUseMap.values()) {
    pairs.push({ toolUseBlock: block })
  }
  return { pairs, thinkingBlocks, miscBlocks }
}

const WS = {
  section: {
    border: '1px solid var(--t-border)', borderRadius: 8, margin: '4px 0', overflow: 'hidden',
  } as React.CSSProperties,
  header: {
    cursor: 'pointer', padding: '8px 12px', background: 'var(--t-hover)',
    display: 'flex', justifyContent: 'space-between', alignItems: 'center', userSelect: 'none',
  } as React.CSSProperties,
  body: { padding: '8px 12px' } as React.CSSProperties,
  pair: {
    marginLeft: 0, borderLeft: '2px solid var(--t-border)', paddingLeft: 10, marginBottom: 6,
  } as React.CSSProperties,
  pairHeader: {
    cursor: 'pointer', padding: '3px 0', fontSize: 12, fontFamily: 'monospace', userSelect: 'none',
  } as React.CSSProperties,
}

interface WorkSectionProps {
  messages: ChatMessage[]
  defaultOpen?: boolean
}

function WorkSection({ messages, defaultOpen }: WorkSectionProps) {
  const [open, setOpen] = useState(defaultOpen ?? false)
  const [openTools, setOpenTools] = useState<Set<string>>(new Set())

  const { pairs, thinkingBlocks, miscBlocks } = useMemo(
    () => buildToolPairs(messages),
    [messages],
  )

  const toggleTool = (key: string) =>
    setOpenTools((prev) => {
      const next = new Set(prev)
      next.has(key) ? next.delete(key) : next.add(key)
      return next
    })

  const latestPairKey = useMemo(() => {
    if (pairs.length === 0) return ''
    const last = pairs[pairs.length - 1]
    return typeof last.toolUseBlock.id === 'string' ? last.toolUseBlock.id : ''
  }, [pairs])

  useEffect(() => {
    if (defaultOpen && latestPairKey) {
      setOpenTools((prev) => {
        if (prev.has(latestPairKey)) return prev
        const next = new Set(prev)
        next.add(latestPairKey)
        return next
      })
    }
  }, [defaultOpen, latestPairKey])

  const toolCount = pairs.length
  const summary = [
    '助手正在工作',
    toolCount > 0 ? `(${toolCount} 个工具调用)` : '',
    thinkingBlocks.length > 0 ? '(含思考)' : '',
  ].filter(Boolean).join(' ')

  return (
    <div className="worksec" style={WS.section}>
      <div onClick={() => setOpen(!open)} className="worksec-head" style={WS.header}>
        <Typography.Text style={{ fontSize: 13 }}>{summary}</Typography.Text>
        <Typography.Link style={{ fontSize: 12 }}>
          {open ? '收起 ▴' : '展开 ▾'}
        </Typography.Link>
      </div>
      {open && (
        <div className="worksec-body" style={WS.body}>
          {thinkingBlocks.map(({ block }, i) => (
            <ThinkingBlock key={`think-${i}`} block={block} />
          ))}
          {pairs.map((pair, i) => {
            const key =
              (typeof pair.toolUseBlock.id === 'string' ? pair.toolUseBlock.id : '') ||
              `pair-${i}`
            const isOpen = openTools.has(key)
            const name =
              typeof pair.toolUseBlock.name === 'string' && pair.toolUseBlock.name
                ? pair.toolUseBlock.name
                : 'tool'
            const hint = toolInputHint(pair.toolUseBlock)
            return (
              <div key={key} style={WS.pair}>
                <div onClick={() => toggleTool(key)} style={WS.pairHeader}>
                  <Typography.Text style={{ fontSize: 12, fontFamily: 'monospace' }}>
                    ┌─ {name}
                  </Typography.Text>
                  {hint && (
                    <Typography.Text
                      type="secondary"
                      style={{ fontSize: 12, fontFamily: 'monospace' }}
                    >
                      {' · '}{hint}
                    </Typography.Text>
                  )}
                  <Typography.Text type="secondary" style={{ fontSize: 12, marginLeft: 4 }}>
                    {isOpen ? ' ▴' : ' ▸'}
                  </Typography.Text>
                </div>
                {isOpen && (
                  <div style={{ paddingTop: 4 }}>
                    <CodeBlock
                      code={JSON.stringify(pair.toolUseBlock.input ?? {}, null, 2)}
                      language="json"
                      label={`${name}.input`}
                    />
                    {pair.toolResultBlock ? (
                      <ToolResultBlock block={pair.toolResultBlock} />
                    ) : (
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        等待结果…
                      </Typography.Text>
                    )}
                  </div>
                )}
              </div>
            )
          })}
          {miscBlocks.map(({ block }, i) => (
            <Block key={`misc-${i}`} block={block} />
          ))}
        </div>
      )}
    </div>
  )
}

/**
 * 轮次切分: 用户文本框消息开新轮; 助手文本框消息记为该轮终点 (最终答案).
 * end===null 表示该轮还在进行中 (一定是数组里最后一个轮次).
 * 纯函数, 也供 instance-detail 页面切分「当前轮 / 历史轮」tab 复用.
 */
export function splitRounds(messages: ChatMessage[]): Round[] {
  const out: Round[] = []
  let start = 0
  let lastAnswer = -1
  for (let i = 0; i < messages.length; i++) {
    const msg = messages[i]
    const isQuestion =
      msg.type === 'user' &&
      !msg.is_compact_summary &&
      msg.blocks.some((b) => b.type === 'text' || b.type === 'image')
    if (isQuestion) {
      if (lastAnswer >= 0 && i > start) out.push({ start, end: lastAnswer })
      start = i
      lastAnswer = -1
    } else if (msg.type === 'assistant' && msg.blocks.some((b) => b.type === 'text')) {
      lastAnswer = i
    }
  }
  if (lastAnswer >= 0) out.push({ start, end: lastAnswer })
  else if (start < messages.length) out.push({ start, end: null })
  return out
}

interface Props {
  messages: ChatMessage[]
  loading?: boolean
  /**
   * current: 只展示最后一个轮次 (当前进行中 / 最近一轮), 始终展开铺开 —— 用作实时日志.
   * history: 只展示最后一个轮次之前的已答完轮次, 默认折叠为纯文本摘要, 点击展开 —— 用作历史对话.
   * 默认 current.
   */
  variant?: 'current' | 'history'
}

/**
 * 对话消息流 (类聊天列表), 有新增消息时自动滚动到底部.
 * 按「用户提问 → AI 最终答案」切分为轮次, 各轮互不影响:
 * - variant=current: 只渲染最后一个轮次 (当前对话), 中间过程以 WorkSection
 *   折叠 (默认展开), 工具调用对默认展开最新一次 —— 配合实时日志 tab.
 * - variant=history: 渲染除最后一个轮次外的全部历史轮次, 默认整轮折叠为一行
 *   纯文本摘要 (不 mount 任何消息组件, 释放内存), 点击展开才渲染 用户问题 +
 *   工作区(默认折叠) + 最终答案.
 */
export default function MessageLog({ messages, loading, variant = 'current' }: Props) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const [openRounds, setOpenRounds] = useState<number[]>([])

  // 轮次切分 (复用导出的纯函数)
  const rounds = useMemo(() => splitRounds(messages), [messages])

  useEffect(() => {
    // 用户手动展开折叠行翻旧记录时, 别抢滚动
    if (openRounds.length === 0) {
      // 只滚日志容器自身; scrollIntoView 会连带滚动外层页面容器
      const el = scrollRef.current
      el?.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
    }
  }, [messages.length, openRounds.length])

  const toggleRound = (start: number) =>
    setOpenRounds((prev) =>
      prev.includes(start) ? prev.filter((s) => s !== start) : [...prev, start],
    )

  const renderBlock = (block: ContentBlock, i: number, _seq: number, _review?: boolean) => {
    return <Block key={i} block={block} />
  }

  const renderMessage = (msg: ChatMessage) => {
    if (msg.is_compact_summary) {
      return (
        <List.Item style={{ display: 'block', paddingInline: 0 }}>
          <CompactSummaryMessage msg={msg} />
        </List.Item>
      )
    }
    const isOutbound = msg.direction === 'outbound'
    const isToolResult = msg.type === 'user' && !isOutbound && !msg.is_compact_summary
    const label = msg.type === 'assistant' ? '助手' : isToolResult ? '工具结果' : '用户'
    const labelColor = msg.type === 'assistant' ? 'blue' : isToolResult ? 'orange' : 'green'
    return (
      <List.Item style={{ display: 'block', paddingInline: 0 }}>
        <Space size={8} style={{ marginBottom: 4 }}>
          <Tag color={labelColor}>{label}</Tag>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            #{msg.seq} · {formatTime(msg.created_at)}
          </Typography.Text>
        </Space>
        <Space direction="vertical" size={4} style={{ width: '100%' }}>
          {msg.blocks.map((block, i) => renderBlock(block, i, msg.seq))}
        </Space>
      </List.Item>
    )
  }

  const lastIdx = rounds.length - 1

  // history 模式只看「最后一个轮次之前」的已答完轮次; 只有一轮 (或没有) 时无历史
  if (variant === 'history' && lastIdx < 1) {
    return (
      <div className="app-empty message-empty">
        <span className="app-empty-icon">
          <HistoryOutlined />
        </span>
        <div className="app-empty-title">{loading ? '加载中…' : '暂无历史轮次'}</div>
        {!loading && <div className="app-empty-desc">已完成的轮次会折叠显示在这里</div>}
      </div>
    )
  }

  if (variant === 'current' && messages.length === 0) {
    return (
      <div className="app-empty message-empty">
        <span className="app-empty-icon">
          <MessageOutlined />
        </span>
        <div className="app-empty-title">{loading ? '加载中…' : '暂无消息'}</div>
        {!loading && <div className="app-empty-desc">先发送一条指令，开始与 Claude 对话</div>}
      </div>
    )
  }

  return (
    <div ref={scrollRef} style={{ height: '100%', overflowY: 'auto' }}>
      {variant === 'history' && (
        <Typography.Text type="secondary" style={{ display: 'block', padding: '4px 8px', fontSize: 12 }}>
          共 {lastIdx} 轮历史对话 · 点击展开查看详情
        </Typography.Text>
      )}
      {rounds.map((r, idx) => {
        // current 只渲染最后一轮 (当前对话); history 只渲染最后一轮之前的 (历史)
        const visible = variant === 'current' ? idx === lastIdx : idx < lastIdx
        if (!visible) return null
        const q = messages[r.start]
        if (r.end === null) {
          // 进行中的轮次: 问题 + 工作区 (默认展开)
          const intermediate = messages.slice(r.start + 1)
          return (
            <Fragment key={`r${r.start}`}>
              <List size="small" dataSource={[q]} renderItem={(m) => renderMessage(m)} />
              {intermediate.length > 0 && (
                <WorkSection messages={intermediate} defaultOpen />
              )}
            </Fragment>
          )
        }
        // current 模式下最后一轮始终展开 (它是当前对话, 不收起);
        // history 模式按用户手动展开/折叠
        const open = variant === 'current' ? true : openRounds.includes(r.start)
        const middle = messages.slice(r.start + 1, r.end)
        const answer = messages[r.end]
        // 折叠态 (仅 history): 只渲染一行纯文本摘要, 不 mount 任何消息组件 → 释放内存
        if (!open) {
          return (
            <RoundSummary
              key={`r${r.start}`}
              round={r}
              index={idx}
              messages={messages}
              onToggle={() => toggleRound(r.start)}
            />
          )
        }
        // 展开态: 用户问题 + 工作区 + 最终答案, 顶部带收起按钮 (仅 history)
        return (
          <Fragment key={`r${r.start}`}>
            {variant === 'history' && (
              <div
                onClick={() => toggleRound(r.start)}
                style={{ cursor: 'pointer', padding: '6px 8px', margin: '2px 0', borderRadius: 4, background: 'rgba(0,0,0,0.02)' }}
              >
                <Tag color="default">第 {idx + 1} 轮</Tag>
                <Typography.Link style={{ fontSize: 12 }}>收起 ▴</Typography.Link>
              </div>
            )}
            <List size="small" dataSource={[q]} renderItem={(m) => renderMessage(m)} />
            {middle.length > 0 && (
              <WorkSection messages={middle} />
            )}
            <List size="small" dataSource={[answer]} renderItem={(m) => renderMessage(m)} />
          </Fragment>
        )
      })}
    </div>
  )
}