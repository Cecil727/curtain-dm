import type { LucideIcon } from 'lucide-react'

import { useTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'

const images = import.meta.glob<string>('/src/assets/ui/icons/icon-*.svg', {
  eager: true, query: '?url&no-inline', import: 'default',
})
export type CurtainIconName = 'nav-play' | 'nav-prepare' | 'nav-vault' | 'nav-settings'
  | 'search' | 'upload' | 'npc-avatar' | 'omni-eye' | 'voice-tts' | 'combat-cast'

export function CurtainIcon({ name, fallback: Fallback, className }: {
  name: CurtainIconName
  fallback: LucideIcon
  className?: string
}) {
  const theme = useTheme()
  const src = images['/src/assets/ui/icons/icon-' + name + '.svg']
  return theme === 'classical' && src
    ? <img src={src} alt="" aria-hidden="true" draggable={false} className={cn('curtain-icon size-4 shrink-0 pointer-events-none', className)} />
    : <Fallback aria-hidden="true" className={className} />
}
