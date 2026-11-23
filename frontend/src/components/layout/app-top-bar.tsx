import { ProfileSelector } from '@/components/profile/profile-selector'

import { BackendStatusBadge } from './backend-status-badge'

/** 顶栏：档案选择器（左上角）+ 应用名 + 后端状态徽标。 */
export function AppTopBar({ onTrayAction }: { onTrayAction: () => void }) {
  return (
    <header className="bg-background/85 sticky top-0 z-10 flex h-14 shrink-0 items-center justify-between gap-4 border-b px-6 backdrop-blur">
      <div className="flex min-w-0 items-center gap-3">
        <ProfileSelector onTrayAction={onTrayAction} />
        <div className="hidden items-baseline gap-2 sm:flex">
          <span className="font-heading text-lg font-semibold">《帷幕》</span>
          <span className="text-muted-foreground text-xs">Curtain · 跑团 DM 辅助台</span>
        </div>
      </div>
      <BackendStatusBadge />
    </header>
  )
}
