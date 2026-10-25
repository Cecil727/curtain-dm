import { useEffect } from 'react'
import type { ReactNode } from 'react'

import { useBackendStore } from '@/stores/backend'
import { applyTheme } from '@/lib/theme'

import { AppSidebar } from './app-sidebar'
import { AppTopBar } from './app-top-bar'

/** 全局布局壳的 props。 */
export interface AppShellProps {
  /** 当前路由的页面内容（App.tsx 里包在 Suspense 内传入）。 */
  children: ReactNode
}

/**
 * 全局布局壳：左侧导航 + 顶栏（应用名 + 后端状态徽标）+ 内容区。
 *
 * **全局唯一 health 轮询的启动点**：整个应用只有这里触发 `start()`。
 * store 侧 `start()` 幂等、poller 侧还有 in-flight 守卫，因此 StrictMode 双挂载
 * （effect → cleanup → effect）只会跑一轮轮询；组件卸载不打断轮询（轮询归属 store）。
 */
export function AppShell({ children }: AppShellProps) {
  const startBackendPolling = useBackendStore((state) => state.start)

  useEffect(() => {
    applyTheme()
    startBackendPolling()
  }, [startBackendPolling])

  return (
    <div className="bg-background flex min-h-svh">
      <AppSidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <AppTopBar />
        <main className="min-w-0 flex-1 px-6 py-6">{children}</main>
      </div>
    </div>
  )
}
