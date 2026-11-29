import { App, Button, Input, Modal, Space, Table, Tag, Typography } from 'antd'
import {
  DeleteOutlined, EditOutlined, FileAddOutlined, FolderOpenOutlined, UploadOutlined,
} from '@ant-design/icons'
import { useEffect, useRef, useState, type ChangeEvent } from 'react'

import { skillIterationApi } from '@/api/skillIterations'
import type { SkillFilePayload } from '@/types'
import { readUploadedFile } from '@/utils/file'

interface Props {
  files: SkillFilePayload[]
  onChange: (files: SkillFilePayload[]) => void
}

interface EditState {
  path: string
  content: string
  encoding: string
  isNew: boolean
}

function stripRoot(rel: string): string {
  const parts = rel.replace(/\\/g, '/').split('/')
  return parts.length > 1 ? parts.slice(1).join('/') : parts[0]
}

/** 技能包文件编辑器: 管理 SKILL.md + scripts/reference 文件集 (zip/文件夹/单文件上传 + 增删改). */
export default function SkillFilesEditor({ files, onChange }: Props) {
  const { message, modal } = App.useApp()
  const zipRef = useRef<HTMLInputElement>(null)
  const folderRef = useRef<HTMLInputElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const [edit, setEdit] = useState<EditState | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    folderRef.current?.setAttribute('webkitdirectory', '')
    folderRef.current?.setAttribute('directory', '')
  }, [])

  const upsert = (list: SkillFilePayload[]) => {
    const map = new Map(files.map((f) => [f.path, f]))
    for (const f of list) map.set(f.path, f)
    onChange([...map.values()])
  }

  const handleZip = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    setBusy(true)
    try {
      const res = await skillIterationApi.extractZip(file)
      const list: SkillFilePayload[] = [
        { path: 'SKILL.md', content: res.skill_text, encoding: 'text' },
        ...res.files.map((f) => ({ path: f.path, content: f.content, encoding: f.encoding as 'text' | 'base64' })),
      ]
      onChange(list)
      message.success(`已解压 ${list.length} 个文件`)
    } catch (err) {
      message.error(err instanceof Error ? err.message : 'zip 解析失败')
    } finally {
      setBusy(false)
    }
  }

  const readFiles = async (fileList: FileList, strip: boolean) => {
    const out: SkillFilePayload[] = []
    for (const file of Array.from(fileList)) {
      const rel = strip ? stripRoot((file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name) : file.name
      if (!rel || rel.split('/').includes('..')) continue
      const { content, encoding } = await readUploadedFile(file)
      out.push({ path: rel, content, encoding })
    }
    return out
  }

  const handleFolder = async (e: ChangeEvent<HTMLInputElement>) => {
    const list = e.target.files
    e.target.value = ''
    if (!list?.length) return
    setBusy(true)
    try {
      const parsed = await readFiles(list, true)
      onChange(parsed)
      message.success(`已导入文件夹 ${parsed.length} 个文件`)
    } catch {
      message.error('文件夹读取失败')
    } finally {
      setBusy(false)
    }
  }

  const handleFiles = async (e: ChangeEvent<HTMLInputElement>) => {
    const list = e.target.files
    e.target.value = ''
    if (!list?.length) return
    setBusy(true)
    try {
      const parsed = await readFiles(list, false)
      upsert(parsed)
      message.success(`已添加 ${parsed.length} 个文件`)
    } catch {
      message.error('文件读取失败')
    } finally {
      setBusy(false)
    }
  }

  const removeFile = (path: string) => {
    modal.confirm({
      title: `移除文件「${path}」？`,
      okText: '移除', okButtonProps: { danger: true }, cancelText: '取消',
      onOk: () => onChange(files.filter((f) => f.path !== path)),
    })
  }

  const saveEdit = () => {
    if (!edit) return
    const path = edit.path.trim()
    if (!path || path.startsWith('/') || path.split('/').includes('..')) {
      message.error('非法文件路径')
      return
    }
    upsert([{ path, content: edit.content, encoding: edit.encoding as 'text' | 'base64' }])
    setEdit(null)
  }

  return (
    <Space direction="vertical" style={{ width: '100%' }} size={8}>
      <Space wrap>
        <Button size="small" icon={<UploadOutlined />} loading={busy} onClick={() => zipRef.current?.click()}>上传 zip</Button>
        <Button size="small" icon={<FolderOpenOutlined />} loading={busy} onClick={() => folderRef.current?.click()}>上传文件夹</Button>
        <Button size="small" icon={<UploadOutlined />} loading={busy} onClick={() => fileRef.current?.click()}>上传文件</Button>
        <Button size="small" icon={<FileAddOutlined />} onClick={() => setEdit({ path: '', content: '', encoding: 'text', isNew: true })}>新建文件</Button>
      </Space>
      <Table<SkillFilePayload>
        rowKey="path"
        size="small"
        dataSource={files}
        pagination={false}
        locale={{ emptyText: '暂无文件，请上传 zip / 文件夹 / 单个 SKILL.md' }}
        columns={[
          {
            title: '路径', dataIndex: 'path',
            render: (p: string) => <Typography.Text code style={{ fontSize: 12 }}>{p}</Typography.Text>,
          },
          {
            title: '大小', width: 90,
            render: (_, f) => `${new Blob([f.content]).size} B`,
          },
          {
            title: '编码', dataIndex: 'encoding', width: 80,
            render: (e: string) => <Tag>{e === 'base64' ? '二进制' : '文本'}</Tag>,
          },
          {
            title: '操作', width: 120,
            render: (_, f) => (
              <Space size={4}>
                <Button size="small" type="link" icon={<EditOutlined />} disabled={f.encoding === 'base64'}
                  onClick={() => setEdit({ path: f.path, content: f.content, encoding: f.encoding ?? 'text', isNew: false })}>编辑</Button>
                <Button size="small" type="link" danger icon={<DeleteOutlined />} onClick={() => removeFile(f.path)} />
              </Space>
            ),
          },
        ]}
      />
      <input ref={zipRef} type="file" accept=".zip,application/zip" style={{ display: 'none' }} onChange={handleZip} />
      <input ref={folderRef} type="file" multiple style={{ display: 'none' }} onChange={handleFolder} />
      <input ref={fileRef} type="file" multiple style={{ display: 'none' }} onChange={handleFiles} />

      <Modal
        title={edit?.isNew ? '新建文件' : `编辑 ${edit?.path}`}
        open={Boolean(edit)}
        onCancel={() => setEdit(null)}
        onOk={saveEdit}
        width={680}
        okText="保存"
        cancelText="取消"
      >
        <Space direction="vertical" style={{ width: '100%' }} size={8}>
          <Input
            placeholder="相对路径，如 scripts/extract.py"
            value={edit?.path}
            disabled={!edit?.isNew}
            onChange={(e) => setEdit((s) => (s ? { ...s, path: e.target.value } : s))}
          />
          <Input.TextArea
            rows={12}
            value={edit?.content}
            onChange={(e) => setEdit((s) => (s ? { ...s, content: e.target.value } : s))}
            style={{ fontFamily: 'monospace', fontSize: 12 }}
          />
        </Space>
      </Modal>
    </Space>
  )
}