# Code Agent Manager — 前端

基于 **React 19 + TypeScript + Vite + Ant Design v6** 的管理后台，用于管理多个 Claude CLI
实例（创建/终止、实时对话日志、工具调用审批、权限模式切换）。

## 目录结构与强制规范

> **所有 `.tsx` 文件必须命名为 `index.tsx`**，页面与组件一律采用目录式组织。
> 该规则由脚本强制检查：`npm run check:layout`（已挂载到 `npm run build` 前置）。违反会构建失败。

```
src/
├── main/index.tsx                # 入口 (唯一 ReactDOM.render + BrowserRouter)
├── app/index.tsx                 # 应用外壳: 左侧导航 + 顶部标签页 (首页 keep-alive,
│                                 #   实例详情按需开/关标签, 隐藏标签保持挂载持续轮询;
│                                 #   激活标签的 URL 同步到地址栏, 支持深链/刷新还原)
├── pages/                        # 页面 (标签页渲染目标, 目录式)
│   ├── instance-list/index.tsx   #   首页标签   实例列表
│   └── instance-detail/index.tsx #   实例标签   实例详情 (props.instanceId 驱动)
├── components/                   # 通用组件 (目录式)
│   ├── status-badge/index.tsx
│   ├── instance-card/index.tsx   #   「详情」→ openInstanceTab 打开展柜
│   ├── message-log/index.tsx
│   ├── markdown-content/index.tsx #   Markdown 渲染 (react-markdown v10), GFM/表格/任务清单/防 XSS
│   ├── approval-card/index.tsx
│   ├── create-instance-modal/index.tsx
│   └── code-block/index.tsx       #   语法高亮代码块 (prism-react-renderer), 复制/超长折叠
├── api/                          # API 封装 (plain .ts)
│   ├── instances.ts
│   ├── messages.ts
│   └── approvals.ts
├── hooks/                        # 数据 hooks (plain .ts)
│   ├── usePolling.ts             #   通用轮询 (竞态安全)
│   ├── useInstances.ts           #   实例列表 5s 轮询 → store
│   └── useApprovals.ts           #   挂起审批 5s 轮询
├── store/
│   ├── instanceStore.ts          # Zustand 共享实例列表
│   └── appTabs.ts                # Zustand 标签页状态 (开/关/激活, 深链还原)
├── types/index.ts                # 与后端 schemas.py 对齐的类型
└── utils/
    ├── request.ts                # axios 实例 + 错误归一化
    └── format.ts
```

**规则**
- 新增页面/组件 = 新建目录 + `index.tsx`，导入时写目录路径（如 `@/components/status-badge`）。
- hooks / api / utils / types 为纯 `.ts`，允许平铺文件。
- 新增 `.tsx` 时必须遵循上述命名，否则 `npm run build` 拦截。

## 开发

```bash
npm install
npm run dev        # http://localhost:8010, /api 代理到 http://127.0.0.1:8000 (CAM_PORT 可改)
npm run build      # check:layout → tsc → vite build
```

## 技术栈

| 用途 | 选型 |
| --- | --- |
| 构建 | Vite 6 + @vitejs/plugin-react |
| UI | Ant Design v6（`App`/`ConfigProvider` 包装）+ @ant-design/icons v6 |
| 状态 | Zustand v5 |
| 路由 | react-router-dom v7（深链解析 + 地址栏同步，页面切换走标签页而非路由） |
| Markdown | react-markdown v10（unified/micromark 引擎）+ remark-gfm + rehype-sanitize + remark-breaks，AI 文本走统一渲染 |
| 代码高亮 | prism-react-renderer v2（Docusaurus 同款, Markdown 内的 fenced code / 无语言代码块 / 工具调用 JSON） |
| HTTP | axios（vite proxy 免 CORS） |

## 后端接口契约

见 `backend/app/api/schemas.py` 与 `backend/app/api/` 路由文件；`src/types/index.ts` 与之对齐。
实时性约定：实例状态/审批 5s 轮询，对话日志 3s 增量轮询（`?after=seq` 游标）。