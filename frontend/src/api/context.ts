import type { ContextDetail, ContextUsage } from '@/types'
import request from '@/utils/request'

export const contextApi = {
  /**
   * GET /api/instances/{id}/context — 实时上下文窗口占用 (CLI get_context_usage).
   *
   * 后端最多等 CLI 回执 10s, 这里放宽到 20s 覆盖排队; 不走通用 get 助手是为了带上 timeout。
   */
  get: (id: string, detail: ContextDetail = 'summary') =>
    request.get(`/instances/${id}/context`, {
      params: { detail },
      timeout: 20_000,
    }) as unknown as Promise<ContextUsage>,
}
