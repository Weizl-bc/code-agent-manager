import { Typography } from 'antd'
import type { ReactNode } from 'react'

const { Title, Text } = Typography

interface Props {
  icon: ReactNode
  title: ReactNode
  description?: ReactNode
  extra?: ReactNode
  tone?: 'blue' | 'violet' | 'green' | 'orange' | 'red'
  crumb?: string
}

/** 页面通用页头: 命令行面包屑 + 标题 + 说明 + 右侧操作区 (终端风设计稿) */
export default function PageHeader({ icon, title, description, extra, tone = 'blue', crumb }: Props) {
  return (
    <header className="app-page-head">
      <span className={`app-page-mark tone-${tone}`}>{icon}</span>
      <div className="app-page-title">
        {crumb ? (
          <div className="app-crumb">
            cam <b>{crumb}</b>
          </div>
        ) : null}
        <Title level={3}>{title}</Title>
        {description ? (
          <Text type="secondary" className="app-page-desc">
            {description}
          </Text>
        ) : null}
      </div>
      {extra ? <div className="app-page-extra">{extra}</div> : null}
    </header>
  )
}
