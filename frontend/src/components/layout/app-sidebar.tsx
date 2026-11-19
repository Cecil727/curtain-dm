import { CurtainIcon } from '@/components/ui/curtain-icon'
import { NavLink } from 'react-router'

import { cn } from '@/lib/utils'
import { NAV_ITEMS } from '@/routes'

/**
 * 侧边栏导航：条目来自路由表的 `NAV_ITEMS`（单一来源，避免导航与路由表漂移）。
 *
 * 当前路由高亮由 `NavLink` 的 `isActive` 驱动（同时自动写入 `aria-current`），
 * 不手写 `useLocation` 比较——路由级懒加载切换时也不会闪。
 */
const navigationArt = {
  '/play': 'nav-play', '/prepare': 'nav-prepare', '/vault': 'nav-vault', '/settings': 'nav-settings',
} as const

export function AppSidebar() {
  return (
    <aside className="art-sidebar bg-sidebar text-sidebar-foreground sticky top-0 flex h-svh w-56 shrink-0 flex-col gap-2 self-start overflow-y-auto border-r px-3 py-4">
      <div className="flex items-center gap-2 px-2" aria-label="帷幕品牌">
        <span className="art-logo shrink-0" aria-hidden="true" />
        <span className="font-heading text-base font-semibold">帷幕 Curtain</span>
      </div>
      <p className="text-muted-foreground px-2 text-xs font-medium tracking-wide">主导航</p>
      <nav className="flex flex-col gap-1" aria-label="主导航">
        {NAV_ITEMS.map((item) => (
          <NavLink
            key={item.path}
            to={item.path}
            className={({ isActive }) =>
              cn(
                'flex items-center gap-2 rounded-lg px-2.5 py-2 text-sm font-medium transition-colors',
                isActive
                  ? 'bg-sidebar-accent text-sidebar-accent-foreground'
                  : 'text-muted-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground',
              )
            }
          >
            <CurtainIcon name={navigationArt[item.path]} fallback={item.icon} className="size-4" />
            {item.label}
          </NavLink>
        ))}
      </nav>
    </aside>
  )
}
