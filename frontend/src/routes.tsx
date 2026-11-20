/**
 * 路由表（React Router 7 · library mode）。
 *
 * **基座：HashRouter**（在 App.tsx 装配）。理由：Tauri 生产态页面由自定义资产协议提供，
 * 没有 history fallback 服务器，`/play` 这类深路径在直接加载/刷新时会被当成不存在的资源
 * （404）；纯前端路由（`#/play`）才能让 Tauri 生产态与浏览器 dev 行为完全一致。
 * 代价是 URL 带 `#`、无法做 SSR 与优雅 URL——桌面应用不需要这些。
 *
 * 懒加载：6 个页面全部 `React.lazy(() => import('@/pages/<name>'))`，统一由 App.tsx 的
 * `<Suspense fallback={<PageFallback />}>` 承接（vite build 会为每页产出独立 chunk）。
 *
 * 单一来源：`NAV_ITEMS` 同时供侧边栏渲染与冒烟脚本校验，避免导航指向不存在的路由。
 */

import { lazy } from 'react'
import { Dices, Library, ScrollText, Settings } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { Navigate, Route, Routes } from 'react-router'

/** 各页面 chunk（懒加载；页面模块默认导出组件）。 */
const PlayPage = lazy(() => import('@/pages/play'))
const PreparePage = lazy(() => import('@/pages/prepare'))
const VaultPage = lazy(() => import('@/pages/vault'))
const SettingsPage = lazy(() => import('@/pages/settings'))
const AboutPage = lazy(() => import('@/pages/about'))
const NotFoundPage = lazy(() => import('@/pages/not-found'))
const NpcWindowPage = lazy(() => import('@/pages/npc-window'))

/** 首页落点：`/` 重定向到这里（开团是主场景）。 */
export const HOME_PATH = '/play'
export const VAULT_API_SECTION_ID = 'api-management'
export const VAULT_API_SETUP_PATH = `/vault#${VAULT_API_SECTION_ID}`
export const OPEN_API_SETUP_EVENT = 'curtain:open-api-setup'

/** 侧边栏导航条目（icon 用 lucide-react）。 */
export interface NavItem {
  readonly path: string
  readonly label: string
  readonly icon: LucideIcon
}

export const NAV_ITEMS = [
  { path: '/play', label: '开团', icon: Dices },
  { path: '/prepare', label: '备团', icon: ScrollText },
  { path: '/vault', label: '仓库管理', icon: Library },
  { path: '/settings', label: '设置', icon: Settings },
] as const satisfies readonly NavItem[]

/**
 * 路由表本体（由 App.tsx 外包 Suspense；仅 NPC 窗口不使用 AppShell）。
 *
 * @returns `<Routes>` 元素：`/` 重定向 + 4 个业务页 + NPC 窗口 + `*` 404 兜底
 */
export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to={HOME_PATH} replace />} />
      <Route path="/play" element={<PlayPage />} />
      <Route path="/prepare" element={<PreparePage />} />
      <Route path="/vault" element={<VaultPage />} />
      <Route path="/settings" element={<SettingsPage />} />
      <Route path="/about" element={<AboutPage />} />
      <Route path="/npc-window" element={<NpcWindowPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  )
}
