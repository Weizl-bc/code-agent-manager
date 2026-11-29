import type { ApprovalRecord } from '@/types'
import { get } from '@/utils/request'

export const approvalApi = {
  /** GET /api/instances/{id}/approvals — 当前挂起的审批列表 */
  list: (id: string) => get<ApprovalRecord[]>(`/instances/${id}/approvals`),
}