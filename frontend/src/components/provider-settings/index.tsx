import {
  Alert,
  App,
  Button,
  Col,
  Form,
  Input,
  Modal,
  Popconfirm,
  Row,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import type { FormInstance } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  ApiOutlined,
  DeleteOutlined,
  EditOutlined,
  InfoCircleOutlined,
  PlusOutlined,
  StarOutlined,
  WarningOutlined,
} from '@ant-design/icons'
import { useCallback, useEffect, useState } from 'react'
import dayjs from 'dayjs'

import { settingsApi } from '@/api/settings'
import type { ProviderListResponse, ProviderPayload, ProviderProfile } from '@/types'

const { Text, Title } = Typography

/** 编辑器表单值 — 字段与 ProviderPayload 一一对应, 空串 = 不覆盖该环境变量 */
type ProviderFormValues = ProviderPayload

const EMPTY_FORM: ProviderFormValues = {
  name: '',
  base_url: '',
  auth_token: '',
  api_key: '',
  model: '',
  opus_model: '',
  sonnet_model: '',
  haiku_model: '',
  fable_model: '',
}

const TIER_FIELDS: Array<{
  name: keyof ProviderFormValues
  label: string
  placeholder: string
}> = [
  { name: 'opus_model', label: 'Opus', placeholder: 'opus 档映射' },
  { name: 'sonnet_model', label: 'Sonnet', placeholder: 'sonnet 档映射' },
  { name: 'haiku_model', label: 'Haiku', placeholder: 'haiku 档映射' },
  { name: 'fable_model', label: 'Fable', placeholder: 'fable 档映射' },
]

function toPayload(values: ProviderFormValues): ProviderPayload {
  return {
    name: (values.name ?? '').trim(),
    base_url: (values.base_url ?? '').trim(),
    auth_token: (values.auth_token ?? '').trim(),
    api_key: (values.api_key ?? '').trim(),
    model: (values.model ?? '').trim(),
    opus_model: (values.opus_model ?? '').trim(),
    sonnet_model: (values.sonnet_model ?? '').trim(),
    haiku_model: (values.haiku_model ?? '').trim(),
    fable_model: (values.fable_model ?? '').trim(),
  }
}

function ModelSummary({ provider }: { provider: ProviderProfile }) {
  const tiers: Array<[string, string]> = [
    ['opus', provider.opus_model],
    ['sonnet', provider.sonnet_model],
    ['haiku', provider.haiku_model],
    ['fable', provider.fable_model],
  ]
  const mapped = tiers.filter(([, value]) => value)
  if (!provider.model && mapped.length === 0) {
    return <Text type="secondary">沿用 CLI 默认</Text>
  }
  return (
    <span className="provider-model-line">
      {provider.model ? (
        <Tag color="blue" bordered={false}>
          默认 · {provider.model}
        </Tag>
      ) : null}
      {mapped.length ? (
        <Tooltip
          title={
            <div className="provider-model-tip">
              {mapped.map(([tier, value]) => (
                <div key={tier}>
                  <span>{tier}</span>
                  {value}
                </div>
              ))}
            </div>
          }
        >
          <Tag bordered={false} className="provider-tier-tag">
            {mapped.length} 个档位映射
          </Tag>
        </Tooltip>
      ) : null}
    </span>
  )
}

/**
 * 系统设置 — Claude Code Provider (连接配置).
 *
 * 仿 cc-switch 的多服务商管理, 但**不写用户的 ~/.claude/settings.json**: 配置只在
 * 启动实例子进程时以 ANTHROPIC_* 环境变量注入, 因此不同实例可以同时跑在不同网关上。
 * 全局「默认」只决定之后新建实例的缺省绑定; 已有实例的绑定不受影响。
 */
export default function ProviderSettings() {
  const { message } = App.useApp()
  const [form] = Form.useForm<ProviderFormValues>()

  const [state, setState] = useState<ProviderListResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [editorOpen, setEditorOpen] = useState(false)
  const [editing, setEditing] = useState<ProviderProfile | null>(null)
  const [saving, setSaving] = useState(false)
  const [activatingId, setActivatingId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setState(await settingsApi.listProviders())
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载 Claude Code 配置失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const openCreate = () => {
    setEditing(null)
    form.resetFields()
    form.setFieldsValue(EMPTY_FORM)
    setEditorOpen(true)
  }

  const openEdit = (provider: ProviderProfile) => {
    setEditing(provider)
    form.resetFields()
    form.setFieldsValue(provider)
    setEditorOpen(true)
  }

  const handleSubmit = async (values: ProviderFormValues) => {
    setSaving(true)
    try {
      if (editing) {
        await settingsApi.updateProvider(editing.id, toPayload(values))
        message.success('配置已保存; 使用该配置的运行中实例重启后生效')
      } else {
        await settingsApi.createProvider(toPayload(values))
        message.success('配置已创建')
      }
      setEditorOpen(false)
      await load()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const handleActivate = async (provider: ProviderProfile) => {
    setActivatingId(provider.id)
    try {
      setState(await settingsApi.setActiveProvider(provider.id))
      message.success(`已将「${provider.name}」设为默认配置 (之后新建的实例缺省使用)`)
    } catch (err) {
      message.error(err instanceof Error ? err.message : '切换默认配置失败')
    } finally {
      setActivatingId(null)
    }
  }

  const handleDelete = async (provider: ProviderProfile) => {
    setDeletingId(provider.id)
    try {
      await settingsApi.deleteProvider(provider.id)
      message.success('配置已删除')
      await load()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '删除失败')
    } finally {
      setDeletingId(null)
    }
  }

  const columns: ColumnsType<ProviderProfile> = [
    {
      title: '配置',
      dataIndex: 'name',
      width: 290,
      render: (_, provider) => {
        const active = provider.id === state?.active_id
        return (
          <div className="provider-name-cell">
            <span className={`provider-mark${active ? ' is-default' : ''}`}>
              {provider.name.trim().slice(0, 1).toUpperCase() || '?'}
            </span>
            <div className="provider-identity">
              <div className="provider-name-line">
                <span className="provider-name" title={provider.name}>
                  {provider.name}
                </span>
                {active ? (
                  <Tag color="success" bordered={false}>
                    默认
                  </Tag>
                ) : null}
              </div>
              <div className="provider-url" title={provider.base_url || undefined}>
                {provider.base_url || '沿用 CLI 默认地址'}
              </div>
            </div>
          </div>
        )
      },
    },
    {
      title: '模型映射',
      key: 'models',
      width: 280,
      render: (_, provider) => <ModelSummary provider={provider} />,
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      width: 126,
      render: (value: string) =>
        value ? <Text type="secondary">{dayjs(value).format('YYYY-MM-DD HH:mm')}</Text> : '—',
    },
    {
      title: '操作',
      key: 'actions',
      width: 124,
      render: (_, provider) => {
        const active = provider.id === state?.active_id
        return (
          <Space size={2} className="provider-actions">
            <Tooltip title={active ? '当前默认配置' : '设为默认'}>
              <Button
                type="text"
                size="small"
                icon={<StarOutlined />}
                aria-label="设为默认"
                disabled={active}
                loading={activatingId === provider.id}
                onClick={() => void handleActivate(provider)}
              />
            </Tooltip>
            <Tooltip title="编辑">
              <Button
                type="text"
                size="small"
                icon={<EditOutlined />}
                aria-label="编辑"
                onClick={() => openEdit(provider)}
              />
            </Tooltip>
            <Popconfirm
              title="删除该配置?"
              description={
                <div style={{ maxWidth: 300 }}>
                  仍被实例绑定的配置无法删除 (会提示占用的实例)。删除默认配置后会自动顺延到下一项。
                </div>
              }
              okText="删除"
              okButtonProps={{ danger: true }}
              onConfirm={() => void handleDelete(provider)}
            >
              <Button
                type="text"
                size="small"
                danger
                icon={<DeleteOutlined />}
                aria-label="删除"
                title="删除"
                loading={deletingId === provider.id}
              />
            </Popconfirm>
          </Space>
        )
      },
    },
  ]

  return (
    <section className="settings-section">
      <div className="settings-section-head">
        <div>
          <Title level={4} className="settings-section-title">
            Claude Code 连接
          </Title>
          <Text type="secondary">
            管理可复用的服务商连接，实例启动时以 ANTHROPIC_* 环境变量注入
          </Text>
        </div>
        <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
          新建配置
        </Button>
      </div>

      <div className="app-callout">
        <InfoCircleOutlined className="app-callout-icon" />
        <div>
          <div className="app-callout-title">不会修改 ~/.claude/settings.json</div>
          <div className="app-callout-desc">
            「默认」决定之后新建实例的缺省绑定；已有实例保留自身绑定，可在实例详情页切换，切换会自动重启。
          </div>
        </div>
      </div>

      {error ? (
        <Alert
          type="error"
          showIcon
          title="配置加载失败"
          description={error}
          action={
            <Button size="small" onClick={() => void load()}>
              重试
            </Button>
          }
        />
      ) : (
        <Table<ProviderProfile>
          className="provider-table"
          rowKey="id"
          size="middle"
          tableLayout="fixed"
          loading={loading}
          columns={columns}
          dataSource={state?.providers ?? []}
          pagination={false}
          scroll={{ x: 820 }}
          locale={{
            emptyText: (
              <div className="provider-empty">
                <span className="provider-empty-icon">
                  <ApiOutlined />
                </span>
                <div className="provider-empty-title">还没有连接配置</div>
                <div className="provider-empty-desc">
                  新建后将成为所有新实例的默认连接；不配置则沿用后端进程环境。
                </div>
                <Button icon={<PlusOutlined />} onClick={openCreate}>
                  新建配置
                </Button>
              </div>
            ),
          }}
        />
      )}

      <ModalEditor
        open={editorOpen}
        editing={editing}
        saving={saving}
        form={form}
        onCancel={() => setEditorOpen(false)}
        onSubmit={(values) => void handleSubmit(values)}
      />
    </section>
  )
}

interface ModalEditorProps {
  open: boolean
  editing: ProviderProfile | null
  saving: boolean
  form: FormInstance<ProviderFormValues>
  onCancel: () => void
  onSubmit: (values: ProviderFormValues) => void
}

function ModalEditor({ open, editing, saving, form, onCancel, onSubmit }: ModalEditorProps) {
  return (
    <Modal
      open={open}
      title={
        <div className="app-modal-title">
          <span>{editing ? '编辑连接配置' : '新建连接配置'}</span>
          <Text type="secondary">仅注入实例子进程，不会修改 ~/.claude/settings.json</Text>
        </div>
      }
      confirmLoading={saving}
      okText={editing ? '保存修改' : '创建配置'}
      onCancel={onCancel}
      onOk={() => form.submit()}
      width={760}
    >
      <Form<ProviderFormValues>
        form={form}
        layout="vertical"
        initialValues={EMPTY_FORM}
        onFinish={onSubmit}
      >
        <div className="app-modal-section">连接信息</div>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item
              name="name"
              label="名称"
              rules={[{ required: true, whitespace: true, message: '请输入配置名称' }]}
              extra="用于在选择实例配置时识别，需唯一"
            >
              <Input placeholder="如: 公司网关 / 个人订阅" maxLength={100} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item
              name="base_url"
              label="Base URL"
              rules={[
                {
                  pattern: /^https?:\/\/.+/,
                  message: '需以 http:// 或 https:// 开头',
                },
              ]}
              extra="对应 ANTHROPIC_BASE_URL；留空不覆盖"
            >
              <Input placeholder="https://api.example.com" maxLength={500} />
            </Form.Item>
          </Col>
        </Row>

        <div className="app-modal-section">鉴权</div>
        <Row gutter={12}>
          <Col span={12}>
            <Form.Item
              name="auth_token"
              label="Auth Token"
              extra="对应 ANTHROPIC_AUTH_TOKEN；与 API Key 至少填一个"
            >
              <Input.Password placeholder="sk-..." maxLength={500} autoComplete="off" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="api_key" label="API Key" extra="对应 ANTHROPIC_API_KEY">
              <Input.Password placeholder="sk-..." maxLength={500} autoComplete="off" />
            </Form.Item>
          </Col>
        </Row>

        <div className="app-modal-section">模型映射（可选）</div>
        <Form.Item
          name="model"
          label="默认模型"
          extra="对应 ANTHROPIC_MODEL；留空沿用实例创建时所选模型"
        >
          <Input placeholder="如: dashscope/kimi-k3" maxLength={64} />
        </Form.Item>
        <div className="settings-tier-box">
          <Row gutter={12}>
            {TIER_FIELDS.map((tier) => (
              <Col span={6} key={tier.name}>
                <Form.Item name={tier.name} label={tier.label}>
                  <Input placeholder={tier.placeholder} maxLength={64} />
                </Form.Item>
              </Col>
            ))}
          </Row>
        </div>

        <div className="app-modal-note">
          <WarningOutlined />
          <span>
            令牌会明文保存在后端{' '}
            <Text code style={{ fontSize: 12 }}>
              config/providers.json
            </Text>
            ，请只在受信任的本机环境使用。
          </span>
        </div>
      </Form>
    </Modal>
  )
}
