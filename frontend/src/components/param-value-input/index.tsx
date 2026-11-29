import { App, Button, Input, Space, Tooltip } from 'antd'
import { UploadOutlined } from '@ant-design/icons'
import { useRef, type ChangeEvent, type CSSProperties } from 'react'

interface Props {
  value?: string
  onChange?: (value: string) => void
  placeholder?: string
  minRows?: number
  maxRows?: number
  style?: CSSProperties
}

/** 参数值输入: 多行文本 + 导入 txt/md/json (UTF-8 失败回退 GBK). 供用例编辑器/创建弹窗复用. */
export default function ParamValueInput({
  value,
  onChange,
  placeholder = '参数值（可导入 txt/md/json）',
  minRows = 1,
  maxRows = 6,
  style,
}: Props) {
  const { message } = App.useApp()
  const fileRef = useRef<HTMLInputElement>(null)

  const handleFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    try {
      const buf = await file.arrayBuffer()
      let text: string
      try {
        text = new TextDecoder('utf-8', { fatal: true }).decode(buf)
      } catch {
        text = new TextDecoder('gbk').decode(buf)
      }
      onChange?.(text)
      message.success(`已导入 ${file.name}`)
    } catch {
      message.error('文件读取失败')
    }
  }

  return (
    <Space.Compact style={{ width: '100%', ...style }}>
      <Input.TextArea
        value={value}
        onChange={(e) => onChange?.(e.target.value)}
        placeholder={placeholder}
        autoSize={{ minRows, maxRows }}
      />
      <Tooltip title="导入 txt/md/json 文件内容作为参数值">
        <Button icon={<UploadOutlined />} onClick={() => fileRef.current?.click()} />
      </Tooltip>
      <input
        ref={fileRef}
        type="file"
        accept=".txt,.md,.json,text/plain,text/markdown,application/json"
        style={{ display: 'none' }}
        onChange={handleFile}
      />
    </Space.Compact>
  )
}