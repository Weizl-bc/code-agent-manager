import { App, Alert, Button, Form, Input, InputNumber, Modal, Select, Space, Typography } from 'antd'
import { MinusCircleOutlined, PlusOutlined } from '@ant-design/icons'
import { useEffect, useMemo, useState } from 'react'

import { useModelSettings } from '@/hooks/useModelSettings'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import SkillFilesEditor from '@/components/skill-files-editor'
import type { CreateSkillIterationPayload, SkillFilePayload } from '@/types'

interface Props {
  open: boolean
  onClose: () => void
  onCreate: (payload: CreateSkillIterationPayload) => Promise<void>
}

interface FormValues {
  name: string
  skill_source: 'inline' | 'library' | 'package'
  skill_slug?: string
  skill_text?: string
  model?: string
  context_window?: number | null
  param_keys: string[]
  template: string
  timeout_seconds: number
}

export const DEFAULT_TEMPLATE =
  '请使用「{{skill_name}}」skill 完成下面的测试任务。\n\n' +
  '入参文件 (JSON, 值为相对工作目录的文件路径):\n{{params_json}}\n\n' +
  '要求:\n' +
  '1. 直接读取上述文件获取入参, 不要要求用户重新粘贴内容;\n' +
  '2. 严格按该 skill 的指引执行;\n' +
  '3. 如需运行脚本, 使用脚本在本 skill 目录内的完整路径;\n' +
  '4. 结束时汇报: 调用了哪些脚本、各自退出码、产物文件位置、最终结论。'

function frontmatterName(text: string): string {
  const m = /^---\n([\s\S]*?)\n---/.exec(text)
  if (!m) return ''
  const line = m[1].split('\n').find((l) => l.trim().startsWith('name:'))
  return line ? line.split(':').slice(1).join(':').trim().replace(/^["']|["']$/g, '') : ''
}

export default function CreateIterationModal({ open, onClose, onCreate }: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm<FormValues>()
  const [submitting, setSubmitting] = useState(false)
  const { items: skillLibrary, loading: skillsLoading } = useSkillLibrary()
  const { settings: modelSettings, loading: modelsLoading } = useModelSettings()
  const [source, setSource] = useState<'inline' | 'library' | 'package'>('inline')
  const [template, setTemplate] = useState(DEFAULT_TEMPLATE)
  const [skillText, setSkillText] = useState('')
  const [files, setFiles] = useState<SkillFilePayload[]>([])

  useEffect(() => {
    if (!open) return
    form.resetFields()
    form.setFieldsValue({
      skill_source: 'inline',
      model: modelSettings?.default_model,
      param_keys: [''],
      template: DEFAULT_TEMPLATE,
      timeout_seconds: 600,
    })
    setSource('inline')
    setTemplate(DEFAULT_TEMPLATE)
    setSkillText('')
    setFiles([])
  }, [open, form, modelSettings?.default_model])

  const preview = useMemo(() => {
    const name =
      source === 'inline'
        ? frontmatterName(skillText)
        : source === 'package'
          ? frontmatterName(files.find((f) => f.path === 'SKILL.md')?.content ?? '')
          : form.getFieldValue('skill_slug') || ''
    const builtin: Record<string, string> = {
      skill_name: name || '(skill 名)',
      skill_slug: name || '(slug)',
      params_json: '{}',
    }
    return template.replace(/\{\{\s*([A-Za-z0-9_]+)\s*\}\}/g, (whole, key: string) =>
      key in builtin ? builtin[key] : whole,
    )
  }, [template, skillText, source, files, form])

  const handleOk = async () => {
    let values: FormValues
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    const keys: string[] = []
    for (const k of values.param_keys ?? []) {
      const key = typeof k === 'string' ? k.trim() : ''
      if (key && !keys.includes(key)) keys.push(key)
    }
    let skillTextPayload: string | undefined
    let filesPayload: SkillFilePayload[] | undefined
    if (values.skill_source === 'package') {
      const md = files.find((f) => f.path === 'SKILL.md')
      if (!md?.content?.trim()) {
        message.error('技能包须包含 SKILL.md')
        return
      }
      skillTextPayload = md.content
      filesPayload = files.filter((f) => f.path !== 'SKILL.md')
    } else if (values.skill_source === 'inline') {
      if (!values.skill_text?.trim()) {
        message.error('请粘贴 SKILL.md 内容')
        return
      }
      skillTextPayload = values.skill_text
    } else if (!values.skill_slug) {
      message.error('请选择技能库中的 skill')
      return
    }
    setSubmitting(true)
    try {
      const payload: CreateSkillIterationPayload = {
        name: values.name,
        skill_source: values.skill_source === 'library' ? 'library' : 'inline',
        skill_slug: values.skill_source === 'library' ? values.skill_slug : undefined,
        skill_text: skillTextPayload,
        files: filesPayload,
        param_keys: keys,
        template: values.template || DEFAULT_TEMPLATE,
        default_model: values.model,
        context_window: values.context_window ?? undefined,
        timeout_seconds: values.timeout_seconds,
        judge_enabled: true,
      }
      await onCreate(payload)
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '创建迭代失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title="新建 Skill 迭代"
      open={open}
      onCancel={onClose}
      width={760}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={submitting} onClick={() => void handleOk()}>
            创建迭代
          </Button>
        </Space>
      }
    >
      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 12 }}
        message="运行将以 bypass 权限执行 skill 内脚本"
        description="测试实例无人值守自动运行。请仅测试你信任的 skill。入参键名/数量创建后不可改，仅用例取值可变。"
      />
      <Form
        form={form}
        layout="vertical"
        onValuesChange={(changed) => {
          if (changed.skill_source) setSource(changed.skill_source)
          if (changed.template !== undefined) setTemplate(changed.template)
          if (changed.skill_text !== undefined) setSkillText(changed.skill_text)
        }}
      >
        <Form.Item name="name" label="迭代名称" rules={[{ required: true, message: '请输入迭代名称' }]}>
          <Input placeholder="例如：palette-helper 配色 skill 迭代" maxLength={200} />
        </Form.Item>

        <Form.Item name="skill_source" label="初版 Skill 来源" initialValue="inline">
          <Select
            options={[
              { value: 'inline', label: '粘贴 SKILL.md 文本' },
              { value: 'library', label: '从技能库选择' },
              { value: 'package', label: '上传技能包（zip / 文件夹 / 单个 SKILL.md）' },
            ]}
          />
        </Form.Item>

        {source === 'library' ? (
          <Form.Item name="skill_slug" label="选择 skill" rules={[{ required: true, message: '请选择 skill' }]}>
            <Select
              loading={skillsLoading}
              placeholder="技能库中的 skill"
              options={skillLibrary.map((s) => ({ value: s.slug, label: `${s.slug} — ${s.description}` }))}
              showSearch
              optionFilterProp="label"
            />
          </Form.Item>
        ) : source === 'package' ? (
          <Form.Item label="技能包文件（须含 SKILL.md，可加 scripts/reference 等 py 文件）" required>
            <SkillFilesEditor files={files} onChange={setFiles} />
          </Form.Item>
        ) : (
          <Form.Item name="skill_text" label="SKILL.md 全文（初版 v1）" rules={[{ required: true, message: '请粘贴 SKILL.md 内容' }]}>
            <Input.TextArea
              rows={8}
              placeholder={'---\nname: my-skill\ndescription: ...\n---\n\n# 正文…'}
              style={{ fontFamily: 'monospace', fontSize: 12 }}
            />
          </Form.Item>
        )}

        <Form.Item label="入参键名（创建后不可改，用例仅填取值）">
          <Form.List name="param_keys">
            {(fields, { add, remove }) => (
              <Space direction="vertical" style={{ width: '100%' }} size={6}>
                {fields.map((field) => (
                  <Space key={field.key} align="start" style={{ display: 'flex' }}>
                    <Form.Item name={[field.name]} noStyle>
                      <Input placeholder="参数键名，如 prd_text" style={{ width: 320 }} />
                    </Form.Item>
                    <MinusCircleOutlined onClick={() => remove(field.name)} style={{ marginTop: 6 }} />
                  </Space>
                ))}
                <Button type="dashed" icon={<PlusOutlined />} onClick={() => add('')} block>
                  添加入参键
                </Button>
              </Space>
            )}
          </Form.List>
        </Form.Item>

        <Form.Item name="model" label="默认模型">
          <Select
            placeholder="请选择模型"
            loading={modelsLoading}
            options={(modelSettings?.available_models ?? []).map((m) => ({ value: m, label: m }))}
          />
        </Form.Item>

        <Form.Item name="context_window" label="上下文窗口" extra="声明实例上下文窗口，同时作为自动压缩阈值；实际可用上限受模型真实窗口约束。">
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

        <Form.Item name="timeout_seconds" label="单用例超时（秒）">
          <InputNumber min={30} style={{ width: '100%' }} />
        </Form.Item>

        <Form.Item name="template" label="任务模板" initialValue={DEFAULT_TEMPLATE}>
          <Input.TextArea rows={5} style={{ fontFamily: 'monospace', fontSize: 12 }} />
        </Form.Item>

        <Typography.Text type="secondary" style={{ fontSize: 12 }}>渲染预览（取值在测试集中填写）</Typography.Text>
        <pre
          style={{
            background: 'var(--t-panel2)',
            border: '1px solid var(--t-border)',
            borderRadius: 6,
            padding: 10,
            fontSize: 12,
            maxHeight: 180,
            overflow: 'auto',
            whiteSpace: 'pre-wrap',
            color: 'var(--t-muted)',
          }}
        >
          {preview}
        </pre>
      </Form>
    </Modal>
  )
}