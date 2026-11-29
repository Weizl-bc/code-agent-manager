import type {
  CreateSkillPayload,
  ModelSettings,
  NotifySettings,
  NotifySettingsPayload,
  ProjectConfig,
  ProjectConfigListResponse,
  ProjectConfigPayload,
  ProviderListResponse,
  ProviderPayload,
  ProviderProfile,
  SkillDetail,
  SkillListResponse,
  UpdateSkillPayload,
} from '@/types'
import { del, get, post, put } from '@/utils/request'

export const settingsApi = {
  /** GET /api/settings/models — 读取可用模型清单与默认模型 */
  getModelSettings: () => get<ModelSettings>('/settings/models'),

  /** PUT /api/settings/models — 整单更新模型配置 (成功即持久化) */
  updateModelSettings: (
    data: Pick<ModelSettings, 'available_models' | 'default_model' | 'model_pricing'>,
  ) => put<ModelSettings>('/settings/models', data),

  // ------------------------------------------------------------ 项目配置

  /** GET /api/settings/projects — 常用 Git 仓库列表 */
  listProjects: () => get<ProjectConfigListResponse>('/settings/projects'),

  /** POST /api/settings/projects — 新建 (名称重复 → 422) */
  createProject: (data: ProjectConfigPayload) =>
    post<ProjectConfig>('/settings/projects', data),

  /** PUT /api/settings/projects/{id} — 整条更新 */
  updateProject: (id: string, data: ProjectConfigPayload) =>
    put<ProjectConfig>(`/settings/projects/${encodeURIComponent(id)}`, data),

  /** DELETE /api/settings/projects/{id} */
  deleteProject: (id: string) =>
    del<void>(`/settings/projects/${encodeURIComponent(id)}`),

  // ------------------------------------------------------------ skill 库

  /** GET /api/settings/skills — 库列表 (不含正文) */
  listSkills: () => get<SkillListResponse>('/settings/skills'),

  /** GET /api/settings/skills/{slug} — 详情 (含正文), 供编辑弹窗回填 */
  getSkill: (slug: string) => get<SkillDetail>(`/settings/skills/${encodeURIComponent(slug)}`),

  /** POST /api/settings/skills — 新建 (slug 已存在或校验失败 → 422) */
  createSkill: (data: CreateSkillPayload) => post<SkillDetail>('/settings/skills', data),

  /** PUT /api/settings/skills/{slug} — 改 description/正文/kind (不支持改名) */
  updateSkill: (slug: string, data: UpdateSkillPayload) =>
    put<SkillDetail>(`/settings/skills/${encodeURIComponent(slug)}`, data),

  /** DELETE /api/settings/skills/{slug} — 仍被实例挂载 → 409 (detail 带实例名) */
  deleteSkill: (slug: string) => del<void>(`/settings/skills/${encodeURIComponent(slug)}`),

  // ------------------------------------------------------ Claude Code Provider

  /** GET /api/settings/providers — Provider 列表 + 活动项 */
  listProviders: () => get<ProviderListResponse>('/settings/providers'),

  /** POST /api/settings/providers — 新建 (首条自动设为活动; 校验失败 → 422) */
  createProvider: (data: ProviderPayload) =>
    post<ProviderProfile>('/settings/providers', data),

  /** PUT /api/settings/providers/{id} — 整条更新 */
  updateProvider: (id: string, data: ProviderPayload) =>
    put<ProviderProfile>(`/settings/providers/${encodeURIComponent(id)}`, data),

  /** DELETE /api/settings/providers/{id} — 仍被实例绑定 → 409 (detail 带实例名) */
  deleteProvider: (id: string) =>
    del<void>(`/settings/providers/${encodeURIComponent(id)}`),

  /** PUT /api/settings/providers/active — 切换全局默认 (只影响之后新建的实例) */
  setActiveProvider: (provider_id: string) =>
    put<ProviderListResponse>('/settings/providers/active', { provider_id }),

  // ------------------------------------------------------------ 钉钉通知

  /** GET /api/settings/notify — 通知配置 */
  getNotifySettings: () => get<NotifySettings>('/settings/notify'),

  /** PUT /api/settings/notify — 整单更新 (校验失败 → 422) */
  updateNotifySettings: (data: NotifySettingsPayload) =>
    put<NotifySettings>('/settings/notify', data),

  /** POST /api/settings/notify/test — 发送测试消息 (钉钉侧失败 → 502) */
  testNotify: (data: { webhook_url: string; secret: string; mention_all: boolean }) =>
    post<{ ok: boolean }>('/settings/notify/test', data),
}