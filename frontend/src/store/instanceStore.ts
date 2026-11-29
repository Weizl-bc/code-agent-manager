import { create } from 'zustand'

import { instanceApi } from '@/api/instances'
import type {
  CreateInstancePayload,
  Instance,
  InstanceListParams,
  InstancesListResponse,
} from '@/types'

/** 每次"加载更多"扩大的窗口步长 (无限滚动一次追加的条数) */
export const PAGE_SIZE = 12
/** 单次请求可拉取的最大条数 (与后端 GET /api/instances 的 page_size 上限一致) */
export const MAX_PAGE_SIZE = 100

interface InstanceStore {
  instances: Instance[]
  /** 当前筛选下的实例总数 (后端 total, 分页前) */
  total: number
  /** 是否还能加载更多 (已加载窗口未到总数, 且未触达单次上限) */
  hasMore: boolean
  /** 列表筛选条件, 由实例列表页查询控件维护; 增删操作后也按当前筛选刷新 */
  filters: InstanceListParams
  loading: boolean
  error: string | null

  setListPage: (page: Pick<InstancesListResponse, 'items' | 'total' | 'page' | 'page_size'>) => void
  setFilters: (filters: InstanceListParams) => void
  /** 扩大加载窗口并立即拉取 (无限滚动到达底部时触发) */
  loadMore: () => Promise<void>
  fetchInstances: () => Promise<void>
  createInstance: (payload: CreateInstancePayload) => Promise<Instance>
  terminateInstance: (id: string) => Promise<void>
  restartInstance: (id: string) => Promise<void>
  purgeInstance: (id: string) => Promise<void>
}

function sameFilters(a: InstanceListParams, b: InstanceListParams): boolean {
  return (a.q ?? undefined) === (b.q ?? undefined) && (a.status ?? undefined) === (b.status ?? undefined)
}

/** 由一页响应推导窗口状态 */
function pageToState(page: Pick<InstancesListResponse, 'items' | 'total' | 'page' | 'page_size'>) {
  const { items, total } = page
  const pageSize = page.page_size ?? items.length
  const windowCapReached = pageSize >= MAX_PAGE_SIZE && items.length < total
  return {
    instances: items,
    total,
    // 窗口未覆盖总数、且未触达单次上限时继续可加载; 触顶时由前端提示改用筛选
    hasMore: items.length < total && !windowCapReached,
  }
}

/** 实例列表的共享状态: 轮询写入, 增删操作后刷新; 筛选条件跨标签/导航保持 */
export const useInstanceStore = create<InstanceStore>((set, get) => ({
  instances: [],
  total: 0,
  hasMore: false,
  filters: { page: 1, page_size: PAGE_SIZE },
  loading: false,
  error: null,

  setListPage: (page) =>
    set((s) => {
      // 同筛选同窗口, 且后端数据无变化 → 跳过写入, 避免轮询导致 props 抖动;
      // 状态/计数有更新的轮询结果会正常写入 (数据级比对, 而非窗口级)
      if (
        sameFilters(s.filters, page) &&
        (page.page_size ?? page.items.length) === (s.filters.page_size ?? page.items.length) &&
        JSON.stringify(s.instances) === JSON.stringify(page.items)
      ) {
        return {}
      }
      return pageToState(page)
    }),

  setFilters: (filters) =>
    set((s) => {
      // 仅 q/status 这类筛选键变化才重置窗口; 页码/窗口变化由 loadMore 自行管理
      if (sameFilters(s.filters, filters)) return {}
      return { filters: { ...filters, page: 1, page_size: PAGE_SIZE }, hasMore: false }
    }),

  async loadMore() {
    const s = get()
    if (s.loading || !s.hasMore) return
    const cur = s.filters.page_size ?? PAGE_SIZE
    set({ filters: { ...s.filters, page: 1, page_size: Math.min(cur + PAGE_SIZE, MAX_PAGE_SIZE) } })
    await get().fetchInstances()
  },

  async fetchInstances() {
    set({ loading: true, error: null })
    try {
      const res = await instanceApi.list(get().filters)
      set({ ...pageToState(res), loading: false })
    } catch (err) {
      set({ error: err instanceof Error ? err.message : '加载实例失败', loading: false })
    }
  },

  async createInstance(payload) {
    const instance = await instanceApi.create(payload)
    // 列表刷新不阻塞弹窗/跳转; 后台准备完成后轮询自然收敛
    void get().fetchInstances()
    return instance
  },

  async terminateInstance(id) {
    await instanceApi.terminate(id)
    await get().fetchInstances()
  },

  async restartInstance(id) {
    await instanceApi.restart(id)
    await get().fetchInstances()
  },

  async purgeInstance(id) {
    await instanceApi.purge(id)
    await get().fetchInstances()
  },
}))