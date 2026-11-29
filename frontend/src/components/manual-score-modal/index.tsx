import { App, Button, Input, InputNumber, Modal, Space, Typography } from 'antd'
import { useState } from 'react'

import { skillTestApi } from '@/api/skillTests'
import type { SkillTest } from '@/types'

interface Props {
  open: boolean
  run: SkillTest | null
  onClose: () => void
  onSaved: () => void
}

/** 人工评分弹窗: 0-100 分 + 评语, 覆盖 AI 评分. */
export default function ManualScoreModal({ open, run, onClose, onSaved }: Props) {
  const { message } = App.useApp()
  const [score, setScore] = useState<number | null>(null)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)

  const init = () => {
    setScore(run?.score ?? null)
    setReason(run?.score_reason ?? '')
  }

  const submit = async () => {
    if (!run) return
    if (score == null || score < 0 || score > 100) {
      message.error('请输入 0-100 的评分')
      return
    }
    setBusy(true)
    try {
      await skillTestApi.setScore(run.id, score, reason)
      message.success('已保存评分')
      onSaved()
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '评分失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title="人工评分"
      open={open}
      onCancel={onClose}
      afterOpenChange={(o) => o && init()}
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={busy} onClick={() => void submit()}>
            保存评分
          </Button>
        </Space>
      }
    >
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        人工评分将覆盖 AI 评委结果，并阻止后续自动评判覆盖。
      </Typography.Paragraph>
      <Space direction="vertical" style={{ width: '100%' }} size={12}>
        <div>
          <Typography.Text>评分（0-100）</Typography.Text>
          <InputNumber
            min={0}
            max={100}
            value={score}
            onChange={(v) => setScore(v)}
            style={{ width: '100%', marginTop: 4 }}
          />
        </div>
        <div>
          <Typography.Text>评语</Typography.Text>
          <Input.TextArea
            rows={4}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="说明扣分/加分点"
            style={{ marginTop: 4 }}
          />
        </div>
      </Space>
    </Modal>
  )
}