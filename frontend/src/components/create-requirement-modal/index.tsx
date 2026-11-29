import {
  App,
  Button,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Switch,
  Typography,
} from 'antd'
import { MinusCircleOutlined, PlusOutlined } from '@ant-design/icons'
import { useEffect, useState } from 'react'

import { settingsApi } from '@/api/settings'
import { useModelSettings } from '@/hooks/useModelSettings'
import { useProjectSettings } from '@/hooks/useProjectSettings'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import type {
  CreatePermissionMode,
  CreateRequirementPayload,
  ProviderListResponse,
} from '@/types'

interface Props {
  open: boolean
  onClose: () => void
  onCreate: (payload: CreateRequirementPayload) => Promise<void>
}

interface RequirementRepoForm {
  /** 仅用于从项目配置回填 URL/分支, 不提交 */
  project_id?: string
  url: string
  branch?: string
}

interface FormValues {
  title: string
  description?: string
  git_repos: RequirementRepoForm[]
  permission_mode: CreatePermissionMode
  model?: string
  provider_id?: string
  skills?: string[]
  max_children: number
  auto_start: boolean
}

const PERMISSION_OPTIONS: { value: CreatePermissionMode; label: string }[] = [
  { value: 'default', label: 'default — 需要审批后才执行' },
  { value: 'plan', label: 'plan — 仅规划, 不自动执行' },
  { value: 'auto', label: 'auto — 自动同意工具调用' },
]

export default function CreateRequirementModal({ open, onClose, onCreate }: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm<FormValues>()
  const [submitting, setSubmitting] = useState(false)
  const { settings: modelSettings, loading: modelsLoading } = useModelSettings()
  const { items: skillLibrary, loading: skillsLoading } = useSkillLibrary()
  const {
    items: projectConfigs,
    loading: projectsLoading,
    reload: reloadProjects,
  } = useProjectSettings()
  const [providers, setProviders] = useState<ProviderListResponse | null>(null)
  const [providersLoading, setProvidersLoading] = useState(false)

  useEffect(() => {
    if (!open) return
    form.resetFields()
    form.setFieldsValue({
      git_repos: [{ project_id: undefined, url: '', branch: '' }],
      permission_mode: 'default',
      max_children: 8,
      auto_start: false,
      model: modelSettings?.default_model,
    })
    void reloadProjects()
    let cancelled = false
    setProvidersLoading(true)
    settingsApi
      .listProviders()
      .then((data) => {
        if (!cancelled) setProviders(data)
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setProvidersLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, form, modelSettings?.default_model, reloadProjects])

  const handleOk = async () => {
    let values: FormValues
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    const repos = (values.git_repos ?? [])
      .map((repo) => ({ url: repo.url.trim(), branch: repo.branch?.trim() || null }))
      .filter((repo) => repo.url)
    if (repos.length === 0) {
      message.error('至少需要配置一个 Git 仓库')
      return
    }
    setSubmitting(true)
    try {
      const payload: CreateRequirementPayload = {
        title: values.title,
        description: values.description ?? '',
        git_repos: repos,
        permission_mode: values.permission_mode,
        model: values.model,
        provider_id: values.provider_id,
        skills: values.skills ?? [],
        max_children: values.max_children,
        auto_start: values.auto_start,
        background: true,
      }
      await onCreate(payload)
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '创建需求失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title={
        <div className="app-modal-title">
          <span>新建需求</span>
          <Typography.Text type="secondary">
            需求由编排实例统一拆解、派活与验收，子实例在需求详情中创建
          </Typography.Text>
        </div>
      }
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      confirmLoading={submitting}
      okText="创建"
      width={760}
    >
      <Form form={form} layout="vertical" className="app-modal-form">
        <div className="app-modal-section">需求内容</div>
        <Form.Item
          name="title"
          label="需求标题"
          rules={[{ required: true, message: '请输入需求标题' }]}
        >
          <Input placeholder="如: 用户中心前后端联调" maxLength={200} />
        </Form.Item>
        <Form.Item name="description" label="需求描述 (Markdown)">
          <Input.TextArea
            placeholder="背景、目标、接口契约、验收标准…"
            autoSize={{ minRows: 4, maxRows: 10 }}
            maxLength={50_000}
          />
        </Form.Item>

        <div className="app-modal-section">工作区 Git 仓库</div>
        <Typography.Paragraph type="secondary" className="req-repo-hint">
          至少配置一个仓库；后端会浅克隆每个仓库到需求工作区的独立子目录，编排实例可以同时查看多个仓库。
        </Typography.Paragraph>
        <Form.List
          name="git_repos"
          rules={[
            {
              validator: async (_, value) => {
                if (!value || value.length === 0) {
                  throw new Error('至少需要一个 Git 仓库')
                }
              },
            },
          ]}
        >
          {(fields, { add, remove }, { errors }) => (
            <div className="req-repo-list">
              {fields.map((field) => (
                <div key={field.key} className="req-repo-row">
                  <Form.Item
                    name={[field.name, 'project_id']}
                    className="req-repo-project"
                  >
                    <Select
                      allowClear
                      showSearch
                      optionFilterProp="label"
                      loading={projectsLoading}
                      placeholder="从项目配置选择"
                      options={projectConfigs.map((project) => ({
                        value: project.id,
                        label: project.name,
                        title: project.git_url,
                      }))}
                      notFoundContent={
                        projectsLoading ? '加载中…' : '暂无项目配置'
                      }
                      onChange={(projectId) => {
                        if (!projectId) return
                        const project = projectConfigs.find(
                          (item) => item.id === projectId,
                        )
                        if (!project) return
                        form.setFieldValue(
                          ['git_repos', field.name, 'url'],
                          project.git_url,
                        )
                        form.setFieldValue(
                          ['git_repos', field.name, 'branch'],
                          project.git_branch,
                        )
                      }}
                    />
                  </Form.Item>
                  <Form.Item
                    name={[field.name, 'url']}
                    rules={[{ required: true, message: '请输入 Git 仓库 URL' }]}
                    className="req-repo-url"
                  >
                    <Input placeholder="Git 仓库 URL，或从左侧项目配置选择" />
                  </Form.Item>
                  <Form.Item name={[field.name, 'branch']} className="req-repo-branch">
                    <Input placeholder="分支 (可选)" />
                  </Form.Item>
                  <Button
                    type="text"
                    danger
                    icon={<MinusCircleOutlined />}
                    disabled={fields.length === 1}
                    onClick={() => remove(field.name)}
                    title="移除仓库"
                  />
                </div>
              ))}
              <Button
                type="dashed"
                block
                icon={<PlusOutlined />}
                onClick={() => add({ project_id: undefined, url: '', branch: '' })}
              >
                添加 Git 仓库
              </Button>
              <Form.ErrorList errors={errors} />
            </div>
          )}
        </Form.List>

        <div className="app-modal-section">默认运行配置 (子实例可覆盖)</div>
        <div className="app-form-grid">
          <Form.Item name="permission_mode" label="默认权限模式">
            <Select options={PERMISSION_OPTIONS} />
          </Form.Item>
          <Form.Item
            name="model"
            label="默认模型"
            rules={[{ required: true, message: '请选择模型' }]}
          >
            <Select
              loading={modelsLoading}
              options={(modelSettings?.available_models ?? []).map((m) => ({
                value: m,
                label: m,
              }))}
            />
          </Form.Item>
        </div>
        <div className="app-form-grid">
          <Form.Item name="provider_id" label="Claude Code 配置">
            <Select
              allowClear
              loading={providersLoading}
              optionFilterProp="label"
              placeholder="跟随系统默认配置"
              options={(providers?.providers ?? []).map((p) => ({
                value: p.id,
                label: p.id === providers?.active_id ? `${p.name} (默认)` : p.name,
              }))}
            />
          </Form.Item>
          <Form.Item name="max_children" label="子实例上限">
            <InputNumber min={1} max={32} style={{ width: '100%' }} />
          </Form.Item>
        </div>
        <Form.Item name="skills" label="默认挂载技能">
          <Select
            mode="multiple"
            allowClear
            loading={skillsLoading}
            optionFilterProp="label"
            maxTagCount={10}
            options={skillLibrary.map((item) => ({
              value: item.slug,
              label: `${item.slug} (${item.kind})`,
            }))}
          />
        </Form.Item>

        <Form.Item
          name="auto_start"
          label="创建后立即启动编排实例"
          valuePropName="checked"
          extra="启动后编排实例会先阅读需求并给出拆解计划"
        >
          <Switch />
        </Form.Item>
      </Form>
    </Modal>
  )
}
