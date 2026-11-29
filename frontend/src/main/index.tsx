import { ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import 'dayjs/locale/zh-cn'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import 'antd/dist/reset.css'
import '../index.css'
import App from '@/app'

dayjs.locale('zh-cn')

// 标记"antd 动效已关闭", index.css 据此解除 Modal prepare 态的 opacity:0
document.documentElement.dataset.antdMotion = 'off'

// 开发态不启用 StrictMode: 多数 effect (轮询/请求) 未做二次执行幂等
createRoot(document.getElementById('root')!).render(
  <>
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm: theme.darkAlgorithm,
        token: {
          // 关闭 antd 动效: 弹层状态机依赖连续 rAF + animationend, 掉帧时 Modal 会停在 opacity:0
          // 且全屏 wrap 拦截点击 (页面像卡死); 配合 index.css 对 prepare 态的覆盖, 弹窗首帧可见
          motion: false,
          colorPrimary: '#22c55e',
          colorInfo: '#38bdf8',
          colorSuccess: '#22c55e',
          colorWarning: '#f59e0b',
          colorError: '#ef4444',
          colorBgBase: '#020617',
          colorBgContainer: '#0e1223',
          colorBgElevated: '#131a30',
          colorBgLayout: '#020617',
          colorBorder: '#334155',
          colorBorderSecondary: '#1e293b',
          colorText: '#f8fafc',
          colorTextSecondary: '#94a3b8',
          colorTextTertiary: '#64748b',
          colorTextQuaternary: '#475569',
          colorLink: '#38bdf8',
          borderRadius: 8,
          fontFamily:
            "'Inter',system-ui,-apple-system,'Segoe UI','Microsoft YaHei',sans-serif",
        },
        components: {
          Menu: {
            darkItemBg: 'transparent',
            darkSubMenuItemBg: 'transparent',
            darkItemSelectedBg: 'rgba(148,163,184,0.08)',
            darkItemSelectedColor: '#f8fafc',
            darkItemColor: '#94a3b8',
            darkItemHoverColor: '#f8fafc',
            itemBorderRadius: 8,
          },
          Table: {
            headerBg: '#0f172a',
            headerColor: '#64748b',
            rowHoverBg: 'rgba(148,163,184,0.045)',
            borderColor: '#1e293b',
          },
          Modal: { contentBg: '#0e1223', headerBg: '#0e1223', titleColor: '#f8fafc' },
          Tabs: {
            itemColor: '#64748b',
            itemSelectedColor: '#22c55e',
            itemHoverColor: '#94a3b8',
            inkBarColor: '#22c55e',
          },
          Input: { colorBgContainer: '#020617' },
          Select: { optionSelectedBg: 'rgba(34,197,94,0.12)' },
          Button: { primaryShadow: '0 0 16px rgba(34,197,94,0.25)' },
        },
      }}
    >
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </ConfigProvider>
  </>,
)