import { Button, Empty, Modal, Space, Tree, Typography } from 'antd'
import {
  DownloadOutlined, FileOutlined, FolderOutlined,
  FullscreenExitOutlined, FullscreenOutlined,
} from '@ant-design/icons'
import { useEffect, useMemo, useState } from 'react'

import { skillIterationApi } from '@/api/skillIterations'
import CodeBlock from '@/components/code-block'
import MarkdownContent from '@/components/markdown-content'
import type { SkillVersion, SkillVersionFile } from '@/types'
import { downloadSkillFile } from '@/utils/download'

interface Props {
  iterationId: string
  version: SkillVersion | null
  open: boolean
  onClose: () => void
}

interface FileEntry {
  path: string
  content: string
  encoding: string
}

const IMAGE_EXT: Record<string, string> = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif',
  svg: 'image/svg+xml', webp: 'image/webp', bmp: 'image/bmp', ico: 'image/x-icon',
}

function skillBody(text: string): string {
  return text.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, '')
}

interface TreeNode {
  title: string
  key: string
  isFile: boolean
  children: Record<string, TreeNode>
}

function buildTree(paths: string[]) {
  const root: Record<string, TreeNode> = {}
  for (const p of paths) {
    const parts = p.split('/')
    let level = root
    parts.forEach((part, i) => {
      const isFile = i === parts.length - 1
      const key = parts.slice(0, i + 1).join('/')
      if (!level[part]) level[part] = { title: part, key, isFile, children: {} }
      level = level[part].children
    })
  }
  const conv = (obj: Record<string, TreeNode>): any[] =>
    Object.values(obj)
      .sort((a, b) => (a.isFile === b.isFile ? a.title.localeCompare(b.title) : a.isFile ? 1 : -1))
      .map((n) => ({
        title: n.title,
        key: n.key,
        selectable: n.isFile,
        isLeaf: n.isFile,
        icon: n.isFile ? <FileOutlined /> : <FolderOutlined />,
        children: n.isFile ? undefined : conv(n.children),
      }))
  return conv(root)
}

function FileContent({ file }: { file: FileEntry }) {
  const ext = file.path.split('.').pop()?.toLowerCase() ?? ''
  if (file.encoding === 'base64') {
    const mime = IMAGE_EXT[ext]
    if (mime) {
      return <img src={`data:${mime};base64,${file.content}`} alt={file.path} style={{ maxWidth: '100%', borderRadius: 8 }} />
    }
    return <Empty description="二进制文件，不支持在线预览，请下载查看" />
  }
  if (ext === 'md') {
    return <MarkdownContent content={file.path === 'SKILL.md' ? skillBody(file.content) : file.content} />
  }
  return <CodeBlock code={file.content} language={ext || 'text'} label={file.path} />
}

/** 技能包预览: 左侧文件树 + 右侧文件内容 (点击切换), 支持单文件下载与全屏. */
export default function VersionPreview({ iterationId, version, open, onClose }: Props) {
  const [files, setFiles] = useState<SkillVersionFile[]>([])
  const [selected, setSelected] = useState('SKILL.md')
  const [fullscreen, setFullscreen] = useState(false)

  useEffect(() => {
    if (!open || !version) {
      setFiles([])
      return
    }
    setSelected('SKILL.md')
    let cancelled = false
    skillIterationApi
      .listVersionFiles(iterationId, version.id)
      .then((r) => { if (!cancelled) setFiles(r.items) })
      .catch(() => { if (!cancelled) setFiles([]) })
    return () => { cancelled = true }
  }, [open, version?.id, iterationId])

  const allFiles: FileEntry[] = useMemo(() => {
    const md: FileEntry = { path: 'SKILL.md', content: version?.skill_text ?? '', encoding: 'text' }
    return [md, ...files.filter((f) => f.path !== 'SKILL.md')]
  }, [version, files])

  const treeData = useMemo(() => buildTree(allFiles.map((f) => f.path)), [allFiles])
  const dirKeys = useMemo(() => {
    const set = new Set<string>()
    for (const f of allFiles) {
      const parts = f.path.split('/')
      for (let i = 1; i < parts.length; i++) set.add(parts.slice(0, i).join('/'))
    }
    return [...set]
  }, [allFiles])
  const current = allFiles.find((f) => f.path === selected) ?? allFiles[0]

  const downloadPackage = () => {
    if (!version) return
    const a = document.createElement('a')
    a.href = skillIterationApi.versionPackageZipUrl(iterationId, version.id)
    a.download = `${version.skill_slug || 'skill'}-v${version.version}.zip`
    document.body.appendChild(a)
    a.click()
    a.remove()
  }

  return (
    <Modal
      title={`技能包预览 — v${version?.version ?? ''}`}
      open={open}
      onCancel={onClose}
      footer={null}
      width={fullscreen ? '100vw' : 1000}
      style={fullscreen ? { top: 0, margin: 0, maxWidth: '100vw' } : undefined}
      styles={
        fullscreen
          ? {
              container: { height: '100vh', borderRadius: 0, padding: 0 },
              header: { padding: '12px 24px', margin: 0 },
              body: { height: 'calc(100vh - 56px)', overflow: 'hidden', padding: 0 },
            }
          : { body: { padding: '12px 16px' } }
      }
    >
      <div style={{ display: 'flex', gap: 12, height: fullscreen ? '100%' : '64vh' }}>
        <div style={{ width: 240, minWidth: 240, overflow: 'auto', borderRight: '1px solid var(--t-border)', paddingRight: 8 }}>
          <Space direction="vertical" style={{ width: '100%', marginBottom: 8 }} size={6}>
            <Button size="small" block icon={<DownloadOutlined />} onClick={downloadPackage}>
              下载整包
            </Button>
            <Button
              size="small"
              block
              icon={fullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
              onClick={() => setFullscreen((v) => !v)}
            >
              {fullscreen ? '退出全屏' : '全屏'}
            </Button>
          </Space>
          <Tree
            showIcon
            blockNode
            treeData={treeData}
            expandedKeys={dirKeys}
            selectedKeys={[current?.path ?? 'SKILL.md']}
            onSelect={(keys) => {
              const k = keys[0]
              if (typeof k === 'string' && allFiles.some((f) => f.path === k)) setSelected(k)
            }}
          />
        </div>
        <div style={{ flex: 1, minWidth: 0, overflow: 'auto' }}>
          {current ? (
            <>
              <Space style={{ width: '100%', justifyContent: 'space-between', marginBottom: 8 }}>
                <Typography.Text code style={{ fontSize: 12 }}>{current.path}</Typography.Text>
                <Button
                  size="small"
                  icon={<DownloadOutlined />}
                  onClick={() => downloadSkillFile(current.path.split('/').pop() || current.path, current.content, current.encoding)}
                >
                  下载
                </Button>
              </Space>
              <FileContent file={current} />
            </>
          ) : (
            <Empty description="暂无文件" />
          )}
        </div>
      </div>
    </Modal>
  )
}