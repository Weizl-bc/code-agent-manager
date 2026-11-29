import type { ChatMessage, ConversationEvent } from '@/types'
import { get } from '@/utils/request'

export const messageApi = {
  /** GET /api/instances/{id}/messages — 对话消息视图 (seq 升序)
   *  after: 增量游标 (只回 seq > after); tail: 首屏窗口 (只回最近 N 条, 与 after 互斥) */
  list: (id: string, after = 0, limit?: number, tail?: number) =>
    get<ChatMessage[]>(`/instances/${id}/messages`, { after, limit, tail }),

  /** GET /api/instances/{id}/events — 全量增量事件日志 */
  events: (id: string, after = 0, limit?: number) =>
    get<ConversationEvent[]>(`/instances/${id}/events`, { after, limit }),
}