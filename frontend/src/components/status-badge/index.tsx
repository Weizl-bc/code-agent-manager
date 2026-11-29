import type { ReactNode } from 'react'
import { Tag } from 'antd'
import {
  ClockCircleOutlined,
  CloseCircleOutlined,
  MinusCircleOutlined,
  PoweroffOutlined,
  SyncOutlined,
} from '@ant-design/icons'

import type { InstanceStatus } from '@/types'

interface StatusMeta {
  color: string
  text: string
  icon: ReactNode
}

const STATUS_META: Record<InstanceStatus, StatusMeta> = {
  starting: { color: 'blue', text: '启动中', icon: <SyncOutlined spin /> },
  idle: { color: 'default', text: '空闲', icon: <MinusCircleOutlined /> },
  running: { color: 'green', text: '运行中', icon: <SyncOutlined spin /> },
  waiting_approval: { color: 'orange', text: '等待审批', icon: <ClockCircleOutlined /> },
  crashed: { color: 'red', text: '已崩溃', icon: <CloseCircleOutlined /> },
  stopped: { color: 'default', text: '已停止', icon: <PoweroffOutlined /> },
}

export default function StatusBadge({ status }: { status: InstanceStatus }) {
  const meta = STATUS_META[status] ?? STATUS_META.stopped
  return (
    <Tag color={meta.color} icon={meta.icon} className="status-chip" style={{ marginInlineEnd: 0 }}>
      {meta.text}
    </Tag>
  )
}