import { App, Button, Card, Divider, Input, Modal, Space, Tag, Typography } from 'antd'
import { CheckOutlined, CloseOutlined } from '@ant-design/icons'
import { useState } from 'react'

import ApprovalQuestionCard from '@/components/approval-question-card'
import type { ApprovalRecord, ResolveApprovalBody } from '@/types'
import { parseApprovalQuestions } from '@/utils/approvalQuestions'
import { formatTime } from '@/utils/format'

interface Props {
  approval: ApprovalRecord
  onResolve: (requestId: string, body: ResolveApprovalBody) => Promise<void>
}

/**
 * 单条挂起审批的分发入口。
 *
 * AskUserQuestion 虽然也走 can_use_tool 通道, 但语义是「提问」而非「授权」:
 * 它的载荷是 questions, 回包要带 answers —— 给它渲染允许/拒绝只会得到一个
 * 没有答案的 allow。所以这里按载荷分流, 问询交给 ApprovalQuestionCard。
 */
export default function ApprovalCard(props: Props) {
  const questions = parseApprovalQuestions(props.approval)
  if (questions) {
    return <ApprovalQuestionCard {...props} questions={questions} />
  }
  return <ToolApprovalCard {...props} />
}

/**
 * 通用工具审批: 展示工具名/描述/入参, 支持 允许(带入参回显) 与 拒绝(带原因)。
 * allow 必须携带 updated_input (回显或修改后的入参), deny 必须携带 message。
 */
function ToolApprovalCard({ approval, onResolve }: Props) {
  const { message } = App.useApp()
  const [allowOpen, setAllowOpen] = useState(false)
  const [denyOpen, setDenyOpen] = useState(false)
  const [inputText, setInputText] = useState<string | null>(null)
  const [denyText, setDenyText] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const initialInput = JSON.stringify(approval.input ?? {}, null, 2)

  const runResolve = async (body: ResolveApprovalBody) => {
    setSubmitting(true)
    try {
      await onResolve(approval.request_id, body)
      setAllowOpen(false)
      setDenyOpen(false)
      setDenyText('')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '审批操作失败')
    } finally {
      setSubmitting(false)
    }
  }

  const openAllow = () => {
    setInputText(null)
    setAllowOpen(true)
  }

  const handleAllow = () => {
    let updated_input: Record<string, unknown>
    try {
      updated_input = inputText === null ? {} : JSON.parse(inputText)
    } catch {
      message.error('工具入参不是合法 JSON, 请修正后再允许')
      return
    }
    void runResolve({ behavior: 'allow', updated_input })
  }

  const handleDeny = () => {
    if (!denyText.trim()) {
      message.warning('拒绝审批需要填写原因')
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
            <Tag color="orange">{approval.tool_name}</Tag>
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
        {approval.description && (
          <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
            {approval.description}
          </Typography.Paragraph>
        )}
        <pre
          style={{
            margin: 0,
            fontSize: 12,
            overflowX: 'auto',
            background: 'rgba(0,0,0,0.04)',
            padding: 8,
            borderRadius: 6,
          }}
        >
          {initialInput}
        </pre>
        {approval.permission_suggestions.length > 0 && (
          <Typography.Text type="secondary" style={{ display: 'block', marginTop: 8 }}>
            建议权限: {approval.permission_suggestions.map((s) => s.mode ?? s.label ?? JSON.stringify(s)).join(', ')}
          </Typography.Text>
        )}
        <Divider style={{ margin: '12px 0' }} />
        <Space>
          <Button type="primary" icon={<CheckOutlined />} onClick={openAllow}>
            允许
          </Button>
          <Button danger icon={<CloseOutlined />} onClick={() => setDenyOpen(true)}>
            拒绝
          </Button>
        </Space>
      </Card>

      <Modal
        title={`允许工具: ${approval.tool_name}`}
        open={allowOpen}
        onOk={handleAllow}
        onCancel={() => setAllowOpen(false)}
        confirmLoading={submitting}
        okText="确认允许"
        width={640}
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
          编辑工具入参 (原生 JSON), 将作为 updatedInput 回显给 CLI:
        </Typography.Paragraph>
        <Input.TextArea
          value={inputText === null ? initialInput : inputText}
          onChange={(e) => setInputText(e.target.value)}
          autoSize={{ minRows: 6, maxRows: 16 }}
          style={{ fontFamily: 'monospace', fontSize: 12 }}
        />
      </Modal>

      <Modal
        title="拒绝工具调用"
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