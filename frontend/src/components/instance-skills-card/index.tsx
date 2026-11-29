import {
  Alert,
  App,
  Button,
  Modal,
  Popconfirm,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import {
  EditOutlined,
  InfoCircleOutlined,
  ReloadOutlined,
  SyncOutlined,
  ToolOutlined,
  WarningOutlined,
} from '@ant-design/icons'
import { useState } from 'react'

import { instanceApi } from '@/api/instances'
import { useSkillLibrary } from '@/hooks/useSkillLibrary'
import type { Instance } from '@/types'

const { Text } = Typography

interface Props {
  instance: Instance
  /** 挂载集/重启成功后回调 (实例对象已变, 让详情页重新拉取) */
  onChanged: () => void
}

/**
 * 实例技能挂载卡片.
 *
 * 挂载集是**启动即生效**的: 插件只在 CLI 启动时读一次, 所以改挂载、改内容都需要重启 ——
 * 后端在改挂载时会顺带就地重启, 这里如实提示"此后 CLI 是全新会话 (无 resume)"。
 *
 * 生效状态取 skills_mount (挂载意图 vs init 实报的对照): null = init 还没到, 显示"待确认"
 * 而不是"未生效" —— 重启后有几秒空窗, 这是事实未到, 不是失败。
 */
export default function InstanceSkillsCard({ instance, onChanged }: Props) {
  const { message, modal } = App.useApp()
  const { items: library, loading: libraryLoading, error: libraryError } = useSkillLibrary()
  const [editOpen, setEditOpen] = useState(false)
  const [draft, setDraft] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [restarting, setRestarting] = useState(false)

  const mounted = instance.skills
  const status = instance.skills_mount
  const sessionSkills = instance.session_skills

  const openEdit = () => {
    setDraft(mounted)
    setEditOpen(true)
  }

  const handleSaveMounts = async () => {
    setSaving(true)
    message.open({ key: 'skills', type: 'loading', content: '正在重启实例以应用挂载…', duration: 0 })
    try {
      await instanceApi.setSkills(instance.id, draft)
      message.open({
        key: 'skills',
        type: 'success',
        content: draft.length
          ? `已挂载 ${draft.length} 个技能, 实例已重启 (CLI 为全新会话)`
          : '已清空挂载, 实例已重启 (CLI 为全新会话)',
        duration: 3,
      })
      setEditOpen(false)
      onChanged()
    } catch (err) {
      message.open({
        key: 'skills',
        type: 'error',
        content: err instanceof Error ? err.message : '挂载失败',
        duration: 5,
      })
    } finally {
      setSaving(false)
    }
  }

  const doRestart = async () => {
    setRestarting(true)
    message.open({ key: 'restart', type: 'loading', content: '正在重启实例…', duration: 0 })
    try {
      await instanceApi.restart(instance.id)
      message.open({ key: 'restart', type: 'success', content: '实例已重启', duration: 3 })
      onChanged()
    } catch (err) {
      message.open({
        key: 'restart',
        type: 'error',
        content: err instanceof Error ? err.message : '重启失败',
        duration: 5,
      })
    } finally {
      setRestarting(false)
    }
  }

  const confirmRestart = () => {
    modal.confirm({
      title: '重启实例?',
      content: (
        <div>
          <p>
            CLI 侧将开启<Text strong>全新会话 (无 resume)</Text>: 管理侧消息日志保留, 但 CLI
            不再记得上文。
          </p>
          <p>重新渲染并加载当前挂载集 ({mounted.length} 个技能)。</p>
        </div>
      ),
      okText: '重启',
      onOk: doRestart,
    })
  }

  const statusTag = () => {
    if (mounted.length === 0) return <Tag>未挂载</Tag>
    if (!status) {
      return (
        <Tooltip title="实例重启后 init 清单尚未到达, 稍候自动确认">
          <Tag icon={<SyncOutlined spin />} color="processing">
            待确认
          </Tag>
        </Tooltip>
      )
    }
    if (status.ok) {
      return <Tag color="success">已生效</Tag>
    }
    return (
      <Tag color="warning" icon={<WarningOutlined />}>
        {status.missing.length ? `${status.missing.length} 个未生效` : '有异常'}
      </Tag>
    )
  }

  return (
    <div className="instance-skills">
      <div className="instance-skills-head">
        <div className="instance-skills-heading">
          <div className="instance-skills-title">
            当前挂载
            <Tag bordered={false} className="settings-count-tag">
              {mounted.length} 个
            </Tag>
            {statusTag()}
          </div>
          <div className="instance-skills-desc">
            挂载集与技能内容在 CLI 启动时读取一次，变更后需要重启实例
          </div>
        </div>
        <Space>
          <Button icon={<EditOutlined />} onClick={openEdit}>
            编辑挂载
          </Button>
          <Popconfirm
            title="重启实例?"
            description={
              <div style={{ maxWidth: 320 }}>
                CLI 侧为全新会话 (无 resume); 重新加载当前挂载集与最新内容。
              </div>
            }
            okText="重启"
            onConfirm={doRestart}
          >
            <Button icon={<ReloadOutlined />} loading={restarting}>
              重启
            </Button>
          </Popconfirm>
        </Space>
      </div>

      <div className="instance-skills-body">
        {mounted.length === 0 ? (
          <div className="app-empty instance-skills-empty">
            <span className="app-empty-icon">
              <ToolOutlined />
            </span>
            <div className="app-empty-title">尚未挂载技能</div>
            <div className="app-empty-desc">
              从技能库中选择要挂载的条目，保存后实例内即可通过
              <Text code>/cam-managed:&lt;标识&gt;</Text> 调用。
            </div>
            <Button type="primary" icon={<EditOutlined />} onClick={openEdit}>
              选择技能
            </Button>
          </div>
        ) : (
          <Space direction="vertical" size={10} style={{ width: '100%' }}>
            <Space size={6} wrap>
              {mounted.map((slug) => {
                const missing = status?.missing?.includes(slug)
                return (
                  <Tooltip key={slug} title={missing ? '已挂载但仍未生效, 建议重启' : undefined}>
                    <Tag color={missing ? 'warning' : 'blue'}>
                      {missing ? <WarningOutlined /> : null} {slug}
                    </Tag>
                  </Tooltip>
                )
              })}
            </Space>

            {status && !status.ok ? (
              <Alert
                type="warning"
                showIcon
                title="挂载与实例实报不一致"
                description={
                  <Space direction="vertical" size={2}>
                    {status.missing.length ? (
                      <span>
                        挂了但未生效: <Text code>{status.missing.join(', ')}</Text> (重启可重试)
                      </span>
                    ) : null}
                    {status.extra.length ? (
                      <span>
                        未挂却出现 (多为残留): <Text code>{status.extra.join(', ')}</Text>
                      </span>
                    ) : null}
                  </Space>
                }
                action={
                  <Button size="small" onClick={confirmRestart}>
                    重启
                  </Button>
                }
              />
            ) : null}

            {sessionSkills ? (
              <Text type="secondary" style={{ fontSize: 12 }}>
                实例实报 (init): {sessionSkills.length ? sessionSkills.join(', ') : '空'}
              </Text>
            ) : null}
            <Text type="secondary" style={{ fontSize: 12 }}>
              挂载集与技能内容在 CLI 启动时读取一次 —— 变更后需重启才对实例生效。
            </Text>
          </Space>
        )}
      </div>

      <Modal
        title={
          <div className="app-modal-title">
            <span>编辑技能挂载</span>
            <Text type="secondary">
              保存后会就地重启实例，CLI 侧为全新会话 (无 resume)
            </Text>
          </div>
        }
        open={editOpen}
        onCancel={() => setEditOpen(false)}
        onOk={() => void handleSaveMounts()}
        confirmLoading={saving}
        okText="保存并重启实例"
        width={640}
        destroyOnHidden
      >
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div className="app-callout">
            <InfoCircleOutlined className="app-callout-icon" />
            <div>
              <div className="app-callout-title">保存会重启实例</div>
              <div className="app-callout-desc">
                消息日志会保留，但实例内的 CLI 不再记得之前的对话上下文。
              </div>
            </div>
          </div>
          {libraryError ? (
            <Alert type="error" showIcon title="技能库加载失败" description={libraryError} />
          ) : null}
          <Spin spinning={libraryLoading}>
            <Select
              mode="multiple"
              style={{ width: '100%' }}
              placeholder="从技能库中选择要挂载的技能 (可留空 = 清空挂载)"
              value={draft}
              onChange={setDraft}
              optionFilterProp="label"
              allowClear
              maxTagCount={10}
              options={library.map((s) => ({
                value: s.slug,
                label: `${s.slug} (${s.kind})`,
                title: s.description,
              }))}
              notFoundContent={
                libraryLoading ? '加载中…' : '技能库为空, 请先到左侧菜单「技能库」新建'
              }
            />
          </Spin>
          <Text type="secondary" style={{ fontSize: 12 }}>
            未在库中的 slug 会在保存时被拒绝 (422); 已挂载但库中不存在的条目请就地移除。
          </Text>
        </Space>
      </Modal>
    </div>
  )
}