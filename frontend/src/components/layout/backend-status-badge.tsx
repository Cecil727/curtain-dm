import { CircleCheck, LoaderCircle, TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { useBackendStore } from '@/stores/backend'
import {
  BACKEND_PHASE_LABEL,
  POLL_TIMEOUT_MS,
  selectBackendPhase,
  selectHealth,
  selectLastError,
} from '@/stores/backend-core'
import type { BackendPhase } from '@/stores/backend-core'

/** 三态配色：connecting 中性 / ready 绿 / timeout 红。 */
const PHASE_CLASS: Readonly<Record<BackendPhase, string>> = {
  connecting: 'bg-muted text-muted-foreground ring-border',
  ready: 'bg-emerald-500/10 text-emerald-700 ring-emerald-600/30 dark:text-emerald-300',
  timeout: 'bg-destructive/10 text-destructive ring-destructive/30',
}

/**
 * 后端状态徽标：**只消费 store 三态**，自身不发起任何请求。
 *
 * - `connecting` → 「连接中…」（首帧与退避重试期；绝不显示为失败）
 * - `ready`      → 「后端就绪」+ 契约里的 version
 * - `timeout`    → 「后端未响应」+ 重试按钮（`store.retry()` 中断并重开一轮）
 */
export function BackendStatusBadge() {
  const snapshot = useBackendStore((state) => state.snapshot)
  const retry = useBackendStore((state) => state.retry)

  const phase = selectBackendPhase(snapshot)
  const health = selectHealth(snapshot)
  const lastError = selectLastError(snapshot)

  const icon: ReactNode =
    phase === 'connecting' ? (
      <LoaderCircle className="size-3.5 animate-spin" aria-hidden="true" />
    ) : phase === 'ready' ? (
      <CircleCheck className="size-3.5" aria-hidden="true" />
    ) : (
      <TriangleAlert className="size-3.5" aria-hidden="true" />
    )

  const title =
    phase === 'timeout' && lastError !== null
      ? `${lastError.code}：${lastError.message}`
      : phase === 'connecting'
        ? `已尝试 ${snapshot.attempts} 次（最长等待 ${POLL_TIMEOUT_MS / 1000}s）`
        : health !== null
          ? `${health.service} ${health.version} 已连通`
          : undefined

  return (
    <div className="flex items-center gap-2">
      <span
        data-phase={phase}
        title={title}
        className={cn(
          'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ring-1 ring-inset',
          PHASE_CLASS[phase],
        )}
      >
        {icon}
        {BACKEND_PHASE_LABEL[phase]}
        {health !== null ? (
          <span className="text-muted-foreground font-normal">v{health.version}</span>
        ) : null}
      </span>

      {phase === 'timeout' ? (
        <>
          {lastError !== null ? (
            <span
              className="text-muted-foreground hidden text-xs lg:inline"
              title={lastError.message}
            >
              {lastError.code}
            </span>
          ) : null}
          <Button variant="outline" size="xs" onClick={retry}>
            重试
          </Button>
        </>
      ) : null}
    </div>
  )
}
