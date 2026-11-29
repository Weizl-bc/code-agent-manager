import {
  Alert,
  App,
  Button,
  Form,
  Input,
  Modal,
  Popconfirm,
  Radio,
  Spin,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import {
  DeleteOutlined,
  EditOutlined,
  InfoCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  ToolOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useEffect, useState } from 'react'
import dayjs from 'dayjs'

import PageHeader from '@/components/page-header'
import { settingsApi } from '@/api/settings'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import type { CreateSkillPayload, SkillKind, SkillSummary } from '@/types'

const { Text } = Typography

/**
 * 技能库卡片 (技能库页).
 *
 * 库里是托管式 skill / command 的唯一真源: 建好之后在实例上"挂载"才生效 ——
 * 所以这里只管内容 (新建/编辑/删除), 挂哪些由实例详情页决定。
 * 删除被占用的 slug 后端会 409 并带上实例名, 这里原样透出。
 */
export default function SkillLibraryCard() {
  const { message } = App.useApp()
  const { items, loading, error, reload } = useSkillLibrary()
  const [modalOpen, setModalOpen] = useState(false)
  const [editTarget, setEditTarget] = useState<SkillSummary | null>(null)
  const [deleting, setDeleting] = useState<string | null>(null)

  const openCreate = () => {
    setEditTarget(null)
    setModalOpen(true)
  }

  const openEdit = (record: SkillSummary) => {
    setEditTarget(record)
    setModalOpen(true)
  }

  const handleDelete = async (slug: string) => {
    setDeleting(slug)
    try {
      await settingsApi.deleteSkill(slug)
      message.success(`技能 ${slug} 已删除`)
      void reload()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '删除失败')
    } finally {
      setDeleting(null)
    }
  }

  const columns: ColumnsType<SkillSummary> = [
    {
      title: '标识',
      dataIndex: 'slug',
      width: 232,
      render: (slug: string, record) => (
        <div className="skill-identity">
          <span className={`skill-mark${record.kind === 'command' ? ' is-command' : ''}`}>
            {record.kind === 'command' ? 'CMD' : 'SKL'}
          </span>
          <span className="skill-identity-text">
            <span className="skill-slug">{slug}</span>
            <span className="skill-token">/cam-managed:{slug}</span>
          </span>
        </div>
      ),
    },
    {
      title: '类型',
      dataIndex: 'kind',
      width: 92,
      filters: [
        { text: 'skill', value: 'skill' },
        { text: 'command', value: 'command' },
      ],
      onFilter: (value, record) => record.kind === value,
      render: (kind: string) => (
        <Tag bordered={false} color={kind === 'command' ? 'geekblue' : 'green'}>
          {kind}
        </Tag>
      ),
    },
    { title: '描述', dataIndex: 'description', ellipsis: true },
    {
      title: '更新于',
      dataIndex: 'updated_at',
      width: 148,
      sorter: (a, b) => a.updated_at.localeCompare(b.updated_at),
      render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm'),
    },
    {
      title: '操作',
      key: 'action',
      width: 100,
      render: (_value, record) => (
        <div className="skill-actions">
          <Tooltip title="编辑">
            <Button
              size="small"
              type="text"
              aria-label="编辑技能"
              icon={<EditOutlined />}
              onClick={() => openEdit(record)}
            />
          </Tooltip>
          <Popconfirm
            title={`删除技能 ${record.slug}?`}
            description="删除不可恢复。仍被实例挂载时会拒绝删除 (提示是哪些实例), 请先解除挂载。"
            okText="删除"
            okButtonProps={{ danger: true }}
            onConfirm={() => handleDelete(record.slug)}
          >
            <Tooltip title="删除">
              <Button
                size="small"
                type="text"
                danger
                aria-label="删除技能"
                icon={<DeleteOutlined />}
                loading={deleting === record.slug}
              />
            </Tooltip>
          </Popconfirm>
        </div>
      ),
    },
  ]

  return (
    <div className="app-page skills-page">
      <PageHeader
        icon={<ToolOutlined />}
        tone="violet"
        title="技能库"
        crumb="~/skills $ registry --managed"
        description="托管可复用的 skill 与 command，作为实例技能的唯一真源"
        extra={
          <>
            <Tooltip title="刷新列表">
              <Button icon={<ReloadOutlined />} onClick={() => void reload()} loading={loading} />
            </Tooltip>
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
              新建技能
            </Button>
          </>
        }
      />

      <div className="app-surface skills-surface">
        <div className="skills-surface-head">
          <div>
            <div className="skills-surface-title">
              技能清单
              <Tag bordered={false} className="settings-count-tag">
                {items.length} 个
              </Tag>
            </div>
            <div className="skills-surface-desc">
              在「实例详情 → 管理技能挂载」中挂载后，实例内即可调用
            </div>
          </div>
        </div>

        {error ? (
          <div className="skills-body">
            <Alert
              type="error"
              showIcon
              title="技能库加载失败"
              description={error}
              action={
                <Button size="small" onClick={() => void reload()}>
                  重试
                </Button>
              }
            />
          </div>
        ) : (
          <>
            <div className="skills-callout-wrap">
              <div className="app-callout">
                <InfoCircleOutlined className="app-callout-icon" />
                <div>
                  <div className="app-callout-title">挂载后才会进入实例上下文</div>
                  <div className="app-callout-desc">
                    技能内容在实例启动时读取一次，调用令牌为{' '}
                    <Text code className="detail-code">
                      /cam-managed:&lt;标识&gt;
                    </Text>
                    。修改内容或挂载关系后，需要重启实例才会读取新版本。
                  </div>
                </div>
              </div>
            </div>
            <div className="skills-table-wrap">
              <Table<SkillSummary>
                className="skills-table"
                rowKey="slug"
                tableLayout="fixed"
                scroll={{ x: 820 }}
                loading={loading}
                columns={columns}
                dataSource={items}
                pagination={false}
                locale={{
                  emptyText: (
                    <div className="provider-empty">
                      <span className="provider-empty-icon">
                        <ToolOutlined />
                      </span>
                      <div className="provider-empty-title">技能库还是空的</div>
                      <div className="provider-empty-desc">
                        新建一个 skill 或 command 后，就可以在实例详情里挂载并在对话中调用。
                      </div>
                      <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
                        新建技能
                      </Button>
                    </div>
                  ),
                }}
              />
            </div>
          </>
        )}
      </div>

      <SkillModal
        open={modalOpen}
        target={editTarget}
        onClose={() => setModalOpen(false)}
        onSaved={() => void reload()}
      />
    </div>
  )
}

// ---------------------------------------------------------------- 新建/编辑弹窗

interface SkillModalProps {
  open: boolean
  /** null = 新建; 有值 = 编辑该 slug (正文按需拉详情回填) */
  target: SkillSummary | null
  onClose: () => void
  onSaved: () => void
}

interface SkillFormValues {
  slug: string
  description: string
  kind: SkillKind
  body: string
}

/** 与后端 SkillLibrary 的 _SLUG_RE / _RESERVED_SLUGS 对齐, 让用户在提交前就看到问题 */
const SLUG_RE = /^[a-z][a-z0-9-]{0,63}$/
const RESERVED_SLUGS = new Set([
  'con',
  'prn',
  'aux',
  'nul',
  ...Array.from({ length: 9 }, (_, i) => `com${i + 1}`),
  ...Array.from({ length: 9 }, (_, i) => `lpt${i + 1}`),
])

const KIND_OPTIONS: { value: SkillKind; label: string; hint: string }[] = [
  {
    value: 'skill',
    label: 'skill',
    hint: '落 skills/ — 以模型自主挑选为主',
  },
  {
    value: 'command',
    label: 'command',
    hint: '落 commands/ — 以斜杠显式触发为主',
  },
]

/**
 * skill 新建/编辑弹窗.
 *
 * 新建: slug 是目录名与调用令牌 (`/cam-managed:<slug>`) 的一部分, 建后不可改 ——
 * 编辑态直接把该字段锁死 (后端也会拒绝带 slug 的更新)。
 */
function SkillModal({ open, target, onClose, onSaved }: SkillModalProps) {
  const { message } = App.useApp()
  const [form] = Form.useForm<SkillFormValues>()
  const [submitting, setSubmitting] = useState(false)
  const [loadingDetail, setLoadingDetail] = useState(false)

  const isEdit = Boolean(target)

  useEffect(() => {
    if (!open) return
    form.resetFields()
    if (!target) {
      form.setFieldsValue({ kind: 'skill' })
      return
    }
    // 列表项不含正文, 正文要额外拉一次详情
    let cancelled = false
    setLoadingDetail(true)
    settingsApi
      .getSkill(target.slug)
      .then((detail) => {
        if (cancelled) return
        form.setFieldsValue({
          slug: detail.slug,
          description: detail.description,
          kind: detail.kind,
          body: detail.body,
        })
      })
      .catch((err: unknown) => {
        if (cancelled) return
        message.error(err instanceof Error ? err.message : '加载技能详情失败')
        onClose()
      })
      .finally(() => {
        if (!cancelled) setLoadingDetail(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, target, form, message, onClose])

  const handleOk = async () => {
    let values: SkillFormValues
    try {
      values = await form.validateFields()
    } catch {
      return // 校验失败, antd 已展示错误
    }
    setSubmitting(true)
    try {
      if (target) {
        // 不支持改名: 只提交可改字段 (带 slug 会被后端 422)
        await settingsApi.updateSkill(target.slug, {
          description: values.description,
          kind: values.kind,
          body: values.body,
        })
        message.success(`技能 ${target.slug} 已更新`)
      } else {
        const payload: CreateSkillPayload = {
          slug: values.slug,
          description: values.description,
          kind: values.kind,
          body: values.body,
        }
        await settingsApi.createSkill(payload)
        message.success(`技能 ${values.slug} 已创建`)
      }
      onSaved()
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '保存失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title={
        <div className="app-modal-title">
          <span>{isEdit ? `编辑技能 — ${target?.slug}` : '新建技能'}</span>
          <Text type="secondary">
            {isEdit
              ? '标识不可修改；保存后需重启已挂载的实例才会读取新内容'
              : '创建一个可挂载到实例的 skill 或 command'}
          </Text>
        </div>
      }
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      confirmLoading={submitting}
      okButtonProps={{ disabled: loadingDetail }}
      okText={isEdit ? '保存' : '创建'}
      width={760}
      destroyOnHidden
    >
      <Spin spinning={loadingDetail}>
        <Form form={form} layout="vertical" className="app-modal-form">
          <div className="app-modal-section">基本信息</div>
          <Form.Item
            name="slug"
            label="标识 (slug)"
            rules={[
              { required: true, message: '请输入标识' },
              {
                validator: (_rule, value: string) => {
                  const v = (value ?? '').trim()
                  if (!v) return Promise.resolve()
                  if (!SLUG_RE.test(v)) {
                    return Promise.reject(
                      new Error('只允许小写字母、数字与连字符, 且以字母开头 (最长 64 位)'),
                    )
                  }
                  if (RESERVED_SLUGS.has(v)) {
                    return Promise.reject(new Error('该名称是 Windows 保留设备名, 请换一个'))
                  }
                  return Promise.resolve()
                },
              },
            ]}
            extra={
              isEdit
                ? '标识即目录名与调用令牌, 建后不可改'
                : '实例内以 /cam-managed:<slug> 调用; 建后不可改'
            }
          >
            <Input placeholder="如: code-review" disabled={isEdit} maxLength={64} />
          </Form.Item>

          <Form.Item
            name="kind"
            label="类型"
            rules={[{ required: true, message: '请选择类型' }]}
          >
            <Radio.Group>
              {KIND_OPTIONS.map((o) => (
                <Radio.Button key={o.value} value={o.value}>
                  {o.label}
                </Radio.Button>
              ))}
            </Radio.Group>
          </Form.Item>
          <Form.Item shouldUpdate noStyle>
            {() => {
              const kind = form.getFieldValue('kind') as SkillKind | undefined
              const hint = KIND_OPTIONS.find((o) => o.value === kind)?.hint
              return hint ? <div className="app-form-hint">{hint}</div> : null
            }}
          </Form.Item>

          <Form.Item
            name="description"
            label="描述"
            rules={[{ required: true, message: '请输入一句话描述' }]}
            extra="单行, 展示在库里 (CLI 的 skill 描述建议保持简短)"
          >
            <Input placeholder="如: 按项目规范做代码评审" maxLength={1024} />
          </Form.Item>

          <div className="app-modal-section">指令正文</div>
          <Form.Item
            name="body"
            label="正文"
            rules={[{ required: true, message: '请输入正文' }]}
            extra="写入 SKILL.md 的正文 (frontmatter 由后端生成); 调用时整段注入上下文"
          >
            <Input.TextArea
              className="app-code-input"
              autoSize={{ minRows: 10, maxRows: 24 }}
              maxLength={100_000}
              placeholder={'## 何时使用\n当用户要求代码评审时…\n\n## 步骤\n1. …'}
            />
          </Form.Item>
        </Form>
      </Spin>
    </Modal>
  )
}