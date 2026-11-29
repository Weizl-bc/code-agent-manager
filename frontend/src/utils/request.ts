import axios from 'axios'

// 统一 axios 实例: baseURL 走 Vite 代理 → FastAPI (开发) / nginx (生产)
const request = axios.create({
  baseURL: '/api',
  timeout: 15_000,
  headers: { 'Content-Type': 'application/json' },
})

// 响应拦截: 直接返回业务数据; 错误归一化为中文 message (后端 detail 字段)
request.interceptors.response.use(
  (res) => res.data,
  (err) => {
    if (axios.isCancel(err)) return Promise.reject(err)
    if (err.response?.data?.detail !== undefined) {
      const detail = err.response.data.detail
      if (typeof detail === 'string') return Promise.reject(new Error(detail))
      if (Array.isArray(detail)) {
        const msgs = detail
          .map((d) => (d && typeof d === 'object' && 'msg' in d ? String(d.msg) : ''))
          .filter(Boolean)
          .join('; ')
        if (msgs) return Promise.reject(new Error(msgs))
      }
    }
    if (err.code === 'ECONNABORTED') return Promise.reject(new Error('请求超时, 请稍后重试'))
    return Promise.reject(new Error(err.message || '请求失败'))
  },
)

export function get<T>(url: string, params?: object): Promise<T> {
  return request.get(url, { params }) as Promise<T>
}

export function post<T>(url: string, data?: unknown): Promise<T> {
  return request.post(url, data) as Promise<T>
}

export function patch<T>(url: string, data?: unknown): Promise<T> {
  return request.patch(url, data) as Promise<T>
}

export function put<T>(url: string, data?: unknown): Promise<T> {
  return request.put(url, data) as Promise<T>
}

export function del<T>(url: string): Promise<T> {
  return request.delete(url) as Promise<T>
}

export default request