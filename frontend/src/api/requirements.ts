import type {
  ChatMessage,
  CreateChildPayload,
  CreateRequirementPayload,
  Instance,
  Requirement,
  RequirementApproval,
  RequirementDetail,
  RequirementEvent,
  RequirementListParams,
  RequirementsListResponse,
  RuntimeSnapshot,
  SendMessageMode,
} from '@/types'
import request, { get, patch, post } from '@/utils/request'

export const requirementApi = {
  list: (params?: RequirementListParams) =>
    get<RequirementsListResponse>('/requirements', params),

  get: (id: string) => get<RequirementDetail>(`/requirements/${id}`),

  /** 多仓库需求可能触发多次浅克隆, 单独放宽超时 (默认 15s 会误报超时). */
  create: (payload: CreateRequirementPayload) =>
    request.post('/requirements', payload, {
      timeout: 300_000,
    }) as unknown as Promise<Requirement>,

  update: (id: string, payload: { title?: string; description?: string }) =>
    patch<Requirement>(`/requirements/${id}`, payload),

  start: (id: string) =>
    request.post(`/requirements/${id}/start`, undefined, {
      timeout: 30_000,
    }) as unknown as Promise<Requirement>,

  /** 重试后台准备工作区 (克隆失败/服务重启后) */
  retryProvision: (id: string) =>
    post<Requirement>(`/requirements/${id}/provision`),

  resume: (id: string) =>
    request.post(`/requirements/${id}/resume`, undefined, {
      timeout: 30_000,
    }) as unknown as Promise<Requirement>,

  cancel: (id: string) =>
    request.post(`/requirements/${id}/cancel`, undefined, {
      timeout: 30_000,
    }) as unknown as Promise<Requirement>,

  complete: (id: string) => post<Requirement>(`/requirements/${id}/complete`),

  reopen: (id: string) =>
    request.post(`/requirements/${id}/reopen`, undefined, {
      timeout: 30_000,
    }) as unknown as Promise<Requirement>,

  remove: (id: string, cascade = false) =>
    request.delete(`/requirements/${id}`, {
      params: { cascade },
      timeout: 30_000,
    }) as unknown as Promise<void>,

  children: (id: string) => get<Instance[]>(`/requirements/${id}/children`),

  createChild: (id: string, payload: CreateChildPayload) =>
    request.post(`/requirements/${id}/children`, payload, {
      timeout: 120_000,
    }) as unknown as Promise<Instance>,

  approvals: (id: string) =>
    get<RequirementApproval[]>(`/requirements/${id}/approvals`),

  events: (id: string, after = 0, limit = 200) =>
    get<RequirementEvent[]>(`/requirements/${id}/events`, { after, limit }),

  sendMessage: (
    id: string,
    text: string,
    mode: SendMessageMode = 'queue',
  ) =>
    request.post(`/requirements/${id}/messages`, { text, mode }, {
      timeout: 30_000,
    }) as unknown as Promise<RuntimeSnapshot>,

  messages: (id: string, after = 0, tail?: number) =>
    get<ChatMessage[]>(`/requirements/${id}/messages`, { after, tail }),
}
