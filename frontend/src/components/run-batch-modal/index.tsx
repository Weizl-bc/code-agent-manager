import { App, Button, Form, InputNumber, Modal, Select, Space } from 'antd'
import { useEffect, useState } from 'react'

import { skillIterationApi } from '@/api/skillIterations'
import { useModelSettings } from '@/hooks/useModelSettings'
import type { SkillTestBatch, SkillTestSet, SkillVersion } from '@/types'

interface Props {
  open: boolean
  iterationId: string
  versions: SkillVersion[]
  testSets: SkillTestSet[]
  onClose: () => void
  onStarted: (batch: SkillTestBatch) => void
}

interface FormValues {
  version_id: string
  test_set_id: string
  model?: string
  context_window?: number | null
  timeout_seconds?: number
}

/** 发起运行: 选择版本 × 测试集, 后台串行执行每个用例. */
export default function RunBatchModal({ open, iterationId, versions, testSets, onClose, onStarted }: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm<FormValues>()
  const [busy, setBusy] = useState(false)
  const { settings: modelSettings } = useModelSettings()

  useEffect(() => {
    if (!open) return
    form.resetFields()
    form.setFieldsValue({
      version_id: versions[versions.length - 1]?.id,
      test_set_id: testSets[0]?.id,
    })
    // 仅在打开时初始化一次; 不要把 versions/testSets 放进依赖,
    // 否则详情页每 4s 轮询产生的新数组引用会重跑此 effect 并清空用户输入。
  }, [open, form])

  const submit = async () => {
    let values: FormValues
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    setBusy(true)
    try {
      const batch = await skillIterationApi.startBatch(iterationId, {
        version_id: values.version_id,
        test_set_id: values.test_set_id,
        model: values.model,
        context_window: values.context_window ?? null,
        timeout_seconds: values.timeout_seconds,
      })
      message.success('已发起批量运行，后台串行执行')
      onStarted(batch)
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '发起运行失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title="发起运行"
      open={open}
      onCancel={onClose}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={busy} onClick={() => void submit()}>
            创建并运行
          </Button>
        </Space>
      }
    >
      <Form form={form} layout="vertical">
        <Form.Item name="version_id" label="版本" rules={[{ required: true, message: '请选择版本' }]}>
          <Select
            options={versions.map((v) => ({ value: v.id, label: `v${v.version}${v.change_note ? ` — ${v.change_note}` : ''}` }))}
          />
        </Form.Item>
        <Form.Item name="test_set_id" label="测试集" rules={[{ required: true, message: '请选择测试集' }]}>
          <Select
            options={testSets.map((s) => ({ value: s.id, label: `${s.name}（${s.case_count ?? 0} 用例）` }))}
          />
        </Form.Item>
        <Form.Item name="model" label="模型（可选，缺省用迭代默认）">
          <Select
            allowClear
            placeholder="迭代默认模型"
            options={(modelSettings?.available_models ?? []).map((m) => ({ value: m, label: m }))}
          />
        </Form.Item>
        <Form.Item name="context_window" label="上下文窗口（可选，缺省用迭代设置）">
          <Select
            allowClear
            placeholder="迭代设置"
            options={[
              { value: 200_000, label: '200K' },
              { value: 500_000, label: '500K' },
              { value: 1_000_000, label: '1M' },
            ]}
          />
        </Form.Item>
        <Form.Item name="timeout_seconds" label="单用例超时（秒，可选）">
          <InputNumber min={30} style={{ width: '100%' }} placeholder="600" />
        </Form.Item>
      </Form>
    </Modal>
  )
}