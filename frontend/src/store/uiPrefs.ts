import { create } from 'zustand'

export type ThemeMode = 'dark' | 'light'

const STORAGE_KEY = 'cam.ui-prefs.v1'

interface PersistedPrefs {
  theme: ThemeMode
  commandMode: boolean
}

/** 读取浏览器本地偏好; 数据损坏或不可用 (隐私模式) 时回退到默认值 */
function readPersisted(): PersistedPrefs {
  const fallback: PersistedPrefs = { theme: 'dark', commandMode: true }
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (!raw) return fallback
    const parsed = JSON.parse(raw) as Partial<PersistedPrefs>
    return {
      theme: parsed.theme === 'light' ? 'light' : 'dark',
      commandMode: parsed.commandMode !== false,
    }
  } catch {
    return fallback
  }
}

/** 把偏好挂到 <html> 上, index.css 通过 [data-theme] / [data-command] 选择器生效 */
function applyToDocument(theme: ThemeMode, commandMode: boolean) {
  const root = document.documentElement
  root.dataset.theme = theme
  root.dataset.command = commandMode ? 'on' : 'off'
}

interface UiPrefsState extends PersistedPrefs {
  setTheme: (theme: ThemeMode) => void
  setCommandMode: (on: boolean) => void
}

const initial = readPersisted()
applyToDocument(initial.theme, initial.commandMode)

const persist = (prefs: PersistedPrefs) => {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs))
  } catch {
    /* 写不进去只影响下次打开的默认值, 本次会话仍生效 */
  }
}

export const useUiPrefs = create<UiPrefsState>()((set, get) => ({
  ...initial,
  setTheme: (theme) => {
    set({ theme })
    applyToDocument(theme, get().commandMode)
    persist({ theme, commandMode: get().commandMode })
  },
  setCommandMode: (commandMode) => {
    set({ commandMode })
    applyToDocument(get().theme, commandMode)
    persist({ theme: get().theme, commandMode })
  },
}))
