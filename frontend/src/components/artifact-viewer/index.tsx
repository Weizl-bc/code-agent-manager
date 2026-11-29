import { Alert, Button, Empty, Space, Spin, Table, Tag, Typography } from 'antd'
import { DownloadOutlined, EyeOutlined, FileOutlined } from '@ant-design/icons'
import { useEffect, useState } from 'react'

import { skillTestApi } from '@/api/skillTests'
import CodeBlock from '@/components/code-block'
import MarkdownContent from '@/components/markdown-content'
import { formatBytes } from '@/utils/format'

interface Artifact {
  path: string
  size: number
  kind: 'text' | 'image' | 'binary'
}

type Preview =
  | { kind: 'text'; content: string; language: string; truncated: boolean }
  | { kind: 'image'; url: string }
  | { kind: 'binary' }
  | null

const KIND_LABEL: Record<string, string> = { image: '图片', text: '文本', binary: '二进制' }

/** 产物面板: 清单 + 在线预览(文本/图片) + 单个下载 + 打包下载. */
export default function ArtifactViewer({ runId }: { runId: string }) {
  const [items, setItems] = useState<Artifact[]>([])
  const [exists, setExists] = useState(true)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [preview, setPreview] = useState<Preview>(null)
  const [previewLoading, setPreviewLoading] = useState(false)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    skillTestApi
      .artifacts(runId)
      .then((d) => { if (!cancelled) { setItems(d.items); setExists(d.exists); setError(null) } })
      .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : '加载失败') })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [runId])

  const openPreview = async (a: Artifact) => {
    setSelected(a.path)
    if (a.kind === 'image') {
      setPreview({ kind: 'image', url: skillTestApi.artifactRawUrl(runId, a.path) })
      return
    }
    if (a.kind === 'binary') {
      setPreview({ kind: 'binary' })
      return
    }
    setPreviewLoading(true)
    try {
      const t = await skillTestApi.artifactText(runId, a.path)
      setPreview({ kind: 'text', content: t.content, language: t.language, truncated: t.truncated })
    } catch (e) {
      setPreview({ kind: 'text', content: `预览失败: ${e instanceof Error ? e.message : ''}`, language: 'text', truncated: false })
    } finally {
      setPreviewLoading(false)
    }
  }

  if (loading) return <div style={{ display: 'grid', placeItems: 'center', padding: 40 }}><Spin tip="加载产物…" /></div>
  if (error) return <Alert type="error" showIcon message="产物加载失败" description={error} />

  return (
    <Space direction="vertical" style={{ width: '100%' }} size={12}>
      <Space style={{ width: '100%', justifyContent: 'space-between' }}>
        <Typography.Text type="secondary">共 {items.length} 个产物文件</Typography.Text>
        <Button icon={<DownloadOutlined />} href={skillTestApi.artifactZipUrl(runId)} disabled={items.length === 0}>
          下载全部 (zip)
        </Button>
      </Space>
      {!exists && <Alert type="warning" showIcon message="工作区已不存在，产物可能已被清理" />}
      {items.length === 0 ? (
        <Empty description="本次运行没有产物文件" />
      ) : (
        <Table<Artifact>
          rowKey="path"
          size="small"
          dataSource={items}
          pagination={false}
          columns={[
            {
              title: '文件', dataIndex: 'path',
              render: (p: string) => (
                <Space size={6}>
                  <FileOutlined />
                  <Typography.Text code style={{ fontSize: 12 }}>{p}</Typography.Text>
                </Space>
              ),
            },
            { title: '大小', dataIndex: 'size', width: 90, render: (s: number) => formatBytes(s) },
            { title: '类型', dataIndex: 'kind', width: 80, render: (k: string) => <Tag>{KIND_LABEL[k] ?? k}</Tag> },
            {
              title: '操作', width: 150,
              render: (_, a) => (
                <Space size={4}>
                  <Button size="small" type="link" icon={<EyeOutlined />} disabled={a.kind === 'binary'} onClick={() => void openPreview(a)}>
                    预览
                  </Button>
                  <Button size="small" type="link" icon={<DownloadOutlined />} href={skillTestApi.artifactRawUrl(runId, a.path, true)}>
                    下载
                  </Button>
                </Space>
              ),
            },
          ]}
        />
      )}
      {selected && (
        <div className="app-surface" style={{ padding: 12 }}>
          <Typography.Text strong style={{ fontSize: 12 }}>{selected}</Typography.Text>
          <div style={{ marginTop: 8 }}>
            {previewLoading ? (
              <Spin />
            ) : preview?.kind === 'image' ? (
              <img src={preview.url} alt={selected} style={{ maxWidth: '100%', borderRadius: 8 }} />
            ) : preview?.kind === 'text' ? (
              preview.language === 'md' ? (
                <div style={{ maxHeight: '50vh', overflow: 'auto' }}>
                  <MarkdownContent content={preview.content} />
                </div>
              ) : (
                <CodeBlock code={preview.content} language={preview.language} label={selected} />
              )
            ) : preview?.kind === 'binary' ? (
              <Typography.Text type="secondary">二进制文件不支持在线预览，请下载查看。</Typography.Text>
            ) : null}
            {preview?.kind === 'text' && preview.truncated && (
              <Typography.Text type="warning" style={{ fontSize: 12 }}>内容过长已截断，下载可得全文。</Typography.Text>
            )}
          </div>
        </div>
      )}
    </Space>
  )
}