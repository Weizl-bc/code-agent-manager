import { App as AntdApp, Layout, Menu, Tabs, Space, Typography } from 'antd'
import {
  AppstoreOutlined,
  BranchesOutlined,
  ConsoleSqlOutlined,
  ExperimentOutlined,
  ProfileOutlined,
  ProjectOutlined,
  PushpinOutlined,
  SettingOutlined,
  ToolOutlined,
} from '@ant-design/icons'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useLocation } from 'react-router-dom'

import InstanceDetail from '@/pages/instance-detail'
import InstanceList from '@/pages/instance-list'
import Projects from '@/pages/projects'
import RequirementDetail from '@/pages/requirement-detail'
import RequirementList from '@/pages/requirement-list'
import Settings from '@/pages/settings'
import SkillTestDetail from '@/pages/skill-test-detail'
import SkillTestList from '@/pages/skill-test-list'
import IterationDetail from '@/pages/iteration-detail'
import Skills from '@/pages/skills'
import {
  openHomeTab,
  openInstanceTab,
  openProjectsTab,
  openRequirementsTab,
  openRequirementTab,
  openSettingsTab,
  openSkillsTab,
  openSkillTestsTab,
  openSkillTestTab,
  openSkillIterationTab,
  useAppTabs,
} from '@/store/appTabs'
import type { AppTab } from '@/store/appTabs'
import { useUiPrefs } from '@/store/uiPrefs'

const { Sider, Content } = Layout

function renderPane(tab: AppTab) {
  if (tab.kind === 'settings') return <Settings />
  if (tab.kind === 'skills') return <Skills />
  if (tab.kind === 'projects') return <Projects />
  if (tab.kind === 'requirements') return <RequirementList />
  if (tab.kind === 'skillTests') return <SkillTestList />
  if (tab.kind === 'skillTest') {
    return <SkillTestDetail runId={tab.skillTestId ?? tab.key.slice(3)} />
  }
  if (tab.kind === 'skillIteration') {
    return <IterationDetail iterationId={tab.skillIterationId ?? tab.key.slice(3)} />
  }
  if (tab.kind === 'requirement') {
    return <RequirementDetail requirementId={tab.requirementId ?? tab.key.slice(4)} />
  }
  return tab.kind === 'home' ? (
    <InstanceList />
  ) : (
    <InstanceDetail instanceId={tab.instanceId ?? tab.key} />
  )
}

export default function App() {
  const location = useLocation()
  const tabs = useAppTabs((s) => s.tabs)
  const activeKey = useAppTabs((s) => s.activeKey)
  const closeTab = useAppTabs((s) => s.closeTab)
  const setActive = useAppTabs((s) => s.setActive)
  const themeMode = useUiPrefs((s) => s.theme)

  // 窄屏自动收起侧边栏为纯图标窄条, 避免内容区被挤占
  const [siderCollapsed, setSiderCollapsed] = useState(false)
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 900px)')
    const update = () => setSiderCollapsed(mq.matches)
    update()
    mq.addEventListener('change', update)
    return () => mq.removeEventListener('change', update)
  }, [])

  // 状态栏: 后端连通性 (10s 轮询 /health)
  const [healthy, setHealthy] = useState(true)
  useEffect(() => {
    let cancelled = false
    const ping = () =>
      fetch('/health')
        .then(r => { if (!cancelled) setHealthy(r.ok) })
        .catch(() => { if (!cancelled) setHealthy(false) })
    void ping()
    const timer = window.setInterval(ping, 10_000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [])

  // 首次挂载: 按地址栏深链打开对应标签 (技能库/设置页/实例详情), 否则打开首页
  useEffect(() => {
    if (location.pathname.startsWith('/skills')) {
      openSkillsTab()
      return
    }
    if (location.pathname.startsWith('/settings')) {
      openSettingsTab()
      return
    }
    if (location.pathname.startsWith('/projects')) {
      openProjectsTab()
      return
    }
    const siMatch = /^\/skill-tests\/iterations\/([^/]+)/.exec(location.pathname)
    if (siMatch) {
      openSkillIterationTab(siMatch[1])
      return
    }
    const stMatch = /^\/skill-tests\/([^/]+)/.exec(location.pathname)
    if (stMatch) {
      openSkillTestTab(stMatch[1])
      return
    }
    if (location.pathname.startsWith('/skill-tests')) {
      openSkillTestsTab()
      return
    }
    const reqMatch = /^\/requirements\/([^/]+)/.exec(location.pathname)
    if (reqMatch) {
      openRequirementTab(reqMatch[1])
      return
    }
    if (location.pathname.startsWith('/requirements')) {
      openRequirementsTab()
      return
    }
    const match = /^\/instances\/([^/]+)/.exec(location.pathname)
    if (match) {
      openInstanceTab(match[1])
    } else {
      openHomeTab()
    }
    // 仅初始化一次 (StrictMode 二次执行幂等; 本项目未配置 eslint)
  }, [])

  // 激活标签的 URL 同步到地址栏, 支持刷新/分享还原
  useEffect(() => {
    const active = tabs.find((t) => t.key === activeKey)
    if (active && active.url !== location.pathname) {
      window.history.replaceState(null, '', active.url)
    }
  }, [tabs, activeKey, location.pathname])

  const menuItems = useMemo(() => {
    const requirementsItem: { key: string; icon: ReactNode; label: string } = {
      key: 'requirements',
      icon: <ProfileOutlined />,
      label: '需求列表',
    }
    const homeItem: { key: string; icon: ReactNode; label: string } = {
      key: 'home',
      icon: <AppstoreOutlined />,
      label: '实例列表',
    }
    const projectsItem: { key: string; icon: ReactNode; label: string } = {
      key: 'projects',
      icon: <ProjectOutlined />,
      label: '项目配置',
    }
    const settingsItem: { key: string; icon: ReactNode; label: string } = {
      key: 'settings',
      icon: <SettingOutlined />,
      label: '系统设置',
    }
    const skillsItem: { key: string; icon: ReactNode; label: string } = {
      key: 'skills',
      icon: <ToolOutlined />,
      label: '技能库',
    }
    const skillTestsItem: { key: string; icon: ReactNode; label: string } = {
      key: 'skill-tests',
      icon: <ExperimentOutlined />,
      label: 'Skill 迭代',
    }
    const openedRequirements = tabs.filter((t) => t.kind === 'requirement')
    const openedInstances = tabs.filter((t) => t.kind === 'instance')
    const openedSkillTests = tabs.filter((t) => t.kind === 'skillTest')
    const openedIterations = tabs.filter((t) => t.kind === 'skillIteration')
    const groups = []
    if (openedRequirements.length > 0) {
      groups.push({
        key: 'opened-requirements',
        label: `已打开需求 (${openedRequirements.length})`,
        type: 'group' as const,
        children: openedRequirements.map((t) => ({ key: t.key, label: t.title })),
      })
    }
    if (openedInstances.length > 0) {
      groups.push({
        key: 'opened-instances',
        label: `已打开实例 (${openedInstances.length})`,
        type: 'group' as const,
        children: openedInstances.map((t) => ({ key: t.key, label: t.title })),
      })
    }
    if (openedSkillTests.length > 0) {
      groups.push({
        key: 'opened-skill-tests',
        label: `已打开测试 (${openedSkillTests.length})`,
        type: 'group' as const,
        children: openedSkillTests.map((t) => ({ key: t.key, label: t.title })),
      })
    }
    if (openedIterations.length > 0) {
      groups.push({
        key: 'opened-iterations',
        label: `已打开迭代 (${openedIterations.length})`,
        type: 'group' as const,
        children: openedIterations.map((t) => ({ key: t.key, label: t.title })),
      })
    }
    return [
      requirementsItem,
      homeItem,
      projectsItem,
      ...groups,
      skillsItem,
      skillTestsItem,
      settingsItem,
    ]
  }, [tabs])

  const tabItems = useMemo(
    () =>
      tabs.map((tab) => ({
        key: tab.key,
        closable: tab.closable,
        label: !tab.closable ? (
          <Space size={4}>
            <PushpinOutlined />
            {tab.title}
          </Space>
        ) : (
          tab.title
        ),
        children: renderPane(tab),
      })),
    [tabs],
  )

  return (
    <AntdApp>
      <Layout style={{ height: '100vh', overflow: 'hidden' }}>
        <Sider
          theme={themeMode}
          width={224}
          collapsedWidth={64}
          collapsed={siderCollapsed}
          collapsible
          trigger={null}
          className="app-sider"
        >
          <div className="app-brand">
            <span className="app-brand-mark">
              <ConsoleSqlOutlined />
            </span>
            <Typography.Text strong className="app-brand-name">
              Code Agent Manager
            </Typography.Text>
          </div>
          <Menu
            theme={themeMode}
            mode="inline"
            className="app-nav-menu"
            selectedKeys={activeKey ? [activeKey] : []}
            items={menuItems}
            onClick={({ key }) => {
              const target = tabs.find((t) => t.key === key)
              if (target) {
                setActive(key)
              } else if (key === 'home') {
                openHomeTab()
              } else if (key === 'requirements') {
                openRequirementsTab()
              } else if (key === 'projects') {
                openProjectsTab()
              } else if (key === 'settings') {
                openSettingsTab()
              } else if (key === 'skills') {
                openSkillsTab()
              } else if (key === 'skill-tests') {
                openSkillTestsTab()
              }
            }}
          />
        </Sider>
        <Layout>
          <Content className="app-content">
            {tabs.length === 0 ? null : (
              <Tabs
                type="editable-card"
                hideAdd
                size="small"
                className="app-shell-tabs"
                style={{ flex: 1, minHeight: 0 }}
                items={tabItems}
                activeKey={activeKey ?? undefined}
                // 切走的实例面板直接卸载: 释放 DOM 与轮询, 否则开得越多内存越涨。
                // 后台实例的待审批仍可从实例列表卡片 (pending_approvals) 看到。
                destroyOnHidden
                onChange={setActive}
                onEdit={(targetKey, action) => {
                  if (action === 'remove' && typeof targetKey === 'string') closeTab(targetKey)
                }}
              />
            )}
          </Content>
          <footer className="app-statusbar">
            <span className="seg"><BranchesOutlined /> local</span>
            <span className="seg"><span className={`sb-dot${healthy ? ' ok' : ' err'}`} /> {healthy ? 'backend connected' : 'backend offline'}</span>
            <span className="seg sb-grow">sync 5s</span>
            <span className="seg">UTF-8</span>
            <span className="seg">LF</span>
          </footer>
        </Layout>
      </Layout>
    </AntdApp>
  )
}