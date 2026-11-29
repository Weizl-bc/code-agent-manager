import { App, Form, Input, Modal, Radio, Select, Typography } from 'antd'
import { useEffect, useState } from 'react'

import { settingsApi } from '@/api/settings'
import { useModelSettings } from '@/hooks/useModelSettings'
import { useProjectSettings } from '@/hooks/useProjectSettings'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import type {
  CreateInstancePayload,
  CreatePermissionMode,
  ProviderListResponse,
} from '@/types'

interface Props {
  open: boolean
  onClose: () => void
  onCreate: (payload: CreateInstancePayload) => Promise<void>
}

type Source = 'local' | 'project' | 'git'

interface FormValues {
  name: string
  source: Source
  project_path?: string
  project_id?: string
  git_url?: string
  git_branch?: string
  permission_mode: CreatePermissionMode
  model?: string
  skills?: string[]
  provider_id?: string
}

const PERMISSION_OPTIONS: { value: CreatePermissionMode; label: string }[] = [
  { value: 'default', label: 'default — 需要审批后才执行' },
  { value: 'plan', label: 'plan — 仅规划, 不自动执行' },
  { value: 'auto', label: 'auto — 自动同意工具调用' },
]

/**
 * 新建实例弹窗: 名称 / 项目来源 (本地路径 | Git 仓库) / 权限模式 / 模型,
 * POST /api/instances。Git 来源由后端克隆到 data/repos 后当作 project_path。
 */
export default function CreateInstanceModal({ open, onClose, onCreate }: Props) {
  const { message } = App.useApp()
  const [form] = Form.useForm<FormValues>()
  const [submitting, setSubmitting] = useState(false)
  // 当前来源选择, 用 watch 驱动条件渲染 (antd v6 推荐用法)
  const source = Form.useWatch<Source>('source', form) ?? 'local'
  // 模型来源: 系统设置 (defer: false, 弹窗挂载时即拉取)
  const { settings: modelSettings, loading: modelsLoading } = useModelSettings()
  // 技能库 (可选挂载; 空 = 不挂)
  const { items: skillLibrary, loading: skillsLoading } = useSkillLibrary()
  // 项目配置 (常用 Git 仓库)
  const {
    items: projectConfigs,
    loading: projectsLoading,
    reload: reloadProjects,
  } = useProjectSettings()
  // Claude Code 连接配置 (可选; 不选 = 跟随系统默认, 没有配置则沿用进程环境)
  const [providers, setProviders] = useState<ProviderListResponse | null>(null)
  const [providersLoading, setProvidersLoading] = useState(false)
  const [providersError, setProvidersError] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    form.resetFields()
    form.setFieldsValue({ source: 'local', permission_mode: 'default' })
    void reloadProjects()

    let cancelled = false
    setProvidersLoading(true)
    setProvidersError(null)
    settingsApi
      .listProviders()
      .then((data) => {
        if (!cancelled) setProviders(data)
      })
      .catch((err) => {
        if (!cancelled) {
          setProvidersError(err instanceof Error ? err.message : '加载配置失败')
        }
      })
      .finally(() => {
        if (!cancelled) setProvidersLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, form, reloadProjects])

  const handleOk = async () => {
    let values: FormValues
    try {
      values = await form.validateFields()
    } catch {
      return // 校验失败, antd 已展示错误
    }
    setSubmitting(true)
    try {
      // required 规则已保证 model 非空; 兜底 '' 会被后端 422 拒绝, 不会误建
      const base = {
        name: values.name,
        permission_mode: values.permission_mode,
        model: values.model ?? '',
        skills: values.skills ?? [],
        provider_id: values.provider_id,
        // 先落 starting 占位并立即返回, 克隆/启动在后台完成
        background: true,
      }
      // 按 source 组装: git 模式只发克隆字段, 本地模式只发 project_path
      // (后端 _check_source 要求二选一, 同时给会被 422 拒绝)
      let payload: CreateInstancePayload
      if (values.source === 'project') {
        const project = projectConfigs.find((item) => item.id === values.project_id)
        if (!project) throw new Error('所选项目配置不存在，请刷新后重试')
        payload = {
          ...base,
          git_url: project.git_url,
          git_branch: project.git_branch || undefined,
        }
      } else if (values.source === 'git') {
        payload = {
          ...base,
          git_url: values.git_url!,
          git_branch: values.git_branch || undefined,
        }
      } else {
        payload = { ...base, project_path: values.project_path! }
      }
      await onCreate(payload)
      message.success('实例已创建')
      onClose()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '创建失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title={
        <div className="app-modal-title">
          <span>创建实例</span>
          <Typography.Text type="secondary">
            选择项目目录并配置运行参数，开启一个新的 Claude Code 实例
          </Typography.Text>
        </div>
      }
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      confirmLoading={submitting}
      okText="创建"
      width={720}
    >
      <Form form={form} layout="vertical" className="app-modal-form">
        <div className="app-modal-section">基本信息</div>
        <Form.Item name="name" label="实例名称" rules={[{ required: true, message: '请输入实例名称' }]}>
          <Input placeholder="如: 前端项目" maxLength={100} />
        </Form.Item>
        <Form.Item name="source" label="项目来源">
          <Radio.Group buttonStyle="solid">
            <Radio.Button value="local">本地路径</Radio.Button>
            <Radio.Button value="project">已配置项目</Radio.Button>
            <Radio.Button value="git">Git 仓库</Radio.Button>
          </Radio.Group>
        </Form.Item>
        {source === 'project' ? (
          <Form.Item
            name="project_id"
            label="选择项目"
            rules={[{ required: true, message: '请选择一个已配置项目' }]}
            extra="在左侧「项目配置」中维护 Git 地址与中文名"
          >
            <Select
              showSearch
              optionFilterProp="label"
              loading={projectsLoading}
              placeholder="按中文名选择项目"
              options={projectConfigs.map((project) => ({
                value: project.id,
                label: project.name,
                title: project.git_url,
              }))}
              notFoundContent={
                projectsLoading ? '加载中…' : '暂无项目配置，请先到「项目配置」新建'
              }
            />
          </Form.Item>
        ) : source === 'git' ? (
          <div className="app-form-grid">
            <Form.Item
              name="git_url"
              label="Git 仓库 URL"
              rules={[{ required: true, message: '请输入 git 仓库 URL' }]}
              extra="后端浅克隆 (--depth 1) 到 data/repos, 克隆目录作为实例工作区"
            >
              <Input placeholder="如: https://github.com/foo/bar.git" />
            </Form.Item>
            <Form.Item name="git_branch" label="分支" extra="可选; 留空走仓库默认分支">
              <Input placeholder="如: main / dev" />
            </Form.Item>
          </div>
        ) : (
          <Form.Item
            name="project_path"
            label="项目路径"
            rules={[{ required: true, message: '请输入后端机器上的项目绝对路径' }]}
            extra="后端会校验该目录必须存在"
          >
            <Input placeholder="如: D:\projects\web-foo" />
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
            // 后端要求显式指定模型 (缺失 → 422), 没有"留空自动"档位
            rules={[{ required: true, message: '请选择模型' }]}
            extra={
              modelSettings?.default_model
                ? `系统默认: ${modelSettings.default_model}`
                : '可选项来自「系统设置 → 可用模型」'
            }
          >
            <Select
              placeholder="请选择模型"
              loading={modelsLoading}
              options={(modelSettings?.available_models ?? []).map((m) => ({ value: m, label: m }))}
              notFoundContent={
                modelSettings && modelSettings.available_models.length === 0
                  ? '暂无可用模型, 请先在「系统设置」中配置'
                  : undefined
              }
            />
          </Form.Item>
        </div>
        <Form.Item
          name="provider_id"
          label="Claude Code 配置"
          extra={
            providersError
              ? `配置列表加载失败: ${providersError}`
              : '不选择时跟随系统设置里的默认配置; 没有任何配置则沿用后端进程环境'
          }
        >
          <Select
            allowClear
            placeholder="跟随系统默认配置"
            loading={providersLoading}
            optionFilterProp="label"
            options={(providers?.providers ?? []).map((p) => ({
              value: p.id,
              label: p.id === providers?.active_id ? `${p.name} (默认)` : p.name,
            }))}
            notFoundContent={
              providersLoading
                ? '加载中…'
                : '暂无配置, 可到「系统设置 → Claude Code 配置」新建'
            }
          />
        </Form.Item>

        <div className="app-modal-section">扩展</div>
        <Form.Item
          name="skills"
          label="挂载技能"
          extra="可选; 创建后由实例启动时渲染进项目目录, 用 /cam-managed:<标识> 调用"
        >
          <Select
            mode="multiple"
            allowClear
            placeholder="不挂载任何技能"
            loading={skillsLoading}
            optionFilterProp="label"
            maxTagCount={10}
            options={skillLibrary.map((s) => ({
              value: s.slug,
              label: `${s.slug} (${s.kind})`,
              title: s.description,
            }))}
            notFoundContent={
              skillsLoading ? '加载中…' : '技能库为空, 可稍后到左侧菜单「技能库」新建'
            }
          />
        </Form.Item>
      </Form>
    </Modal>
  )
}
