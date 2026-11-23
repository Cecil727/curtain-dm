import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { isTauri } from '@tauri-apps/api/core'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { useLocation, useNavigate } from 'react-router'

import { dismissLlmSetupIssue, useLlmSetupStore } from '@/api/client'
import { ApiSetupGuide } from '@/components/api/api-setup-guide'
import { cn } from '@/lib/utils'
import { OPEN_API_SETUP_EVENT, VAULT_API_SETUP_PATH } from '@/routes'

import { useBackendStore } from '@/stores/backend'
import { selectBackendPhase } from '@/stores/backend-core'
import { useVaultStore } from '@/stores/vault'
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
  const [apiSetupDismissed, setApiSetupDismissed] = useState(false)
  const theme = useTheme()
  const dismissSplash = useCallback(() => { splashDismissed = true; setShowSplash(false) }, [])
  const dismissApiSetup = useCallback(() => {
    setApiSetupDismissed(true)
    dismissLlmSetupIssue()
  }, [])
  const showProfileAction = useCallback(() => {
    dismissSplash()
    dismissApiSetup()
  }, [dismissApiSetup, dismissSplash])
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const fixedWorkspaceLayout = pathname === '/play' || pathname === '/prepare'
  const startBackendPolling = useBackendStore((state) => state.start)
  const backendReady = useBackendStore((state) => selectBackendPhase(state.snapshot) === 'ready')
  const configPhase = useVaultStore((state) => state.configPhase)
  const refreshConfig = useVaultStore((state) => state.refreshConfig)
  const hasConfiguredApi = useVaultStore(({ mode, endpoints }) => (
    mode === 'global'
      ? endpoints.global?.hasApiKey === true
      : [endpoints.play, endpoints.prepare, endpoints.npc].some((endpoint) => endpoint?.hasApiKey === true)
  ))
  const apiSetupIssue = useLlmSetupStore((state) => state.issue)
  const showApiSetup = !showSplash && (apiSetupIssue !== null ||
    (backendReady && configPhase === 'ready' && !hasConfiguredApi && !apiSetupDismissed))

  useEffect(() => {
    applyTheme()
    startBackendPolling()
  }, [startBackendPolling])

  useEffect(() => {
    if (backendReady && configPhase === 'idle') void refreshConfig()
  }, [backendReady, configPhase, refreshConfig])

  useEffect(() => {
    if (!isTauri()) return
    const window = getCurrentWindow()
    let disposed = false
    let unlisten: (() => void) | undefined
    void window.listen(OPEN_API_SETUP_EVENT, () => {
      if (disposed) return
      dismissApiSetup()
      void navigate(VAULT_API_SETUP_PATH)
      void window.setFocus().catch(() => {})
    }).then((stop) => { if (disposed) stop(); else unlisten = stop }).catch(() => {})
    return () => { disposed = true; unlisten?.() }
  }, [dismissApiSetup, navigate])

  return (
    <>
      <div inert={showSplash || showApiSetup} className={cn("bg-background flex min-h-svh", fixedWorkspaceLayout && "h-svh overflow-hidden")}>
        <AppSidebar />
        <div className="flex min-h-0 min-w-0 flex-1 flex-col">
          <AppTopBar onTrayAction={showProfileAction} />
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
      {showApiSetup && <ApiSetupGuide issue={apiSetupIssue} onClose={dismissApiSetup} />}
    </>
  )
}
