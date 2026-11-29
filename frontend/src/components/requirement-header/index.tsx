import { Button, Popconfirm, Space, Tag, Typography } from 'antd'
import {
  ArrowLeftOutlined,
  CheckCircleOutlined,
  DeleteOutlined,
  FileTextOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  StopOutlined,
  UndoOutlined,
  WarningOutlined,
} from '@ant-design/icons'

import PageHeader from '@/components/page-header'
import type { Requirement } from '@/types'
import {
  REQUIREMENT_STATUS_COLOR,
  REQUIREMENT_STATUS_LABEL,
  requirementTone,
} from '@/utils/requirement'

interface Props {
  requirement: Requirement
  /** 全部子实例数 (含已取消; 删除是否 cascade 以它为准) */
  childCount: number
  busy: string | null
  onStart: () => void
  onResume: () => void
  onCancel: () => void
  onComplete: () => void
  onReopen: () => void
  onDelete: (cascade: boolean) => void
  onClose: () => void
  onShowBrief?: () => void
}

const TERMINAL = new Set(['completed', 'failed', 'cancelled'])

export default function RequirementHeader({
  requirement,
  childCount,
  busy,
  onStart,
  onResume,
  onCancel,
  onComplete,
  onReopen,
  onDelete,
  onClose,
  onShowBrief,
}: Props) {
  const terminal = TERMINAL.has(requirement.status)
  const provisioning = requirement.provisioning
  const canStart =
    !provisioning && !requirement.orchestrator_instance_id && !terminal
  const canResume =
    !provisioning &&
    (requirement.needs_resume ||
      Boolean(
        requirement.orchestrator_instance_id &&
          !requirement.orchestrator_running &&
          !terminal,
      ))

  return (
    <PageHeader
      tone={requirementTone(requirement.status)}
      icon={<PlayCircleOutlined />}
      crumb={`~/requirements/${requirement.id.slice(0, 8)} $ show`}
      title={
        <>
          {requirement.title}
          <Tag bordered={false} color={REQUIREMENT_STATUS_COLOR[requirement.status]} className="status-chip">
            {REQUIREMENT_STATUS_LABEL[requirement.status]}
          </Tag>
          {provisioning && (
            <Tag bordered={false} color="processing">
              准备工作区…
            </Tag>
          )}
          {requirement.needs_resume && (
            <Tag bordered={false} color="orange" icon={<WarningOutlined />}>
              需要恢复
            </Tag>
          )}
        </>
      }
      description={
        <span className="detail-subline">
          <span className="detail-id">#{requirement.id.slice(0, 8)}</span>
          <span className="detail-sep" />
          <Typography.Text type="secondary" ellipsis style={{ maxWidth: 520 }}>
            {requirement.workspace_path}
          </Typography.Text>
        </span>
      }
      extra={
        <Space wrap>
          {onShowBrief && (
            <Button icon={<FileTextOutlined />} onClick={onShowBrief}>
              需求描述
            </Button>
          )}
          <Button icon={<ArrowLeftOutlined />} onClick={onClose}>
            关闭
          </Button>
          {canStart && (
            <Button
              type="primary"
              icon={<PlayCircleOutlined />}
              loading={busy === 'start'}
              onClick={onStart}
            >
              启动编排
            </Button>
          )}
          {canResume && (
            <Button
              type="primary"
              icon={<ReloadOutlined />}
              loading={busy === 'resume'}
              onClick={onResume}
            >
              恢复编排
            </Button>
          )}
          {!terminal && requirement.status !== 'draft' && (
            <Popconfirm
              title="取消该需求？"
              description="将停止编排实例与所有活动子实例，记录与工作区保留。"
              okText="取消需求"
              okButtonProps={{ danger: true }}
              cancelText="返回"
              onConfirm={onCancel}
            >
              <Button danger icon={<StopOutlined />} loading={busy === 'cancel'}>
                取消需求
              </Button>
            </Popconfirm>
          )}
          {requirement.status === 'review' && (
            <Button
              type="primary"
              icon={<CheckCircleOutlined />}
              loading={busy === 'complete'}
              onClick={onComplete}
            >
              验收完成
            </Button>
          )}
          {terminal && (
            <Button
              icon={<UndoOutlined />}
              loading={busy === 'reopen'}
              onClick={onReopen}
            >
              重新打开
            </Button>
          )}
          <Popconfirm
            title="彻底删除该需求？"
            description={
              childCount > 0
                ? `将删除需求、编排实例与 ${childCount} 个子实例及其历史，不可恢复。`
                : '将删除需求与编排实例及其历史，不可恢复。'
            }
            okText="彻底删除"
            okButtonProps={{ danger: true }}
            cancelText="取消"
            onConfirm={() => onDelete(childCount > 0)}
          >
            <Button danger icon={<DeleteOutlined />} loading={busy === 'delete'}>
              删除
            </Button>
          </Popconfirm>
        </Space>
      }
    />
  )
}
