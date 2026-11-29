import { CheckOutlined, CloseOutlined } from '@ant-design/icons'
import {
  App,
  Button,
  Card,
  Checkbox,
  Divider,
  Input,
  Modal,
  Radio,
  Space,
  Tag,
  Typography,
} from 'antd'
import { useState } from 'react'

import MarkdownContent from '@/components/markdown-content'
import type { ApprovalQuestion, ApprovalRecord, ResolveApprovalBody } from '@/types'
import { buildQuestionInput } from '@/utils/approvalQuestions'
import { formatTime } from '@/utils/format'

interface Props {
  approval: ApprovalRecord
  questions: ApprovalQuestion[]
  onResolve: (requestId: string, body: ResolveApprovalBody) => Promise<void>
}

/** 单题作答状态: 已勾选的选项 label + "其他" 自由文本 */
interface AnswerState {
  picked: string[]
  other: string
  otherOn: boolean
}

/** 一题一态, 初始全空 */
function initStates(questions: ApprovalQuestion[]): AnswerState[] {
  return questions.map(() => ({ picked: [], other: '', otherOn: false }))
}

/**
 * 一题的回包答案文本。多选以 ", " 连接 (CLI 协议), 单选取唯一选项。
 * "其他" 与选项互斥, 所以两者不会同时出现在答案里。
 */
function answerText(q: ApprovalQuestion, s: AnswerState): string {
  if (s.otherOn) return s.other.trim()
  return (q.multiSelect ? s.picked : s.picked.slice(0, 1)).join(', ')
}

/**
 * AskUserQuestion 的作答卡片: 逐题渲染 单选/多选 + 其他自由文本, 提交时把
 * `{questions, answers}` 作为 updatedInput 回给 CLI。
 *
 * 不用通用审批卡片的「允许/拒绝」: 那条路只会空手回一个 allow,
 * 答案缺失时 CLI 只能把这题记成 unanswered, 模型拿不到任何选择。
 */
export default function ApprovalQuestionCard({ approval, questions, onResolve }: Props) {
  const { message } = App.useApp()
  const [states, setStates] = useState<AnswerState[]>(() => initStates(questions))
  const [attempted, setAttempted] = useState(false)
  const [denyOpen, setDenyOpen] = useState(false)
  const [denyText, setDenyText] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const patch = (index: number, next: Partial<AnswerState>) => {
    setStates((prev) => prev.map((s, i) => (i === index ? { ...s, ...next } : s)))
  }

  const runResolve = async (body: ResolveApprovalBody) => {
    setSubmitting(true)
    try {
      await onResolve(approval.request_id, body)
      setDenyOpen(false)
      setDenyText('')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '提交答案失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleSubmit = () => {
    setAttempted(true)
    const blank = questions.findIndex((q, i) => answerText(q, states[i]) === '')
    if (blank >= 0) {
      message.warning(`第 ${blank + 1} 题还没有作答`)
      return
    }
    const answers: Record<string, string> = {}
    questions.forEach((q, i) => {
      answers[q.question] = answerText(q, states[i])
    })
    void runResolve({ behavior: 'allow', updated_input: buildQuestionInput(approval, answers) })
  }

  const handleDeny = () => {
    if (!denyText.trim()) {
      message.warning('拒绝回答需要填写原因')
      return
    }
    void runResolve({ behavior: 'deny', message: denyText.trim() })
  }

  return (
    <>
      <Card
        size="small"
        title={
          <Space size={8} wrap>
            <Tag color="blue">{approval.tool_name}</Tag>
            <Typography.Text copyable code style={{ fontSize: 12 }}>
              {approval.request_id}
            </Typography.Text>
          </Space>
        }
        extra={
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            {formatTime(approval.received_at)}
          </Typography.Text>
        }
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
          Claude 正在等你作答。选项提交后会作为工具结果回传 (多选以逗号连接); 也可以拒绝回答,
          模型会带着你的理由继续。
        </Typography.Paragraph>

        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          {questions.map((q, i) => {
            const s = states[i]
            const blank = attempted && answerText(q, s) === ''
            const previews = q.options.filter((o) => o.preview && s.picked.includes(o.label))
            return (
              <div key={`${q.question}#${i}`}>
                <Space size={6} wrap style={{ marginBottom: 6 }}>
                  {q.header && <Tag color="blue">{q.header}</Tag>}
                  <Typography.Text strong>{q.question}</Typography.Text>
                  {q.multiSelect && <Tag>多选</Tag>}
                </Space>

                <Space direction="vertical" size={6} style={{ width: '100%', paddingLeft: 2 }}>
                  {q.options.map((o) => {
                    const checked = s.picked.includes(o.label)
                    const onToggle = () => {
                      if (q.multiSelect) {
                        patch(i, {
                          picked: checked
                            ? s.picked.filter((x) => x !== o.label)
                            : [...s.picked, o.label],
                          otherOn: false,
                        })
                      } else {
                        patch(i, { picked: [o.label], otherOn: false })
                      }
                    }
                    const body = (
                      <span>
                        <span style={{ fontWeight: checked ? 600 : 400 }}>{o.label}</span>
                        {o.description && (
                          <Typography.Text
                            type="secondary"
                            style={{ display: 'block', fontSize: 12, lineHeight: 1.5 }}
                          >
                            {o.description}
                          </Typography.Text>
                        )}
                      </span>
                    )
                    const style = {
                      display: 'flex',
                      alignItems: 'flex-start',
                      whiteSpace: 'normal' as const,
                      marginRight: 0,
                    }
                    return q.multiSelect ? (
                      <Checkbox key={o.label} checked={checked} onChange={onToggle} style={style}>
                        {body}
                      </Checkbox>
                    ) : (
                      <Radio
                        key={o.label}
                        checked={checked}
                        onChange={() => patch(i, { picked: [o.label], otherOn: false })}
                        style={style}
                      >
                        {body}
                      </Radio>
                    )
                  })}

                  {/* CLI 自带的 "其他" 入口: 自由文本答案, 与选项互斥 */}
                  {q.multiSelect ? (
                    <Checkbox
                      checked={s.otherOn}
                      onChange={(e) => patch(i, { otherOn: e.target.checked, picked: [] })}
                      style={{ whiteSpace: 'normal' }}
                    >
                      其他
                    </Checkbox>
                  ) : (
                    <Radio
                      checked={s.otherOn}
                      onChange={() => patch(i, { otherOn: true, picked: [] })}
                      style={{ whiteSpace: 'normal' }}
                    >
                      其他
                    </Radio>
                  )}
                </Space>

                {s.otherOn && (
                  <Input.TextArea
                    value={s.other}
                    onChange={(e) => patch(i, { other: e.target.value })}
                    placeholder="填写你的答案"
                    autoSize={{ minRows: 2, maxRows: 6 }}
                    style={{ marginTop: 6 }}
                  />
                )}

                {previews.map((o) => (
                  <div
                    key={`preview-${o.label}`}
                    style={{
                      marginTop: 6,
                      padding: '6px 10px',
                      borderRadius: 6,
                      border: '1px solid #e8e8e8',
                      background: '#f6f8fa',
                      fontFamily: 'ui-monospace,SFMono-Regular,Menlo,Consolas,monospace',
                      overflowX: 'auto',
                    }}
                  >
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      {o.label} · 预览
                    </Typography.Text>
                    <MarkdownContent content={o.preview as string} />
                  </div>
                ))}

                {blank && (
                  <Typography.Text type="danger" style={{ display: 'block', marginTop: 6, fontSize: 12 }}>
                    这题还没作答
                  </Typography.Text>
                )}
              </div>
            )
          })}
        </Space>

        <Divider style={{ margin: '12px 0' }} />
        <Space>
          <Button type="primary" icon={<CheckOutlined />} loading={submitting} onClick={handleSubmit}>
            提交答案
          </Button>
          <Button danger icon={<CloseOutlined />} disabled={submitting} onClick={() => setDenyOpen(true)}>
            拒绝回答
          </Button>
        </Space>
      </Card>

      <Modal
        title="拒绝回答"
        open={denyOpen}
        onOk={handleDeny}
        onCancel={() => setDenyOpen(false)}
        confirmLoading={submitting}
        okText="确认拒绝"
        okButtonProps={{ danger: true }}
      >
        <Input.TextArea
          value={denyText}
          onChange={(e) => setDenyText(e.target.value)}
          placeholder="填写拒绝原因 (必填, 会作为 message 回传给 CLI)"
          autoSize={{ minRows: 3 }}
        />
      </Modal>
    </>
  )
}