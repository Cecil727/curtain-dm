import { BackendStatusBadge } from './backend-status-badge'

/** 顶栏：应用名《帷幕》 + 后端状态徽标（三态消费见 backend-status-badge.tsx）。 */
export function AppTopBar() {
  return (
    <header className="bg-background/85 sticky top-0 z-10 flex h-14 shrink-0 items-center justify-between gap-4 border-b px-6 backdrop-blur">
      <div className="flex items-baseline gap-2">
        <span className="font-heading text-lg font-semibold">《帷幕》</span>
        <span className="text-muted-foreground text-xs">Curtain · 跑团 DM 辅助台</span>
      </div>
      <BackendStatusBadge />
    </header>
  )
}
