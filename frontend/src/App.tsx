/**
 * 应用装配根：HashRouter（路由基座）→ AppShell（全局布局）→ Suspense（懒加载占位）→ 路由表。
 *
 * R3 → R4 迁移说明：R3 的 App.tsx 是**单页 health 轮询状态机**
 * （connecting / ready / timeout，见 commit 705607d）；R4 把该状态机整体搬进
 * `stores/backend-core.ts`（纯逻辑） + `stores/backend.ts`（Zustand 壳），变成
 * **全局唯一**的 health 轮询，页面与顶栏徽标只消费 store 三态。
 *
 * 竞态语义与 R3 完全一致（T-014~T-019 不回归）：
 * - 首帧一律 connecting（没有「一次性失败」态，冷启动的 ECONNREFUSED/代理 500 被吸收）；
 * - 参数不变：500ms 起步 ×1.5 退避、封顶 2s、总时限 30s、单次 fetch 超时 3s；
 * - 旧轮次结果绝不覆盖新轮次（轮次号守卫）；aborted 不构成失败态。
 * 差异只在「归属」：轮询从组件生命周期搬到 store，组件卸载不再中断轮询。
 */

import { Suspense } from 'react'
import { HashRouter, useLocation } from 'react-router'

import { dismissLlmSetupIssue, useLlmSetupStore } from '@/api/client'
import { ApiSetupGuide } from '@/components/api/api-setup-guide'
import { AppShell } from '@/components/layout/app-shell'
import { PageFallback } from '@/components/layout/page-fallback'
import { AppRoutes } from '@/routes'
import { ArchiveCloseGuard } from '@/components/npc/archive-close-guard'

/** 仅 NPC 窗口路由脱离全局布局；现有四页、根跳转与 404 仍使用 AppShell。 */
function AppLayout() {
  const { pathname } = useLocation()
  const issue = useLlmSetupStore((state) => state.issue)
  const content = <Suspense fallback={<PageFallback />}><AppRoutes /></Suspense>
  return pathname === '/npc-window' ? (
    <>
      <div inert={issue !== null}>{content}</div>
      {issue && <ApiSetupGuide issue={issue} onClose={dismissLlmSetupIssue} />}
    </>
  ) : <AppShell><ArchiveCloseGuard />{content}</AppShell>
}

function App() {
  return (
    <HashRouter>
      <AppLayout />
    </HashRouter>
  )
}

export default App
