import { App, Button, Input, Modal, Space, Tooltip, Typography } from 'antd'
import { ImportOutlined } from '@ant-design/icons'
import { useEffect, useRef, useState, type ChangeEvent } from 'react'

import { skillIterationApi } from '@/api/skillIterations'
import ParamValueInput from '@/components/param-value-input'
import type { SkillTestCase } from '@/types'

interface Props {
  open: boolean
  iterationId: string
  setId: string
  paramKeys: string[]
  editing: SkillTestCase | null
  onClose: () => void
  onSaved: () => void
}

/** 任意 JSON 值 → 参数文本 (对象/数组保留 JSON 结构). */
function toParamValue(value: unknown): string {
  if (value == null) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return JSON.stringify(value, null, 2)
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

/** 用例 JSON 可为 { name, params, expected } 或直接是键值对对象. */
function extractCase(raw: Record<string, unknown>) {
  const src = isPlainObject(raw.params) ? raw.params : raw
  return {
    src,
    name: typeof raw.name === 'string' ? raw.name : '',
    expected: raw.expected == null ? '' : toParamValue(raw.expected),
  }
}

/** 用例编辑: 固定键只读标签 + 取值输入(可导入文件/JSON) + 期望输出. */
export default function CaseEditorModal({ open, iterationId, setId, paramKeys, editing, onClose, onSaved }: Props) {
  const { message } = App.useApp()
  const fileRef = useRef<HTMLInputElement>(null)
  const [name, setName] = useState('')
  const [expected, setExpected] = useState('')
  const [values, setValues] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)

  // 只在弹窗打开或切换到另一个用例时回填一次: 父级每 4s 轮询会传入新的
  // paramKeys 数组引用, 若直接依赖它, 正在编辑的内容会被定时重置回原值。
  const initRef = useRef<string | null>(null)

  useEffect(() => {
    if (!open) {
      initRef.current = null
      return
    }
    const key = editing?.id ?? 'new'
    if (initRef.current === key) return
    initRef.current = key
    setName(editing?.name ?? '')
    setExpected(editing?.expected ?? '')
    const init: Record<string, string> = {}
    for (const k of paramKeys) init[k] = editing?.params?.[k] ?? ''
    setValues(init)
  }, [open, editing, paramKeys])

  /** 只取迭代固定入参键, 缺失补空值 (后端要求键集合完全一致). */
  const buildParams = (src: Record<string, unknown>): Record<string, string> => {
    const out: Record<string, string> = {}
    for (const k of paramKeys) out[k] = k in src ? toParamValue(src[k]) : ''
    return out
  }

  const handleImport = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    let data: unknown
    try {
      data = JSON.parse(await file.text())
    } catch {
      message.error('JSON 解析失败，请检查文件格式')
      return
    }
    const items = Array.isArray(data) ? data : [data]
    if (items.length === 0 || !items.every(isPlainObject)) {
      message.error('JSON 需为对象或对象数组')
      return
    }
    if (items.length > 1 && editing) {
      message.error('编辑模式下只能导入单个用例对象')
      return
    }
    setBusy(true)
    try {
      if (items.length > 1) {
        for (const [i, raw] of (items as Record<string, unknown>[]).entries()) {
          const { src, name: itemName, expected: itemExpected } = extractCase(raw)
          await skillIterationApi.addCase(iterationId, setId, {
            name: itemName || `导入用例 ${i + 1}`,
            params: buildParams(src),
            expected: itemExpected,
          })
        }
        message.success(`已导入 ${items.length} 个用例`)
        onSaved()
        onClose()
        return
      }
      const { src, name: itemName, expected: itemExpected } = extractCase(items[0] as Record<string, unknown>)
      const unknown = Object.keys(src).filter(
        (k) => !paramKeys.includes(k) && k !== 'name' && k !== 'expected' && k !== 'params',
      )
      setValues(buildParams(src))
      if (itemName) setName(itemName)
      if (itemExpected) setExpected(itemExpected)
      message.success(unknown.length ? `已导入，忽略未知键: ${unknown.join(', ')}` : '已导入，确认后保存')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '导入失败')
    } finally {
      setBusy(false)
    }
  }

  const submit = async () => {
    setBusy(true)
    try {
      if (editing) {
        await skillIterationApi.updateCase(iterationId, setId, editing.id, { name, params: values, expected })
      } else {
        await skillIterationApi.addCase(iterationId, setId, { name, params: values, expected })
      }
      message.success('已保存用例')
      onSaved()
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '保存用例失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={editing ? '编辑用例' : '新建用例'}
      open={open}
      onCancel={onClose}
      width={680}
      destroyOnHidden
      footer={
        <Space>
          <Tooltip title="支持单个对象或对象数组；对象可含 name/params/expected，也可直接是键值对">
            <Button icon={<ImportOutlined />} onClick={() => fileRef.current?.click()} disabled={busy}>
              导入 JSON
            </Button>
          </Tooltip>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={busy} onClick={() => void submit()}>保存</Button>
        </Space>
      }
    >
      <input
        ref={fileRef}
        type="file"
        accept=".json,application/json"
        style={{ display: 'none' }}
        onChange={handleImport}
      />
      <Space direction="vertical" style={{ width: '100%' }} size={12}>
        <div>
          <Typography.Text>用例名称</Typography.Text>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="例如：正常 PRD" style={{ marginTop: 4 }} />
        </div>
        {paramKeys.length === 0 && (
          <Typography.Text type="secondary">该迭代无入参键。</Typography.Text>
        )}
        {paramKeys.map((k) => (
          <div key={k}>
            <Typography.Text code>{k}</Typography.Text>
            <div style={{ marginTop: 4 }}>
              <ParamValueInput
                value={values[k] ?? ''}
                onChange={(v) => setValues((prev) => ({ ...prev, [k]: v }))}
                maxRows={8}
              />
            </div>
          </div>
        ))}
        <div>
          <Typography.Text>期望输出 / 验收要点（引导 AI 评委，可选）</Typography.Text>
          <Input.TextArea
            rows={3}
            value={expected}
            onChange={(e) => setExpected(e.target.value)}
            style={{ marginTop: 4 }}
          />
        </div>
      </Space>
    </Modal>
  )
}