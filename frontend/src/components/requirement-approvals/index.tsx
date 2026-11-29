import { App, Empty, Space, Tag, Typography } from 'antd'
import { SafetyCertificateOutlined } from '@ant-design/icons'

import { instanceApi } from '@/api/instances'
import ApprovalCard from '@/components/approval-card'
import type { RequirementApproval, ResolveApprovalBody } from '@/types'
import { isQuestionApproval } from '@/utils/approvalQuestions'

interface Props {
  approvals: RequirementApproval[]
  onResolved: () => Promise<void> | void
}

export default function RequirementApprovals({ approvals, onResolved }: Props) {
  const { message } = App.useApp()

  const handleResolve = async (requestId: string, body: ResolveApprovalBody) => {
    const approval = approvals.find((item) => item.request_id === requestId)
    if (!approval) return
    await instanceApi.resolveApproval(approval.instance_id, requestId, body)
    const question = isQuestionApproval(approval)
    if (body.behavior === 'allow') {
      message.success(question ? '已提交答案' : '已允许工具调用')
    } else {
      message.success(question ? '已拒绝回答' : '已拒绝工具调用')
    }
    await onResolved()
  }

  if (approvals.length === 0) {
    return (
      <Empty
        image={<SafetyCertificateOutlined style={{ fontSize: 40, color: '#bfbfbf' }} />}
        description="当前没有挂起的审批"
      />
    )
  }

  return (
    <Space direction="vertical" size={14} style={{ width: '100%' }}>
      {approvals.map((approval) => (
        <div key={`${approval.instance_id}:${approval.request_id}`} className="req-approval">
          <div className="req-approval-head">
            <Tag bordered={false} color="blue">
              {approval.instance_name}
            </Tag>
            {approval.worker_role && <Tag>{approval.worker_role}</Tag>}
            <Typography.Text type="secondary" className="req-approval-tool">
              {approval.tool_name}
            </Typography.Text>
          </div>
          <ApprovalCard approval={approval} onResolve={handleResolve} />
        </div>
      ))}
    </Space>
  )
}
