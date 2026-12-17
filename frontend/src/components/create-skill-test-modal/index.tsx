import { App, Alert, Button, Form, Input, Modal, Select, Space, Tooltip, Typography } from 'antd'
import { MinusCircleOutlined, PlusOutlined, UploadOutlined } from '@ant-design/icons'
import { useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'

import { useModelSettings } from '@/hooks/useModelSettings'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import type { CreateSkillTestPayload } from '@/types'

interface Props {
  open: boolean
  onClose: () => void
  onCreate: (payload: CreateSkillTestPayload) => Promise<void>
}

interface ParamRow {
  key: string
  value: string
}

interface FormValues {
  name: string
  skill_source: 'inline' | 'library'
  skill_slug?: string
  skill_text?: string
  model: string
  params: ParamRow[]
  template: string
}

export const DEFAULT_TEMPLATE =
  '请使用「{{skill_name}}」skill 完成下面的测试任务。\n\n' +
  '入参文件 (JSON, 值为相对工作目录的文件路径):\n{{params_json}}\n\n' +
  '要求:\n' +
  '1. 直接读取上述文件获取入参, 不要要求用户重新粘贴内容;\n' +
  '2. 严格按该 skill 的指引执行;\n' +
  '3. 如需运行脚本, 使用脚本在本 skill 目录内的完整路径;\n' +
  '4. 结束时汇报: 调用了哪些脚本、各自退出码、产物文件位置、最终结论。'

/** 与后端 param_input_files 一致的路径预览 (inputs/<键名>.<扩展名>). */
function inputPath(key: string, value: string): string {
  const stem =
    key.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._-]+|[._-]+$/g, '').slice(0, 64) || 'param'
  const head = value.trimStart()
  let ext = '.txt'
  if (head.startsWith('{') || head.startsWith('[')) {
    try {
      JSON.parse(value)
      ext = '.json'
    } catch {
      // 非合法 JSON, 按文本落盘
    }
  } else if (head.startsWith('#') || head.startsWith('---\n') || head.startsWith('---\r\n')) {
    ext = '.md'
  }
  return `inputs/${stem}${ext}`
}

/** 从 SKILL.md frontmatter 粗取 name (仅用于预览). */
function frontmatterName(text: string): string {
  const m = /^---\n([\s\S]*?)\n---/.exec(text)
  if (!m) return ''
  const line = m[1].split('\n').find((l) => l.trim().startsWith('name:'))
  return line ? line.split(':').slice(1).join(':').trim().replace(/^["']|["']$/g, '') : ''
}

export default function CreateSkillTestModal({ open, onClose, onCreate }: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm<FormValues>()
  const [submitting, setSubmitting] = useState(false)
  const { items: skillLibrary, loading: skillsLoading } = useSkillLibrary()
  const { settings: modelSettings, loading: modelsLoading } = useModelSettings()
  const [source, setSource] = useState<'inline' | 'library'>('inline')
  const [template, setTemplate] = useState(DEFAULT_TEMPLATE)
  const [skillText, setSkillText] = useState('')
  const [params, setParams] = useState<ParamRow[]>([])

  const fileInputRef = useRef<HTMLInputElement>(null)
  const importTargetRef = useRef<number | null>(null)

  const handleImportClick = (fieldName: number) => {
    importTargetRef.current = fieldName
    fileInputRef.current?.click()
  }

  const handleImportFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    const target = importTargetRef.current
    e.target.value = ''
    if (!file || target == null) return
    try {
      const buf = await file.arrayBuffer()
      let text: string
      try {
        text = new TextDecoder('utf-8', { fatal: true }).decode(buf)
      } catch {
        // Windows 中文 txt 常为 GBK/ANSI, UTF-8 解码失败时回退
        text = new TextDecoder('gbk').decode(buf)
      }
      form.setFieldValue(['params', target, 'value'], text)
      const next = form.getFieldValue('params')
      setParams(Array.isArray(next) ? next : [])
      message.success(`已导入 ${file.name}`)
    } catch {
      message.error('文件读取失败')
    }
  }

  useEffect(() => {
    if (!open) return
    form.resetFields()
    form.setFieldsValue({
      skill_source: 'inline',
      model: modelSettings?.default_model,
      params: [{ key: '', value: '' }],
      template: DEFAULT_TEMPLATE,
    })
    setSource('inline')
    setTemplate(DEFAULT_TEMPLATE)
    setSkillText('')
    setParams([{ key: '', value: '' }])
  }, [open, form, modelSettings?.default_model])

  // 模型清单异步加载: 打开时若尚未就绪, 就绪后补填默认模型 (不覆盖用户已选)
  useEffect(() => {
    if (open && modelSettings?.default_model && !form.getFieldValue('model')) {
      form.setFieldValue('model', modelSettings.default_model)
    }
  }, [open, modelSettings?.default_model, form])

  const preview = useMemo(() => {
    const files: Record<string, string> = {}
    const used = new Set<string>()
    for (const p of params ?? []) {
      const k = typeof p?.key === 'string' ? p.key.trim() : ''
      if (!k) continue
      const base = inputPath(k, p?.value ?? '')
      let path = base
      let n = 2
      while (used.has(path.toLowerCase())) {
        const dot = base.lastIndexOf('.')
        path = `${base.slice(0, dot)}-${n}${base.slice(dot)}`
        n += 1
      }
      used.add(path.toLowerCase())
      files[k] = path
    }
    const name = source === 'inline' ? frontmatterName(skillText) : form.getFieldValue('skill_slug') || ''
    const builtin: Record<string, string> = {
      skill_name: name || '(skill 名)',
      skill_slug: name || '(slug)',
      params_json: JSON.stringify(files, null, 2),
    }
    return template.replace(/\{\{\s*([A-Za-z0-9_]+)\s*\}\}/g, (whole, key: string) =>
      key in builtin ? builtin[key] : key in files ? files[key] : whole,
    )
  }, [template, params, skillText, source, form])

  const handleOk = async () => {
    let values: FormValues
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    const paramObj: Record<string, string> = {}
    for (const p of values.params ?? []) {
      const k = typeof p?.key === 'string' ? p.key.trim() : ''
      if (k) paramObj[k] = p?.value ?? ''
    }
    if (values.skill_source === 'inline' && !values.skill_text?.trim()) {
      message.error('请粘贴 SKILL.md 内容')
      return
    }
    if (values.skill_source === 'library' && !values.skill_slug) {
      message.error('请选择技能库中的 skill')
      return
    }
    setSubmitting(true)
    try {
      const payload: CreateSkillTestPayload = {
        name: values.name,
        skill_source: values.skill_source,
        skill_slug: values.skill_source === 'library' ? values.skill_slug : undefined,
        skill_text: values.skill_source === 'inline' ? values.skill_text : undefined,
        params: paramObj,
        template: values.template || DEFAULT_TEMPLATE,
        model: values.model,
      }
      await onCreate(payload)
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '创建测试失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title="新建 Skill 测试"
      open={open}
      onCancel={onClose}
      width={760}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={submitting} onClick={() => void handleOk()}>
            创建并运行
          </Button>
        </Space>
      }
    >
      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 12 }}
        title="运行将以 bypass 权限执行 skill 内脚本"
        description="测试实例无人值守自动运行，会执行 skill 指引中的命令/脚本。请仅测试你信任的 skill。"
      />
      <Form
        form={form}
        layout="vertical"
        onValuesChange={(changed) => {
          if (changed.skill_source) setSource(changed.skill_source)
          if (changed.template !== undefined) setTemplate(changed.template)
          if (changed.skill_text !== undefined) setSkillText(changed.skill_text)
          if (changed.params) setParams(Array.isArray(changed.params) ? changed.params : [])
        }}
      >
        <Form.Item
          name="name"
          label="测试名称"
          rules={[{ required: true, message: '请输入测试名称' }]}
        >
          <Input placeholder="例如：palette-helper 配色测试" maxLength={200} />
        </Form.Item>

        <Form.Item name="skill_source" label="Skill 来源" initialValue="inline">
          <Select
            options={[
              { value: 'inline', label: '粘贴 SKILL.md 文本（单个文本 skill）' },
              { value: 'library', label: '从技能库选择' },
            ]}
          />
        </Form.Item>

        {source === 'library' ? (
          <Form.Item
            name="skill_slug"
            label="选择 skill"
            rules={[{ required: true, message: '请选择 skill' }]}
          >
            <Select
              loading={skillsLoading}
              placeholder="技能库中的 skill"
              options={skillLibrary.map((s) => ({ value: s.slug, label: `${s.slug} — ${s.description}` }))}
              showSearch
              optionFilterProp="label"
            />
          </Form.Item>
        ) : (
          <Form.Item
            name="skill_text"
            label="SKILL.md 全文"
            rules={[{ required: true, message: '请粘贴 SKILL.md 内容' }]}
          >
            <Input.TextArea
              rows={8}
              placeholder={'---\nname: my-skill\ndescription: ...\n---\n\n# 正文…'}
              style={{ fontFamily: 'monospace', fontSize: 12 }}
            />
          </Form.Item>
        )}

        <Form.Item
          name="model"
          label="模型"
          rules={[{ required: true, message: '请选择模型' }]}
          extra={
            modelSettings?.default_model
              ? `系统默认: ${modelSettings.default_model}`
              : '可选项来自「系统设置 → 可用模型」'
          }
        >
          <Select
            placeholder="请选择模型"
            loading={modelsLoading}
            options={(modelSettings?.available_models ?? []).map((m) => ({ value: m, label: m }))}
            notFoundContent={
              modelSettings && modelSettings.available_models.length === 0
                ? '暂无可用模型, 请先在「系统设置」中配置'
                : undefined
            }
          />
        </Form.Item>

        <Form.Item
          label="入参（值写入工作区 inputs/，模板中的 {{key}} 解析为文件路径）"
        >
          <Form.List name="params">
            {(fields, { add, remove }) => (
              <Space direction="vertical" style={{ width: '100%' }} size={6}>
                {fields.map((field) => (
                  <Space key={field.key} align="start" style={{ display: 'flex' }}>
                    <Form.Item name={[field.name, 'key']} noStyle>
                      <Input placeholder="参数名" style={{ width: 160 }} />
                    </Form.Item>
                    <Form.Item name={[field.name, 'value']} noStyle>
                      <Input.TextArea
                        placeholder="参数值（可导入 txt/md/json）"
                        autoSize={{ minRows: 1, maxRows: 6 }}
                        style={{ width: 320 }}
                      />
                    </Form.Item>
                    <Tooltip title="导入 txt/md/json 文件内容作为参数值">
                      <Button
                        size="small"
                        icon={<UploadOutlined />}
                        onClick={() => handleImportClick(field.name)}
                      />
                    </Tooltip>
                    <MinusCircleOutlined onClick={() => remove(field.name)} style={{ marginTop: 6 }} />
                  </Space>
                ))}
                <Button type="dashed" icon={<PlusOutlined />} onClick={() => add({ key: '', value: '' })} block>
                  添加入参
                </Button>
              </Space>
            )}
          </Form.List>
        </Form.Item>

        <Form.Item name="template" label="任务模板" initialValue={DEFAULT_TEMPLATE}>
          <Input.TextArea rows={5} style={{ fontFamily: 'monospace', fontSize: 12 }} />
        </Form.Item>

        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          渲染预览
        </Typography.Text>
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
          }}
        >
          {preview}
        </pre>
        <input
          ref={fileInputRef}
          type="file"
          accept=".txt,.md,.json,text/plain,text/markdown,application/json"
          style={{ display: 'none' }}
          onChange={handleImportFile}
        />
      </Form>
    </Modal>
  )
}