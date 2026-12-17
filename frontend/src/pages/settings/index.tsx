import {
  Alert,
  App,
  Button,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Select,
  Spin,
  Switch,
  Table,
  Tag,
  Typography,
} from 'antd'
import type { TableProps } from 'antd'
import {
  ApiOutlined,
  BellOutlined,
  BgColorsOutlined,
  BulbOutlined,
  InfoCircleOutlined,
  ReloadOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SaveOutlined,
  SendOutlined,
  SettingOutlined,
} from '@ant-design/icons'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import dayjs from 'dayjs'

import { settingsApi } from '@/api/settings'
import { useModelSettings } from '@/hooks/useModelSettings'
import { useUiPrefs } from '@/store/uiPrefs'
import type { ModelPrice } from '@/types'
import PageHeader from '@/components/page-header'
import ProviderSettings from '@/components/provider-settings'

const { Text, Title } = Typography
const { TextArea } = Input

/** 价格表行: 每行对应可用清单中的一个模型标识 */
type PriceRow = { model: string }

/** 可用模型清单的可编辑文本方案, 便于整批粘贴/修改; 保存时按行拆分去重去空 */
interface FormValues {
  /** 每行一个模型标识 */
  available_models_text: string
  default_model?: string
}

type SectionKey = 'models' | 'providers' | 'notify' | 'appearance'

const SECTIONS: Array<{
  key: SectionKey
  title: string
  description: string
  icon: ReactNode
}> = [
  {
    key: 'models',
    title: '模型配置',
    description: '可用清单与默认模型',
    icon: <RobotOutlined />,
  },
  {
    key: 'providers',
    title: 'Claude Code 配置',
    description: '网关、令牌与模型映射',
    icon: <ApiOutlined />,
  },
  {
    key: 'notify',
    title: '钉钉通知',
    description: '批次完成 / 失败提醒',
    icon: <BellOutlined />,
  },
  {
    key: 'appearance',
    title: '外观设置',
    description: '深浅主题 / 命令模式',
    icon: <BgColorsOutlined />,
  },
]

function normalizeModels(text: string): string[] {
  const list: string[] = []
  const seen = new Set<string>()
  for (const line of text.split(/\r?\n/)) {
    const item = line.trim()
    if (item && !seen.has(item)) {
      seen.add(item)
      list.push(item)
    }
  }
  return list
}

export default function Settings() {
  const [section, setSection] = useState<SectionKey>('models')

  return (
    <div className="app-page settings-page">
      <PageHeader
        icon={<SettingOutlined />}
        title="系统设置"
        crumb="~/settings $ config --edit"
        description="管理本机模型清单与 Claude Code 连接，保存后对新启动的实例生效"
        extra={
          <span className="app-pill">
            <SafetyCertificateOutlined />
            仅保存在本机
          </span>
        }
      />

      <div className="settings-shell">
        <nav className="settings-nav" aria-label="设置分区">
          <div className="settings-nav-label">配置分区</div>
          {SECTIONS.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`settings-nav-item${section === item.key ? ' is-active' : ''}`}
              onClick={() => setSection(item.key)}
            >
              <span className="settings-nav-icon">{item.icon}</span>
              <span className="settings-nav-text">
                <span className="settings-nav-title">{item.title}</span>
                <span className="settings-nav-desc">{item.description}</span>
              </span>
            </button>
          ))}
          <div className="settings-nav-note">
            <InfoCircleOutlined />
            <span>配置写入后端 config/ 目录；Claude Code 连接仅以环境变量注入实例子进程。</span>
          </div>
        </nav>

        <main className="settings-panel" key={section}>
          {section === 'models' ? (
            <ModelSettings />
          ) : section === 'providers' ? (
            <ProviderSettings />
          ) : section === 'notify' ? (
            <NotifySettingsPanel />
          ) : (
            <AppearanceSettings />
          )}
        </main>
      </div>
    </div>
  )
}

function ModelSettings() {
  const { settings, loading, saving, error, load, save } = useModelSettings()
  const [form] = Form.useForm<FormValues>()
  const { message } = App.useApp()

  /** 按模型标识维护的价格草稿 (元/百万 Token); 随可用清单实时展示, 保存时提交 */
  const [pricing, setPricing] = useState<Record<string, ModelPrice>>({})

  /** 实时跟踪文本域, 驱动默认模型下拉的可用选项 */
  const modelsText = Form.useWatch('available_models_text', form) ?? ''
  const available_models = normalizeModels(modelsText)

  // 可用清单编辑后, 若默认模型已被移除则清空默认值
  useEffect(() => {
    const currentDefault = form.getFieldValue('default_model')
    if (currentDefault && !available_models.includes(currentDefault)) {
      form.setFieldValue('default_model', undefined)
    }
  }, [available_models, form])

  // 挂载拉取已由 useModelSettings 内部完成; 表单回填见下方 [settings] 效应。

  // 服务端数据变更后回填表单与价格草稿
  useEffect(() => {
    if (settings) {
      form.setFieldsValue({
        available_models_text: settings.available_models.join('\n'),
        default_model: settings.default_model,
      })
      setPricing(settings.model_pricing ?? {})
    }
  }, [settings, form])

  /** 更新单个模型的一个价格字段 (null 表示清空/未知) */
  const setPrice = (model: string, field: 'input' | 'output', value: number | null) => {
    setPricing((prev) => ({ ...prev, [model]: { ...prev[model], [field]: value } }))
  }

  const handleSave = () => {
    form
      .validateFields()
      .then(async (values) => {
        const available_models = normalizeModels(values.available_models_text)
        if (available_models.length === 0) {
          message.warning('至少保留一个可用模型')
          return
        }
        // 仅提交清单内、且至少填了一项价格的模型; 空字段丢弃 (后端视为未知)
        const model_pricing: Record<string, ModelPrice> = {}
        for (const m of available_models) {
          const p = pricing[m]
          if (!p) continue
          const entry: ModelPrice = {}
          if (p.input != null) entry.input = p.input
          if (p.output != null) entry.output = p.output
          if (entry.input != null || entry.output != null) model_pricing[m] = entry
        }
        try {
          await save({
            available_models,
            default_model: values.default_model ?? '',
            model_pricing,
          })
          message.success(`模型配置已保存 (共 ${available_models.length} 个可用模型)`)
        } catch (err) {
          message.error(err instanceof Error ? err.message : '保存模型配置失败')
        }
      })
      .catch(() => {
        /* 校验失败由表单展示错误提示, 无需额外处理 */
      })
  }

  const priceColumns: TableProps<PriceRow>['columns'] = [
    {
      title: '模型',
      dataIndex: 'model',
      render: (m: string) => <span className="settings-pricing-model">{m}</span>,
    },
    {
      title: '输入 (¥)',
      width: 148,
      render: (_, row) => (
        <InputNumber
          className="settings-pricing-input"
          min={0}
          step={0.1}
          placeholder="—"
          value={pricing[row.model]?.input ?? null}
          onChange={(v) => setPrice(row.model, 'input', v)}
        />
      ),
    },
    {
      title: '输出 (¥)',
      width: 148,
      render: (_, row) => (
        <InputNumber
          className="settings-pricing-input"
          min={0}
          step={0.1}
          placeholder="—"
          value={pricing[row.model]?.output ?? null}
          onChange={(v) => setPrice(row.model, 'output', v)}
        />
      ),
    },
  ]

  return (
    <section className="settings-section">
      <div className="settings-section-head">
        <div>
          <Title level={4} className="settings-section-title">
            模型清单
          </Title>
          <Text type="secondary">维护创建实例时可选的模型，以及没有单独选择时的默认模型</Text>
        </div>
        <span className="settings-section-meta">
          更新于{' '}
          {settings?.updated_at
            ? dayjs(settings.updated_at).format('YYYY-MM-DD HH:mm')
            : '—'}
        </span>
      </div>

      {error ? (
        <Alert
          type="error"
          showIcon
          title="模型配置加载失败"
          description={error}
          action={
            <Button size="small" onClick={() => void load()}>
              重试
            </Button>
          }
        />
      ) : (
        <Spin spinning={loading}>
          <Form<FormValues>
            form={form}
            layout="vertical"
            initialValues={{ available_models_text: '' }}
          >
            <div className="settings-form-grid">
              <Form.Item
                name="available_models_text"
                label={
                  <span className="settings-field-label">
                    可用模型清单
                    <Tag bordered={false} className="settings-count-tag">
                      {available_models.length} 个
                    </Tag>
                  </span>
                }
                extra="每行一个模型标识，保存时自动去重去空；支持短别名 (如 fable) 或完整 ID。"
              >
                <TextArea
                  className="settings-models-input"
                  autoSize={{ minRows: 8, maxRows: 18 }}
                  placeholder={'fable\nsonnet\nclaude-opus-5'}
                />
              </Form.Item>

              <aside className="settings-aside">
                <Form.Item
                  name="default_model"
                  label="默认模型"
                  required
                  rules={[{ required: true, message: '请选择默认模型' }]}
                >
                  <Select
                    placeholder="请选择默认模型"
                    allowClear={false}
                    options={available_models.map((m) => ({ value: m, label: m }))}
                    notFoundContent={
                      available_models.length === 0
                        ? '请先在左侧填写可用模型'
                        : undefined
                    }
                  />
                </Form.Item>
                <div className="settings-aside-note">
                  <BulbOutlined />
                  <span>新建实例时未指定模型，将回退到这里的默认值。</span>
                </div>
              </aside>
            </div>

            <div className="settings-pricing">
              <div className="settings-pricing-head">
                <span className="settings-field-label">模型价格</span>
                <span className="settings-pricing-unit">
                  单位：元 / 百万 Token · 留空表示未知
                </span>
              </div>
              <Table<PriceRow>
                className="settings-pricing-table"
                size="small"
                rowKey="model"
                pagination={false}
                scroll={{ y: 300 }}
                dataSource={available_models.map((m) => ({ model: m }))}
                columns={priceColumns}
                locale={{ emptyText: '请先在上方填写可用模型' }}
              />
            </div>

            <div className="settings-actions">
              <Button
                type="primary"
                icon={<SaveOutlined />}
                loading={saving}
                onClick={() => void handleSave()}
              >
                保存配置
              </Button>
              <Button icon={<ReloadOutlined />} onClick={() => void load()}>
                重新加载
              </Button>
              <span className="settings-actions-hint">
                已保存的清单用于实例创建与模型切换
              </span>
            </div>
          </Form>
        </Spin>
      )}
    </section>
  )
}

interface NotifyFormValues {
  enabled: boolean
  webhook_url: string
  secret: string
  base_url: string
  mention_all: boolean
  events: string[]
}

const NOTIFY_EVENT_OPTIONS = [
  { label: '批次完成汇总', value: 'batch_finished' },
  { label: '单条用例失败告警', value: 'run_failed' },
]

function NotifySettingsPanel() {
  const [form] = Form.useForm<NotifyFormValues>()
  const { message } = App.useApp()
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [updatedAt, setUpdatedAt] = useState('')
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const data = await settingsApi.getNotifySettings()
      form.setFieldsValue({
        enabled: data.enabled,
        webhook_url: data.webhook_url,
        secret: data.secret,
        base_url: data.base_url,
        mention_all: data.mention_all,
        events: NOTIFY_EVENT_OPTIONS
          .map((o) => o.value)
          .filter((k) => data.events[k as keyof typeof data.events]),
      })
      setUpdatedAt(data.updated_at)
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : '通知配置加载失败')
    } finally {
      setLoading(false)
    }
  }, [form])

  useEffect(() => {
    void load()
  }, [load])

  const handleSave = async () => {
    let values: NotifyFormValues
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    setSaving(true)
    try {
      const data = await settingsApi.updateNotifySettings({
        enabled: values.enabled,
        webhook_url: values.webhook_url?.trim() ?? '',
        secret: values.secret?.trim() ?? '',
        base_url: values.base_url?.trim() ?? '',
        mention_all: Boolean(values.mention_all),
        events: {
          batch_finished: values.events?.includes('batch_finished') ?? false,
          run_failed: values.events?.includes('run_failed') ?? false,
        },
      })
      setUpdatedAt(data.updated_at)
      message.success('通知配置已保存')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '保存通知配置失败')
    } finally {
      setSaving(false)
    }
  }

  const handleTest = async () => {
    const values = form.getFieldsValue()
    if (!values.webhook_url?.trim()) {
      message.warning('请先填写 Webhook 地址')
      return
    }
    setTesting(true)
    try {
      await settingsApi.testNotify({
        webhook_url: values.webhook_url.trim(),
        secret: values.secret?.trim() ?? '',
        mention_all: Boolean(values.mention_all),
      })
      message.success('测试消息已发送，请查看钉钉群')
    } catch (err) {
      message.error(err instanceof Error ? err.message : '测试消息发送失败')
    } finally {
      setTesting(false)
    }
  }

  return (
    <section className="settings-section">
      <div className="settings-section-head">
        <div>
          <Title level={4} className="settings-section-title">
            钉钉通知
          </Title>
          <Text type="secondary">测试批次完成或单条用例失败时，通过钉钉自定义机器人推送提醒</Text>
        </div>
        <span className="settings-section-meta">
          更新于{' '}
          {updatedAt ? dayjs(updatedAt).format('YYYY-MM-DD HH:mm') : '—'}
        </span>
      </div>

      {error ? (
        <Alert
          type="error"
          showIcon
          title="通知配置加载失败"
          description={error}
          action={
            <Button size="small" onClick={() => void load()}>
              重试
            </Button>
          }
        />
      ) : (
        <Spin spinning={loading}>
          <Form
            form={form}
            layout="vertical"
            initialValues={{ enabled: false, events: ['batch_finished', 'run_failed'] }}
          >
            <div className="settings-form-grid">
              <div>
                <Form.Item
                  name="webhook_url"
                  label="Webhook 地址"
                  dependencies={['enabled']}
                  rules={[
                    ({ getFieldValue }) => ({
                      validator(_, value: string) {
                        if (!getFieldValue('enabled') || value?.trim()) {
                          return Promise.resolve()
                        }
                        return Promise.reject(new Error('启用通知前请填写 Webhook 地址'))
                      },
                    }),
                  ]}
                  extra="钉钉群 → 群设置 → 机器人 → 添加自定义机器人，复制 Webhook 地址"
                >
                  <Input placeholder="https://oapi.dingtalk.com/robot/send?access_token=..." />
                </Form.Item>
                <Form.Item
                  name="secret"
                  label="加签密钥"
                  extra="安全设置选择「加签」时填写（SEC 开头）；留空表示使用 IP 白名单"
                >
                  <Input.Password placeholder="SEC..." autoComplete="new-password" />
                </Form.Item>
                <Form.Item
                  name="base_url"
                  label="系统访问地址"
                  extra="用于消息里的回链，如 http://your-host:8010；留空则消息不带链接"
                >
                  <Input placeholder="http://your-host:8010" />
                </Form.Item>
              </div>

              <aside className="settings-aside">
                <Form.Item name="enabled" label="启用通知" valuePropName="checked">
                  <Switch />
                </Form.Item>
                <Form.Item
                  name="mention_all"
                  label="@所有人"
                  valuePropName="checked"
                  extra="需机器人在群内是群主/管理员；无权限时钉钉会拒收，系统会自动退回普通消息重发"
                >
                  <Switch />
                </Form.Item>
                <Form.Item name="events" label="推送事件">
                  <Checkbox.Group options={NOTIFY_EVENT_OPTIONS} />
                </Form.Item>
                <div className="settings-aside-note">
                  <BulbOutlined />
                  <span>同一批次只推一条失败告警，避免触发钉钉机器人限流（20 条/分钟）。</span>
                </div>
              </aside>
            </div>

            <div className="settings-actions">
              <Button
                type="primary"
                icon={<SaveOutlined />}
                loading={saving}
                onClick={() => void handleSave()}
              >
                保存配置
              </Button>
              <Button icon={<SendOutlined />} loading={testing} onClick={() => void handleTest()}>
                发送测试消息
              </Button>
              <span className="settings-actions-hint">
                通知发送失败只记录后端日志，不影响测试执行
              </span>
            </div>
          </Form>
        </Spin>
      )}
    </section>
  )
}

function AppearanceSettings() {
  const theme = useUiPrefs((s) => s.theme)
  const commandMode = useUiPrefs((s) => s.commandMode)
  const setTheme = useUiPrefs((s) => s.setTheme)
  const setCommandMode = useUiPrefs((s) => s.setCommandMode)

  return (
    <section className="settings-section">
      <div className="settings-section-head">
        <div>
          <Title level={4} className="settings-section-title">
            外观与交互
          </Title>
          <Text type="secondary">切换即时生效，偏好只保存在当前浏览器</Text>
        </div>
      </div>

      <Form layout="vertical">
        <div className="settings-form-grid">
          <div>
            <Form.Item
              label="黑暗模式"
              extra="开启为终端风深色主题，关闭切换为浅色主题"
            >
              <Switch
                checked={theme === 'dark'}
                checkedChildren="深色"
                unCheckedChildren="浅色"
                onChange={(checked) => setTheme(checked ? 'dark' : 'light')}
              />
            </Form.Item>
            <Form.Item
              label="命令模式"
              extra="开启后展示终端风装饰：等宽字体、$ 命令行提示、底部状态栏与点阵背景"
            >
              <Switch
                checked={commandMode}
                checkedChildren="开"
                unCheckedChildren="关"
                onChange={setCommandMode}
              />
            </Form.Item>
          </div>

          <aside className="settings-aside">
            <div className="settings-aside-note">
              <BulbOutlined />
              <span>偏好写入浏览器 localStorage，刷新与重启后保留；不影响其他浏览器或用户。</span>
            </div>
          </aside>
        </div>
      </Form>
    </section>
  )
}
