import { CopyOutlined, CheckOutlined } from '@ant-design/icons'
import { App, Button, Space, Typography } from 'antd'
import { Highlight, themes } from 'prism-react-renderer'
import { useState } from 'react'

import { useUiPrefs } from '@/store/uiPrefs'

/** 单块代码最多渲染的行数, 超长只渲染前 N 行 (可复制全文, 避免海量 DOM 拖慢页面) */
const MAX_RENDERED_LINES = 1500

/** 代码块最大可视高度, 超出滚动 */
const MAX_HEIGHT = 360

interface CodeBlockProps {
  code: string
  /** 可识别的语言名 (未知语言自动退化为纯文本高亮) */
  language?: string | null
  /** 顶部标签文案, 默认取 language 或 "code" */
  label?: string
}

/** 语法高亮代码块 — 基于 prism-react-renderer (Docusaurus 同款) */
export default function CodeBlock({ code, language = null, label }: CodeBlockProps) {
  const { message } = App.useApp()
  const [copied, setCopied] = useState(false)
  const themeMode = useUiPrefs((s) => s.theme)

  const trimmed = code.replace(/\n+$/, '')
  const lines = trimmed.split('\n')
  const total = lines.length
  const visibleLines = total > MAX_RENDERED_LINES ? lines.slice(0, MAX_RENDERED_LINES) : lines
  const displayLabel = label ?? (language || 'code')
  const lang = language ?? 'plaintext'

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code.replace(/\n+$/, ''))
      setCopied(true)
      message.success('已复制')
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      message.error('复制失败')
    }
  }

  return (
    <div
      className="code-block"
      style={{
        borderRadius: 6,
        overflow: 'hidden',
        border: '1px solid var(--t-border)',
        fontSize: 12,
        marginBottom: 4,
      }}
    >
      <Space
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          padding: '2px 8px',
          background: 'var(--t-panel2)',
          borderBottom: '1px solid var(--t-border)',
        }}
      >
        <Typography.Text
          style={{ fontSize: 12, color: 'var(--t-dim)', fontFamily: 'var(--t-mono)' }}
        >
          {displayLabel}
        </Typography.Text>
        <Button
          type="text"
          size="small"
          icon={copied ? <CheckOutlined style={{ color: 'var(--t-green)' }} /> : <CopyOutlined />}
          onClick={handleCopy}
        >
          {copied ? '已复制' : '复制'}
        </Button>
      </Space>
      <Highlight
        code={visibleLines.join('\n')}
        language={lang}
        theme={themeMode === 'dark' ? themes.vsDark : themes.github}
      >
        {({ tokens, getLineProps, getTokenProps }) => (
          <pre
            style={{
              margin: 0,
              maxHeight: MAX_HEIGHT,
              overflow: 'auto',
              padding: 8,
              lineHeight: 1.55,
            }}
          >
            {tokens.map((line, i) => (
              <div key={i} {...getLineProps({ line, key: i })} style={{ whiteSpace: 'pre' }}>
                {line.map((token, j) => (
                  <span key={j} {...getTokenProps({ token })} />
                ))}
              </div>
            ))}
          </pre>
        )}
      </Highlight>
      {total > MAX_RENDERED_LINES ? (
        <Typography.Text
          type="secondary"
          style={{ display: 'block', textAlign: 'center', padding: '4px 0', fontSize: 12 }}
        >
          ∥ 内容过长, 已省略 {total - MAX_RENDERED_LINES} 行 (复制可得全文)
        </Typography.Text>
      ) : null}
    </div>
  )
}