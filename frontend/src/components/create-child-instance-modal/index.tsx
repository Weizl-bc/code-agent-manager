import {
  App,
  AutoComplete,
  Form,
  Input,
  Modal,
  Radio,
  Select,
  Typography,
} from 'antd'
import { useEffect, useState } from 'react'

import { settingsApi } from '@/api/settings'
import { useModelSettings } from '@/hooks/useModelSettings'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import type {
  CreateChildPayload,
  CreatePermissionMode,
  ProviderListResponse,
  Requirement,
} from '@/types'
import { WORKER_ROLE_OPTIONS } from '@/utils/requirement'

interface Props {
  open: boolean
  requirement: Requirement
  onClose: () => void
  onCreate: (payload: CreateChildPayload) => Promise<void>
}

type Source = 'local' | 'git'

interface FormValues {
  name: string
  worker_role: string
  task_brief?: string
  source: Source
  /** 仅用于从需求仓库下拉回填 project_path, 不提交 */
  repo_path?: string
  project_path?: string
  git_url?: string
  git_branch?: string
  permission_mode: CreatePermissionMode
  model?: string
  provider_id?: string
  skills?: string[]
}

const PERMISSION_OPTIONS: { value: CreatePermissionMode; label: string }[] = [
  { value: 'default', label: 'default — 需要审批后执行' },
  { value: 'plan', label: 'plan — 仅规划' },
  { value: 'auto', label: 'auto — 自动同意工具调用' },
]

export default function CreateChildInstanceModal({
  open,
  requirement,
  onClose,
  onCreate,
}: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm<FormValues>()
  const [submitting, setSubmitting] = useState(false)
  const source = Form.useWatch<Source>('source', form) ?? 'local'
  const { settings: modelSettings, loading: modelsLoading } = useModelSettings()
  const { items: skillLibrary, loading: skillsLoading } = useSkillLibrary()
  const [providers, setProviders] = useState<ProviderListResponse | null>(null)
  const [providersLoading, setProvidersLoading] = useState(false)
  const requirementRepos = (requirement.git_repos ?? []).filter(
    (repo) => Boolean(repo.path),
  )

  useEffect(() => {
    if (!open) return
    form.resetFields()
    const defaultRepo = requirementRepos[0]?.path ?? undefined
    form.setFieldsValue({
      source: 'local',
      permission_mode: requirement.default_permission_mode,
      model: requirement.default_model ?? modelSettings?.default_model,
      provider_id: requirement.default_provider_id ?? undefined,
      skills: requirement.default_skills,
      repo_path: defaultRepo,
      project_path: defaultRepo ?? requirement.workspace_path,
      worker_role: 'backend',
    })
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
  }, [open, form, requirement.id, modelSettings?.default_model])

  const handleOk = async () => {
    let values: FormValues
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    setSubmitting(true)
    try {
      const base = {
        name: values.name,
        permission_mode: values.permission_mode,
        model: values.model ?? '',
        skills: values.skills ?? [],
        provider_id: values.provider_id,
        worker_role: values.worker_role.trim(),
        task_brief: values.task_brief ?? undefined,
      }
      const payload: CreateChildPayload =
        values.source === 'git'
          ? { ...base, git_url: values.git_url!, git_branch: values.git_branch || undefined }
          : { ...base, project_path: values.project_path! }
      await onCreate(payload)
      message.success('子实例已创建')
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '创建子实例失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title={
        <div className="app-modal-title">
          <span>创建子实例</span>
          <Typography.Text type="secondary">
            归属需求「{requirement.title}」；默认配置继承自需求，可单独覆盖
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
        <div className="app-modal-section">角色与目标</div>
        <div className="app-form-grid">
          <Form.Item
            name="name"
            label="实例名称"
            rules={[{ required: true, message: '请输入实例名称' }]}
          >
            <Input placeholder="如: 用户中心 · 前端" maxLength={100} />
          </Form.Item>
          <Form.Item
            name="worker_role"
            label="角色"
            rules={[{ required: true, message: '请输入角色' }]}
            extra="常用角色可下拉选择，也可自由输入"
          >
            <AutoComplete
              options={WORKER_ROLE_OPTIONS}
              placeholder="frontend / backend / test…"
              filterOption={(input, option) =>
                String(option?.value ?? '').includes(input.toLowerCase())
              }
            />
          </Form.Item>
        </div>
        <Form.Item
          name="task_brief"
          label="初始任务说明 (可选)"
          extra="填写后创建时直接发给子实例，并把它标记为已派活"
        >
          <Input.TextArea
            autoSize={{ minRows: 3, maxRows: 8 }}
            maxLength={20_000}
            placeholder="上下文、目标、涉及目录、接口契约、验收标准、验证命令…"
          />
        </Form.Item>

        <div className="app-modal-section">项目目录</div>
        {requirementRepos.length > 0 && (
          <Form.Item
            name="repo_path"
            label="从需求仓库选择"
            extra="选择需求工作区中已克隆的仓库，自动填入项目路径；也可以在下方改用其它目录"
          >
            <Select
              allowClear
              placeholder="选择一个需求仓库"
              optionFilterProp="label"
              options={requirementRepos.map((repo) => ({
                value: repo.path as string,
                label: `${repo.name || repo.url} · ${repo.path}`,
              }))}
              onChange={(value) => {
                if (value) form.setFieldsValue({ project_path: value, source: 'local' })
              }}
            />
          </Form.Item>
        )}
        <Form.Item name="source" label="自定义目录来源">
          <Radio.Group buttonStyle="solid">
            <Radio.Button value="local">本地目录</Radio.Button>
            <Radio.Button value="git">Git 仓库</Radio.Button>
          </Radio.Group>
        </Form.Item>
        {source === 'git' ? (
          <div className="app-form-grid">
            <Form.Item
              name="git_url"
              label="Git 仓库 URL"
              rules={[{ required: true, message: '请输入 git 仓库 URL' }]}
            >
              <Input placeholder="https://github.com/foo/frontend.git" />
            </Form.Item>
            <Form.Item name="git_branch" label="分支">
              <Input placeholder="缺省走默认分支" />
            </Form.Item>
          </div>
        ) : (
          <Form.Item
            name="project_path"
            label="项目路径"
            rules={[{ required: true, message: '请输入项目绝对路径' }]}
            extra="必须与其他活动子实例使用不同目录/仓库"
          >
            <Input placeholder="如: D:\projects\user-center\frontend" />
          </Form.Item>
        )}

        <div className="app-modal-section">运行配置</div>
        <div className="app-form-grid">
          <Form.Item name="permission_mode" label="权限模式">
            <Select options={PERMISSION_OPTIONS} />
          </Form.Item>
          <Form.Item
            name="model"
            label="模型"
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
        <Form.Item name="skills" label="挂载技能">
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
      </Form>
    </Modal>
  )
}
