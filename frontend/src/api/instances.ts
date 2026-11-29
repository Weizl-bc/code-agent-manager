import type {
  CreateInstancePayload,
  ImageAttachment,
  Instance,
  InstanceListParams,
  InstanceModelUpdateBody,
  SetModelResult,
  InstancesListResponse,
  PermissionMode,
  ResolveApprovalBody,
  RuntimeSnapshot,
  SendMessageMode,
  SetProviderPayload,
  SetSkillsPayload,
} from '@/types'
import request, { del, get, patch, post } from '@/utils/request'

export const instanceApi = {
  /** GET /api/instances — 实例列表 (分页; 可选 q=名称/ID 模糊, status=生命周期过滤) */
  list: (params?: InstanceListParams) =>
    get<InstancesListResponse>('/instances', params),

  /** GET /api/instances/{id} */
  get: (id: string) => get<Instance>(`/instances/${id}`),

  /** POST /api/instances — 创建实例 */
  create: (payload: CreateInstancePayload) =>
    post<Instance>('/instances', payload),

  /** DELETE /api/instances/{id} — 终止实例 (停止会话进程, 保留记录与历史) */
  terminate: (id: string) => del<Instance>(`/instances/${id}`),

  /**
   * DELETE /api/instances/{id}/purge — 彻底删除实例 (不可恢复).
   *
   * 停进程 → 清库内行与事件/任务/审批历史 → 删插件目录。purge 最坏耗时与
   * terminate 同量级 (停进程 + exit hook 收尾), 故单独设 30s 超时。
   */
  purge: (id: string) =>
    request.delete(`/instances/${id}/purge`, {
      timeout: 30_000,
    }) as unknown as Promise<void>,

  /**
   * POST /api/instances/{id}/messages — 发送消息.
   *
   * mode=queue: 运行中排队, 当前轮结束后自动发送; mode=steer: 中断当前轮后立即发送。
   * steer 后端要等 interrupt 的 result 落账 (默认 15s), 单独设 30s 超时。
   */
  sendMessage: (
    id: string,
    text: string,
    mode: SendMessageMode = 'send',
    images?: ImageAttachment[],
  ) => {
    const body: Record<string, unknown> = { text, mode }
    if (images?.length) body.images = images
    if (mode === 'steer') {
      return request.post(`/instances/${id}/messages`, body, {
        timeout: 30_000,
      }) as unknown as Promise<RuntimeSnapshot>
    }
    return post<RuntimeSnapshot>(`/instances/${id}/messages`, body)
  },

  /** POST /api/instances/{id}/interrupt — 中止当前轮 (不结束进程) */
  interrupt: (id: string) =>
    post<RuntimeSnapshot>(`/instances/${id}/interrupt`),

  /** DELETE /api/instances/{id}/queue/{message_id} — 取消一条排队消息 */
  cancelQueuedMessage: (id: string, messageId: string) =>
    request.delete(
      `/instances/${id}/queue/${messageId}`,
    ) as unknown as Promise<RuntimeSnapshot>,

  /** POST /api/instances/{id}/approvals/{request_id}/resolve — 审批决定 */
  resolveApproval: (id: string, requestId: string, body: ResolveApprovalBody) =>
    post<RuntimeSnapshot>(
      `/instances/${id}/approvals/${requestId}/resolve`,
      body,
    ),

  /**
   * PATCH /api/instances/{id}/model — 运行中热切换模型档位 (CLI control 协议 set_model)。
   *
   * 后端语义: 阻塞等 CLI 裁决 (默认 15s), 只有确认成功才返回 200 (status=applied,
   * 真值同时落账 Instance.model)。其余全走 axios 异常分支:
   * - 404 实例不存在 / 410 进程未连接 / 422 模型不在可用清单;
   * - 502 CLI 明确拒绝 (detail 带原因);
   * - 504 超时未见裁决 (含"上一条切换尚未裁决"的在途冲突) —— 在途登记保留,
   *   迟到的裁决照样落账, 稍后轮询自然收敛。
   * 不走通用 patch 助手 (它会吞掉 config): 单独设 30s 超时, 覆盖后端 15s 等待。
   */
  setModel: (id: string, model: string) =>
    // 响应拦截器已在运行时解出 body, 这里把 axios 的类型断言拉回来
    request.patch(`/instances/${id}/model`, {
      model,
    } satisfies InstanceModelUpdateBody, {
      timeout: 30_000,
    }) as unknown as Promise<SetModelResult>,

  /** PATCH /api/instances/{id}/permission — 主动切换权限模式 */
  setPermissionMode: (id: string, mode: PermissionMode) =>
    patch<RuntimeSnapshot>(`/instances/${id}/permission`, { mode }),

  /**
   * PATCH /api/instances/{id}/skills — 整集替换挂载集 (空列表 = 清空).
   *
   * 进程在跑就**就地重启**让新配置生效 (插件只在启动时读一次), 所以这条不是纯写库:
   * 停旧进程最长等 10s + 兜底 kill 5s → 单独设 30s 超时。slug 不在库中 / 渲染失败 → 422,
   * 此时挂载集保持原样 (渲染在停止之前), 跑着的会话不受影响。
   * 响应里的 skills_mount 刚重启完为 null (待确认), init 到达后重新拉取才有结论。
   */
  setSkills: (id: string, skills: string[]) =>
    // 响应拦截器已在运行时解出 body, 这里把 axios 的类型断言拉回来
    request.patch(`/instances/${id}/skills`, {
      skills,
    } satisfies SetSkillsPayload, {
      timeout: 30_000,
    }) as unknown as Promise<Instance>,

  /**
   * PATCH /api/instances/{id}/provider — 切换该实例的 Claude Code 连接配置.
   *
   * 进程在跑就**就地重启**让新环境变量生效 (id / 会话订阅不变), 所以按 terminate
   * 最坏耗时设 30s。provider_id=null 解除绑定, 之后沿用后端进程环境。未知 id → 422,
   * 此时正在跑的进程不受影响。
   */
  setProvider: (id: string, providerId: string | null) =>
    request.patch(`/instances/${id}/provider`, {
      provider_id: providerId,
    } satisfies SetProviderPayload, {
      timeout: 30_000,
    }) as unknown as Promise<Instance>,

  /**
   * POST /api/instances/{id}/restart — 同 id 就地重启 (重渲染当前挂载集).
   *
   * CLI 侧是全新会话 (无 resume): 管理侧消息日志保留, 但 CLI 不再记得上文 —— 弹窗已如实写明。
   * 对已停止的实例也成立 (没有活进程可停)。同样按 terminate 的最坏耗时设 30s 超时。
   */
  restart: (id: string) =>
    request.post(`/instances/${id}/restart`, undefined, {
      timeout: 30_000,
    }) as unknown as Promise<Instance>,
}
