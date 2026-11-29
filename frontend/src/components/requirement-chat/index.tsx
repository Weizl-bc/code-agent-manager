import { Alert, App, Button, Input, Space, Tag, Typography } from 'antd'
import { ClockCircleOutlined, SendOutlined } from '@ant-design/icons'
import { useCallback, useEffect, useRef, useState } from 'react'

import { requirementApi } from '@/api/requirements'
import MessageLog from '@/components/message-log'
import type { ChatMessage } from '@/types'

const FIRST_PAGE = 200
const MAX_WINDOW = 600

interface Props {
  requirementId: string
  enabled: boolean
  queuedMessages: Array<{ id: string; text: string }>
  onSent: () => Promise<void> | void
}

/** 编排对话: 首屏 tail=200, 之后按 seq 增量轮询; 发送默认 queue. */
export default function RequirementChat({
  requirementId,
  enabled,
  queuedMessages,
  onSent,
}: Props) {
  const { message } = App.useApp()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [loading, setLoading] = useState(false)
  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const lastSeqRef = useRef(0)
  const inFlightRef = useRef(false)

  const load = useCallback(async () => {
    if (!requirementId || inFlightRef.current) return
    inFlightRef.current = true
    setLoading(true)
    try {
      const next =
        lastSeqRef.current === 0
          ? await requirementApi.messages(requirementId, 0, FIRST_PAGE)
          : await requirementApi.messages(requirementId, lastSeqRef.current)
      if (next.length) {
        lastSeqRef.current = Math.max(
          lastSeqRef.current,
          next[next.length - 1].seq,
        )
        setMessages((prev) => {
          const known = new Set(prev.map((item) => item.seq))
          const fresh = next.filter((item) => !known.has(item.seq))
          if (!fresh.length) return prev
          const merged = [...prev, ...fresh]
          return merged.length > MAX_WINDOW
            ? merged.slice(merged.length - MAX_WINDOW)
            : merged
        })
      }
    } catch {
      /* 轮询失败不打断输入; 页面级 detail 会展示连接错误 */
    } finally {
      inFlightRef.current = false
      setLoading(false)
    }
  }, [requirementId])

  useEffect(() => {
    lastSeqRef.current = 0
    setMessages([])
    if (!requirementId) return
    void load()
    const timer = window.setInterval(() => void load(), 3_000)
    return () => window.clearInterval(timer)
  }, [requirementId, load])

  const handleSend = async () => {
    const text = draft.trim()
    if (!text || sending || !enabled) return
    setSending(true)
    try {
      await requirementApi.sendMessage(requirementId, text, 'queue')
      setDraft('')
      message.success('已发送给编排实例')
      await onSent()
      await load()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '发送失败')
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="req-chat-pane">
      {!enabled && (
        <Alert
          type="warning"
          showIcon
          className="req-chat-alert"
          title="编排实例未运行"
          description="请先点击「启动编排」或「恢复编排」，再发送消息。"
        />
      )}
      <div className="req-chat-body">
        <MessageLog variant="current" messages={messages} loading={loading} />
      </div>
      <div className="detail-composer req-composer">
        {queuedMessages.length > 0 && (
          <div className="composer-queue">
            <Space size={[6, 6]} wrap>
              <Typography.Text type="secondary" className="composer-queue-label">
                <ClockCircleOutlined /> 排队中 ({queuedMessages.length}) · 当前轮结束后按序发送
              </Typography.Text>
              {queuedMessages.map((item, index) => (
                <Tag key={item.id} color="processing" title={item.text}>
                  {index + 1}. {item.text.length > 30 ? `${item.text.slice(0, 30)}…` : item.text}
                </Tag>
              ))}
            </Space>
          </div>
        )}
        <div className="composer-row">
          <Input.TextArea
            className="composer-input"
            value={draft}
            disabled={!enabled}
            onChange={(event) => setDraft(event.target.value)}
            placeholder={
              enabled
                ? '给编排实例发消息，例如补充需求或调整拆分… (Enter 发送, Shift+Enter 换行)'
                : '编排实例未运行'
            }
            autoSize={{ minRows: 2, maxRows: 6 }}
            onPressEnter={(event) => {
              if (!event.shiftKey) {
                event.preventDefault()
                void handleSend()
              }
            }}
          />
          <Button
            type="primary"
            icon={<SendOutlined />}
            loading={sending}
            disabled={!enabled || !draft.trim()}
            onClick={() => void handleSend()}
          >
            发送
          </Button>
        </div>
      </div>
    </div>
  )
}
