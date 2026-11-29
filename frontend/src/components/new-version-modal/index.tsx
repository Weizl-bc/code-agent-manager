import { App, Button, Input, Modal, Space, Typography } from 'antd'
import { useEffect, useState } from 'react'

import { skillIterationApi } from '@/api/skillIterations'
import SkillFilesEditor from '@/components/skill-files-editor'
import type { SkillFilePayload, SkillIteration } from '@/types'

interface Props {
  open: boolean
  iteration: SkillIteration | null
  latestText: string
  onClose: () => void
  onCreated: () => void
}

/** 新建版本: 预填上一版 SKILL.md 与脚本文件, 可在此基础上增删 py/reference 文件. */
export default function NewVersionModal({ open, iteration, latestText, onClose, onCreated }: Props) {
  const { message } = App.useApp()
  const [files, setFiles] = useState<SkillFilePayload[]>([])
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!open || !iteration) return
    setNote('')
    let cancelled = false
    ;(async () => {
      try {
        const vs = await skillIterationApi.listVersions(iteration.id)
        const latest = vs.items[vs.items.length - 1]
        const fs = latest ? await skillIterationApi.listVersionFiles(iteration.id, latest.id) : { items: [] }
        if (cancelled) return
        setFiles([
          { path: 'SKILL.md', content: latest?.skill_text ?? latestText, encoding: 'text' },
          ...fs.items.map((f) => ({ path: f.path, content: f.content, encoding: f.encoding as 'text' | 'base64' })),
        ])
      } catch {
        if (!cancelled) setFiles([{ path: 'SKILL.md', content: latestText, encoding: 'text' }])
      }
    })()
    return () => { cancelled = true }
    // 仅在弹窗打开(或切换迭代)时初始化一次; 依赖稳定的 id 而非 iteration 对象,
    // 否则详情页每 4s 轮询产生新对象会重跑此 effect, 把用户上传的 zip 文件覆盖掉。
  }, [open, iteration?.id])

  const submit = async () => {
    if (!iteration) return
    const md = files.find((f) => f.path === 'SKILL.md')
    if (!md?.content?.trim()) {
      message.error('技能包须包含 SKILL.md')
      return
    }
    setBusy(true)
    try {
      const rest = files.filter((f) => f.path !== 'SKILL.md')
      const v = await skillIterationApi.addVersion(iteration.id, {
        skill_text: md.content,
        change_note: note,
        files: rest,
      })
      message.success(
        v.name_normalized
          ? `已创建版本 v${v.version}；SKILL.md 的 name 已统一为 ${iteration.slug}`
          : `已创建版本 v${v.version}`,
      )
      onCreated()
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '创建版本失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={`新建版本 — ${iteration?.name ?? ''}`}
      open={open}
      onCancel={onClose}
      width={820}
      destroyOnHidden
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" loading={busy} onClick={() => void submit()}>
            创建版本
          </Button>
        </Space>
      }
    >
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        已预填上一版 SKILL.md 与脚本文件，可在此基础上增加/修改 py 等文件。frontmatter 的 name 会自动统一为迭代 slug（当前：{iteration?.slug}）。
      </Typography.Paragraph>
      <Space direction="vertical" style={{ width: '100%' }} size={12}>
        <SkillFilesEditor files={files} onChange={setFiles} />
        <Input
          placeholder="变更说明（例如：新增 extract.py 提取脚本）"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={2000}
        />
      </Space>
    </Modal>
  )
}