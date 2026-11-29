import type { CompactionsSnapshot } from '@/types'
import { get } from '@/utils/request'

export const compactionApi = {
  /** GET /api/instances/{id}/compactions — 压缩历史 (新的在前, 含摘要正文) */
  list: (id: string, limit = 50) =>
    get<CompactionsSnapshot>(`/instances/${id}/compactions`, { limit }),
}
