import {
  Alert,
  App,
  Button,
  Form,
  Input,
  Modal,
  Popconfirm,
  Table,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import {
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ProjectOutlined,
  ReloadOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useState } from 'react'

import { settingsApi } from '@/api/settings'
import PageHeader from '@/components/page-header'
import { useProjectSettings } from '@/hooks/useProjectSettings'
import type { ProjectConfig, ProjectConfigPayload } from '@/types'
import { formatTime } from '@/utils/format'

export default function Projects() {
  const { message } = App.useApp()
  const { items, loading, error, reload } = useProjectSettings()
  const [form] = Form.useForm<ProjectConfigPayload>()
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<ProjectConfig | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [deleting, setDeleting] = useState<string | null>(null)

  const openCreate = () => {
    setEditing(null)
    form.resetFields()
    setModalOpen(true)
  }

  const openEdit = (record: ProjectConfig) => {
    setEditing(record)
    form.setFieldsValue({
      name: record.name,
      git_url: record.git_url,
      git_branch: record.git_branch,
    })
    setModalOpen(true)
  }

  const handleSubmit = async () => {
    let values: ProjectConfigPayload
    try {
      values = await form.validateFields()
    } catch {
      return
    }
    setSubmitting(true)
    try {
      if (editing) {
        await settingsApi.updateProject(editing.id, values)
        message.success('项目配置已更新')
      } else {
        await settingsApi.createProject(values)
        message.success('项目配置已创建')
      }
      setModalOpen(false)
      void reload()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '保存失败')
    } finally {
      setSubmitting(false)
    }
  }

  const handleDelete = async (record: ProjectConfig) => {
    setDeleting(record.id)
    try {
      await settingsApi.deleteProject(record.id)
      message.success(`项目「${record.name}」已删除`)
      await reload()
    } catch (err) {
      message.error(err instanceof Error ? err.message : '删除失败')
    } finally {
      setDeleting(null)
    }
  }

  const columns: ColumnsType<ProjectConfig> = [
    {
      title: '项目名称',
      dataIndex: 'name',
      width: 220,
      render: (name: string) => (
        <div className="project-name-cell">
          <span className="project-mark">
            <ProjectOutlined />
          </span>
          <span className="project-name" title={name}>{name}</span>
        </div>
      ),
    },
    {
      title: 'Git 地址',
      dataIndex: 'git_url',
      render: (url: string) => (
        <Typography.Text
          className="project-git-url"
          copyable={{ text: url, tooltips: ['复制地址', '已复制'] }}
          ellipsis={{ tooltip: url }}
        >
          {url}
        </Typography.Text>
      ),
    },
    {
      title: '默认分支',
      dataIndex: 'git_branch',
      width: 150,
      render: (branch: string) =>
        branch ? <Tag color="blue">{branch}</Tag> : <Tag>仓库默认</Tag>,
    },
    {
      title: '更新时间',
      dataIndex: 'updated_at',
      width: 180,
      render: (value: string) => formatTime(value),
    },
    {
      title: '操作',
      key: 'actions',
      width: 140,
      align: 'right',
      render: (_, record) => (
        <div className="project-actions">
          <Tooltip title="编辑">
            <Button
              type="text"
              size="small"
              icon={<EditOutlined />}
              onClick={() => openEdit(record)}
            />
          </Tooltip>
          <Popconfirm
            title="删除该 Git 配置？"
            description="已创建的实例/需求保留创建时的地址快照，不受影响。"
            okText="删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() => void handleDelete(record)}
          >
            <Button
              type="text"
              size="small"
              danger
              icon={<DeleteOutlined />}
              loading={deleting === record.id}
            />
          </Popconfirm>
        </div>
      ),
    },
  ]

  return (
    <div className="app-page projects-page">
      <PageHeader
        icon={<ProjectOutlined />}
        tone="violet"
        title="项目配置"
        crumb="~/projects $ config --list"
        description="维护常用 Git 仓库，创建实例或需求时直接选择"
        extra={
          <>
            <Button
              icon={<ReloadOutlined />}
              loading={loading}
              onClick={() => void reload()}
            >
              刷新
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
              新建项目
            </Button>
          </>
        }
      />

      {error && (
        <Alert
          className="instance-alert"
          type="error"
          showIcon
          title="项目配置加载失败"
          description={error}
          action={<Button size="small" onClick={() => void reload()}>重试</Button>}
        />
      )}

      <section className="app-surface projects-surface">
        <div className="projects-surface-head">
          <div>
            <strong>已配置项目</strong>
            <Typography.Text type="secondary">
              共 {items.length} 个 · 仅用于选择，不会自动克隆
            </Typography.Text>
          </div>
          <Tag bordered={false} color="violet">
            Git
          </Tag>
        </div>
        <Table<ProjectConfig>
          rowKey="id"
          size="middle"
          loading={loading}
          columns={columns}
          dataSource={items}
          pagination={false}
          locale={{
            emptyText: (
              <div className="app-empty projects-empty">
                <span className="app-empty-icon">
                  <ProjectOutlined />
                </span>
                <div className="app-empty-title">还没有项目配置</div>
                <div className="app-empty-desc">
                  添加常用 Git 仓库后，创建实例和需求时可以直接按中文名选择。
                </div>
                <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
                  新建项目
                </Button>
              </div>
            ),
          }}
        />
      </section>

      <Modal
        title={
          <div className="app-modal-title">
            <span>{editing ? '编辑项目配置' : '新建项目配置'}</span>
            <Typography.Text type="secondary">
              配置 Git 地址后，在创建实例/需求时可直接选择
            </Typography.Text>
          </div>
        }
        open={modalOpen}
        onOk={() => void handleSubmit()}
        onCancel={() => setModalOpen(false)}
        confirmLoading={submitting}
        okText={editing ? '保存' : '创建'}
        width={620}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" className="app-modal-form">
          <Form.Item
            name="name"
            label="中文名称"
            rules={[{ required: true, message: '请输入项目名称' }]}
            extra="名称唯一，用于创建实例/需求时识别"
          >
            <Input placeholder="如: 用户中心前端" maxLength={100} />
          </Form.Item>
          <Form.Item
            name="git_url"
            label="Git 地址"
            rules={[{ required: true, message: '请输入 Git 地址' }]}
            extra="支持 HTTPS / SSH 或服务端可访问的本地仓库路径"
          >
            <Input placeholder="如: https://github.com/foo/frontend.git" maxLength={1000} />
          </Form.Item>
          <Form.Item
            name="git_branch"
            label="默认分支"
            extra="可选；留空使用仓库默认分支"
          >
            <Input placeholder="如: main" maxLength={200} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  )
}
