import { fileURLToPath, URL } from 'node:url'

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 后端 FastAPI 监听端口 (与 backend/config/app_config.py 的 CAM_PORT 一致)
const BACKEND_TARGET = process.env.CAM_BACKEND_URL ?? 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    // 本机访问端口 = 公网 frp 转发端口 (由 frp 服务端配置决定); 避开 5173 上
    // 可能并发的其他 vite 项目, 用专属端口互不干扰
    port: 8010,
    host: '0.0.0.0',
    // vite 6 默认拦截非 localhost 的 Host 头; 开放以允许经 frp 隧道公网访问
    allowedHosts: true,
    // 端口被占时直接报错而非漂移 —— 漂移会让 start 脚本端口清理抓不到前端,
    // 残留的 vite 越积越多 (见 start 脚本的 .dev-ports.txt 机制)
    strictPort: true,
    // 开发态代理, 避免后端 CORS 配置; 生产由 nginx 统一反代
    proxy: {
      '/api': { target: BACKEND_TARGET, changeOrigin: true },
      '/health': { target: BACKEND_TARGET, changeOrigin: true },
    },
  },
})