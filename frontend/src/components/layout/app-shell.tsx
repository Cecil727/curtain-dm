import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useLocation } from 'react-router'

import { cn } from '@/lib/utils'

import { useBackendStore } from '@/stores/backend'
import { applyTheme, useTheme } from '@/lib/theme'

import { AppSidebar } from './app-sidebar'
import { AppTopBar } from './app-top-bar'
import { SplashOverlay } from './splash-overlay'

const pageBackdrops: Readonly<Partial<Record<string, string>>> = {
  '/play': 'art-bg-play',
  '/prepare': 'art-bg-prepare',
  '/vault': 'art-bg-vault',
  '/settings': 'art-bg-settings',
}

let splashDismissed = false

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
  const [showSplash, setShowSplash] = useState(!splashDismissed)
  const theme = useTheme()
  const dismissSplash = useCallback(() => { splashDismissed = true; setShowSplash(false) }, [])
  const { pathname } = useLocation()
  const fixedWorkspaceLayout = pathname === '/play' || pathname === '/prepare'
  const startBackendPolling = useBackendStore((state) => state.start)

  useEffect(() => {
    applyTheme()
    startBackendPolling()
  }, [startBackendPolling])

  return (
    <>
      <div inert={showSplash} className={cn("bg-background flex min-h-svh", fixedWorkspaceLayout && "h-svh overflow-hidden")}>
        <AppSidebar />
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <AppTopBar />
          <main className={cn(
            "min-w-0 flex-1 px-6 py-6",
            pageBackdrops[pathname] && "art-backdrop",
            pageBackdrops[pathname],
            fixedWorkspaceLayout && "flex min-h-0 flex-col overflow-hidden",
          )}>
            {children}
          </main>
        </div>
      </div>
      {showSplash && <SplashOverlay theme={theme} onDismiss={dismissSplash} />}
    </>
  )
}
