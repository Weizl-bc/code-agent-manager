import { type ReactNode } from 'react'
import ReactMarkdown from 'react-markdown'
import rehypeSanitize from 'rehype-sanitize'
import remarkBreaks from 'remark-breaks'
import remarkGfm from 'remark-gfm'

import CodeBlock from '@/components/code-block'

/** 终端风 Markdown 排版样式 (作用域仅限 .md-content, 与全站暗色主题一致) */
const STYLE = `
.md-content{
  line-height:1.7; color:#94a3b8; font-size:14px; word-break:break-word;
}
.md-content>*:first-child{ margin-top:0; }
.md-content>*:last-child{ margin-bottom:0; }
.md-content h1,.md-content h2,.md-content h3,.md-content h4,.md-content h5,.md-content h6{
  line-height:1.3; font-weight:600; color:#f8fafc; margin:.9em 0 .4em;
}
.md-content h1{ font-size:1.45em; padding-bottom:.25em; border-bottom:1px solid #1e293b; }
.md-content h2{ font-size:1.25em; padding-bottom:.2em; border-bottom:1px solid #1e293b; }
.md-content h3{ font-size:1.1em; }
.md-content p{ margin:.5em 0; }
.md-content a{ color:#38bdf8; text-decoration:none; border-bottom:1px solid rgba(56,189,248,.35); text-underline-offset:2px; }
.md-content a:hover{ border-bottom-color:#38bdf8; }
.md-content strong{ font-weight:600; color:#f8fafc; }
.md-content ul,.md-content ol{ margin:.4em 0; padding-left:1.5em; }
.md-content li{ margin:.15em 0; }
.md-content ul li::marker{ color:#22c55e; }
.md-content blockquote{
  margin:.6em 0; padding:.35em .9em; border-left:3px solid #334155;
  background:rgba(148,163,184,.06); color:#94a3b8; border-radius:0 8px 8px 0;
}
.md-content hr{ margin:1em 0; border:none; border-top:1px solid #1e293b; }
.md-content table{ border-collapse:collapse; width:100%; font-size:13px; }
.md-content th{ background:#0f172a; font-weight:600; color:#94a3b8; }
.md-content th,.md-content td{ border:1px solid #1e293b; padding:6px 10px; text-align:left; }
.md-content code{
  font-family:'JetBrains Mono',ui-monospace,SFMono-Regular,SF Mono,Menlo,Consolas,monospace;
  font-size:.875em;
}
.md-content code.md-inline-code{
  background:rgba(56,189,248,.12); color:#7dd3fc; padding:1px 6px; border-radius:5px;
}
.md-content del{ opacity:.75; }
.md-content input[type=checkbox]{ margin-right:6px; accent-color:#22c55e; vertical-align:-2px; }
.md-content .md-table-wrap{ overflow-x:auto; margin:.5em 0; border-radius:8px; }
.md-content details{ margin:.5em 0; padding:.4em .8em; background:#0f172a; border-radius:8px; }
.md-content summary{ cursor:pointer; font-weight:600; color:#94a3b8; }
.id-img{ max-width:100%; border-radius:8px; }
`

// 样式全局只注入一次: 一条消息里有多个 markdown 块, 每块都渲染 <style> 的话,
// 长日志会往 DOM 里塞进成百上千个重复样式节点 (每次重渲染还会重新解析一遍)。
const STYLE_ID = 'md-content-style'
if (typeof document !== 'undefined') {
  let el = document.getElementById(STYLE_ID)
  if (!el) {
    el = document.createElement('style')
    el.id = STYLE_ID
    document.head.appendChild(el)
  }
  el.textContent = STYLE
}

/** 把 React 子节点扁平化成纯文本 (code 块内容是纯文本串) */
function stringify(children?: ReactNode): string {
  if (typeof children === 'string') return children
  if (Array.isArray(children)) return children.map(stringify).join('')
  return ''
}

function resolveLanguage(className?: string): { lang?: string; label?: string } {
  const m = /language-([\w-]+)/.exec(className ?? '')
  const lang = m?.[1]?.toLowerCase()
  if (!lang) return {}
  return { lang, label: lang }
}

/** 代码组件: inline 代码 → 内联标签; 块代码 → CodeBlock (复用 prism 高亮) */
function Code({
  className,
  children,
}: {
  className?: string
  children?: ReactNode
}) {
  const text = stringify(children)
  const language = resolveLanguage(className)
  const isInline = !language.lang && !text.includes('\n')
  if (isInline) {
    return <code className="md-inline-code">{children}</code>
  }
  return <CodeBlock code={text.replace(/\n$/, '')} {...language} />
}

/** 现代 Markdown 渲染: react-markdown v10 (unified/micromark 引擎) + GFM + 防 XSS + 换行保留 */
export default function MarkdownContent({ content }: { content: string }) {
  return (
    <div className="md-content">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkBreaks]}
        rehypePlugins={[rehypeSanitize]}
        components={{
          pre: ({ children }) => <>{children}</>,
          code: Code,
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noreferrer">
              {children}
            </a>
          ),
          img: ({ src, alt }) => <img className="id-img" src={src} alt={alt} />,
          table: ({ children }) => (
            <div className="md-table-wrap">
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  )
}