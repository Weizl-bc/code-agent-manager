import { ConfigProvider, theme } from 'antd'
import type { ThemeConfig } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import dayjs from 'dayjs'
import 'dayjs/locale/zh-cn'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import 'antd/dist/reset.css'
import '../index.css'
import App from '@/app'
import { useUiPrefs, type ThemeMode } from '@/store/uiPrefs'

dayjs.locale('zh-cn')

// 标记"antd 动效已关闭", index.css 据此解除 Modal prepare 态的 opacity:0
document.documentElement.dataset.antdMotion = 'off'

const SHARED_TOKEN = {
  // 关闭 antd 动效: 弹层状态机依赖连续 rAF + animationend, 掉帧时 Modal 会停在 opacity:0
  // 且全屏 wrap 拦截点击 (页面像卡死); 配合 index.css 对 prepare 态的覆盖, 弹窗首帧可见
  motion: false,
  borderRadius: 8,
  fontFamily: "'Inter',system-ui,-apple-system,'Segoe UI','Microsoft YaHei',sans-serif",
}

const DARK_THEME: ThemeConfig = {
  algorithm: theme.darkAlgorithm,
  token: {
    ...SHARED_TOKEN,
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
}

const LIGHT_THEME: ThemeConfig = {
  algorithm: theme.defaultAlgorithm,
  token: {
    ...SHARED_TOKEN,
    colorPrimary: '#16a34a',
    colorInfo: '#0284c7',
    colorSuccess: '#16a34a',
    colorWarning: '#d97706',
    colorError: '#dc2626',
    colorBgBase: '#f6f8fb',
    colorBgContainer: '#ffffff',
    colorBgElevated: '#ffffff',
    colorBgLayout: '#f6f8fb',
    colorBorder: '#cbd5e1',
    colorBorderSecondary: '#e2e8f0',
    colorText: '#0f172a',
    colorTextSecondary: '#475569',
    colorTextTertiary: '#64748b',
    colorTextQuaternary: '#94a3b8',
    colorLink: '#0284c7',
  },
  components: {
    Menu: {
      itemBg: 'transparent',
      subMenuItemBg: 'transparent',
      itemSelectedBg: 'rgba(15,23,42,0.05)',
      itemSelectedColor: '#0f172a',
      itemColor: '#475569',
      itemHoverColor: '#0f172a',
      itemBorderRadius: 8,
    },
    Table: {
      headerBg: '#f1f5f9',
      headerColor: '#64748b',
      rowHoverBg: 'rgba(15,23,42,0.03)',
      borderColor: '#e2e8f0',
    },
    Modal: { contentBg: '#ffffff', headerBg: '#ffffff', titleColor: '#0f172a' },
    Tabs: {
      itemColor: '#64748b',
      itemSelectedColor: '#16a34a',
      itemHoverColor: '#334155',
      inkBarColor: '#16a34a',
    },
    Input: { colorBgContainer: '#ffffff' },
    Select: { optionSelectedBg: 'rgba(22,163,74,0.10)' },
    Button: { primaryShadow: '0 0 16px rgba(22,163,74,0.18)' },
  },
}

const THEMES: Record<ThemeMode, ThemeConfig> = {
  dark: DARK_THEME,
  light: LIGHT_THEME,
}

function Root() {
  const mode = useUiPrefs((s) => s.theme)
  return (
    <ConfigProvider locale={zhCN} theme={THEMES[mode]}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </ConfigProvider>
  )
}

// 开发态不启用 StrictMode: 多数 effect (轮询/请求) 未做二次执行幂等
createRoot(document.getElementById('root')!).render(<Root />)
