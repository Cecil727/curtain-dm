import { ImageOff } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

type Illustration = 'npc-library' | 'candidates' | 'retrieval' | 'preset-library'
const illustrations: Record<Illustration, string> = {
  'npc-library': 'art-empty-npc-library',
  candidates: 'art-empty-candidates',
  retrieval: 'art-empty-retrieval',
  'preset-library': 'art-empty-preset-library',
}

/** 插画为装饰；modern 通过令牌回落到既有 lucide 图标。 */
export function EmptyState({ illustration, children, hint }: {
  illustration?: Illustration
  children: ReactNode
  hint?: ReactNode
}) {
  return (
    <div role="status" data-testid="empty-state" className={cn(
      'text-muted-foreground flex flex-col items-center gap-3 p-4 text-center text-sm',
      illustration && 'art-empty-state',
    )}>
      {illustration ? <>
        <div aria-hidden="true" className={cn('art-empty', illustrations[illustration])} />
        <ImageOff aria-hidden="true" className="art-empty-fallback size-8" />
      </> : null}
      <p className="relative">{children}</p>
      {hint ? <div className="relative text-xs">{hint}</div> : null}
    </div>
  )
}