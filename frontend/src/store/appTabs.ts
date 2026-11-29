import { create } from 'zustand'

/** 顶部门户标签页: 需求/实例列表、技能库、系统设置为固定标签, 详情按需打开 */
export type TabKind =
  | 'home'
  | 'requirements'
  | 'projects'
  | 'skills'
  | 'settings'
  | 'instance'
  | 'requirement'
  | 'skillTests'
  | 'skillTest'
  | 'skillIteration'

export interface AppTab {
  /** 全局唯一: 固定标签用名字, 实例详情用 instance_id, 需求详情用 req:<id> */
  key: string
  kind: TabKind
  title: string
  /** 标签对应的地址, 同步到地址栏支持深链/刷新还原 */
  url: string
  instanceId?: string
  requirementId?: string
  skillTestId?: string
  skillIterationId?: string
  /** 固定标签不可关闭 */
  closable: boolean
}

const HOME_KEY = 'home'
const REQUIREMENTS_KEY = 'requirements'
const PROJECTS_KEY = 'projects'
const SKILLS_KEY = 'skills'
const SETTINGS_KEY = 'settings'
const SKILL_TESTS_KEY = 'skill-tests'

interface AppTabState {
  tabs: AppTab[]
  activeKey: string | null
  openTab: (tab: AppTab) => void
  closeTab: (key: string) => void
  setActive: (key: string) => void
}

/** 打开实例详情标签: 已开则激活, 未开则追加 */
export function openInstanceTab(instanceId: string, title?: string) {
  const id = (instanceId ?? '').trim()
  if (!id) return
  useAppTabs.getState().openTab({
    key: id,
    kind: 'instance',
    title: title?.trim() || id.slice(0, 8),
    url: `/instances/${id}`,
    instanceId: id,
    closable: true,
  })
}

/** 打开/激活「需求列表」固定标签 */
export function openRequirementsTab() {
  useAppTabs.getState().openTab({
    key: REQUIREMENTS_KEY,
    kind: 'requirements',
    title: '需求列表',
    url: '/requirements',
    closable: false,
  })
}

/** 打开需求详情标签: key 用 req:<id>, 避免与实例 id 冲突 */
export function openRequirementTab(requirementId: string, title?: string) {
  const id = (requirementId ?? '').trim()
  if (!id) return
  useAppTabs.getState().openTab({
    key: `req:${id}`,
    kind: 'requirement',
    title: title?.trim() || id.slice(0, 8),
    url: `/requirements/${id}`,
    requirementId: id,
    closable: true,
  })
}

export function closeRequirementTab(requirementId: string) {
  if (!requirementId) return
  useAppTabs.getState().closeTab(`req:${requirementId}`)
}

/** 打开/激活首页标签 */
export function openHomeTab() {
  useAppTabs.getState().openTab({
    key: HOME_KEY,
    kind: 'home',
    title: '实例列表',
    url: '/',
    closable: false,
  })
}

/** 打开/激活「项目配置」固定标签 */
export function openProjectsTab() {
  useAppTabs.getState().openTab({
    key: PROJECTS_KEY,
    kind: 'projects',
    title: '项目配置',
    url: '/projects',
    closable: false,
  })
}

/** 打开/激活技能库标签 (固定, 不可关闭) */
export function openSkillsTab() {
  useAppTabs.getState().openTab({
    key: SKILLS_KEY,
    kind: 'skills',
    title: '技能库',
    url: '/skills',
    closable: false,
  })
}

/** 打开/激活「Skill 迭代」固定标签 */
export function openSkillTestsTab() {
  useAppTabs.getState().openTab({
    key: SKILL_TESTS_KEY,
    kind: 'skillTests',
    title: 'Skill 迭代',
    url: '/skill-tests',
    closable: false,
  })
}

/** 打开 skill 测试详情标签: key 用 st:<id>, 避免与实例/需求 id 冲突 */
export function openSkillTestTab(runId: string, title?: string) {
  const id = (runId ?? '').trim()
  if (!id) return
  useAppTabs.getState().openTab({
    key: `st:${id}`,
    kind: 'skillTest',
    title: title?.trim() || id.slice(0, 8),
    url: `/skill-tests/${id}`,
    skillTestId: id,
    closable: true,
  })
}

/** 打开迭代任务详情标签: key 用 si:<id>, url 用 /skill-tests/iterations/<id> */
export function openSkillIterationTab(iterationId: string, title?: string) {
  const id = (iterationId ?? '').trim()
  if (!id) return
  useAppTabs.getState().openTab({
    key: `si:${id}`,
    kind: 'skillIteration',
    title: title?.trim() || id.slice(0, 8),
    url: `/skill-tests/iterations/${id}`,
    skillIterationId: id,
    closable: true,
  })
}

/** 打开/激活系统设置标签 (固定, 不可关闭) */
export function openSettingsTab() {
  useAppTabs.getState().openTab({
    key: SETTINGS_KEY,
    kind: 'settings',
    title: '系统设置',
    url: '/settings',
    closable: false,
  })
}

/** 关闭某实例对应的标签 (接活: 选中右侧邻居) */
export function closeInstanceTab(instanceId: string) {
  if (!instanceId) return
  useAppTabs.getState().closeTab(instanceId)
}

export function isHomeKey(key: string) {
  return key === HOME_KEY
}

export function isPinnedKey(key: string) {
  return (
    key === HOME_KEY ||
    key === REQUIREMENTS_KEY ||
    key === PROJECTS_KEY ||
    key === SKILLS_KEY ||
    key === SETTINGS_KEY ||
    key === SKILL_TESTS_KEY
  )
}

export const useAppTabs = create<AppTabState>((set, get) => ({
  tabs: [],
  activeKey: null,

  openTab(tab) {
    const { tabs } = get()
    if (tabs.some((t) => t.key === tab.key)) {
      set({ activeKey: tab.key })
      return
    }
    set({ tabs: [...tabs, tab], activeKey: tab.key })
  },

  closeTab(key) {
    if (isPinnedKey(key)) return // 固定标签不可关闭
    const { tabs, activeKey } = get()
    const index = tabs.findIndex((t) => t.key === key)
    if (index < 0) return
    const closing = tabs[index]
    const next = tabs.filter((t) => t.key !== key)
    let active = activeKey
    if (active === key) {
      // 需求详情优先回到需求列表, skill 测试详情回到测试列表, 其余回到实例列表; 缺席时退回邻居
      const preferredKind =
        closing.kind === 'requirement'
          ? 'requirements'
          : closing.kind === 'skillTest' || closing.kind === 'skillIteration'
            ? 'skillTests'
            : 'home'
      const preferred = next.find((t) => t.kind === preferredKind)
      if (preferred) {
        active = preferred.key
      } else {
        const neighbor = tabs[index + 1] ?? tabs[index - 1]
        active = neighbor ? neighbor.key : null
      }
    }
    set({ tabs: next, activeKey: active })
  },

  setActive(key) {
    if (get().tabs.some((t) => t.key === key)) set({ activeKey: key })
  },
}))