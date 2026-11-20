import { useEffect, useRef } from 'react'

import { mountCurtainSplash } from '@/assets/ui/curtain-splash.mjs'
import type { Theme } from '@/lib/theme'
import { useBackendStore } from '@/stores/backend'
import { selectBackendPhase } from '@/stores/backend-core'

export function SplashOverlay({ theme, onDismiss }: { theme: Theme; onDismiss: () => void }) {
  const host = useRef<HTMLDivElement>(null)
  const skip = useRef<() => void>(() => {})

  useEffect(() => {
    const element = host.current
    if (!element) return
    let scene: ReturnType<typeof mountCurtainSplash>
    try {
      scene = mountCurtainSplash(element)
    } catch {
      const timer = window.setTimeout(onDismiss, 0)
      return () => window.clearTimeout(timer)
    }
    // Font failure falls back to the system font; it must not block startup.
    void scene.ready.catch(() => {})
    const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
    const timing = scene.timings[theme]
    const start = performance.now()
    let frame = 0
    let pose = 0
    let waitMs: number | null = null
    let exit: { start: number; duration: number; skipped: boolean; backendReady: boolean } | null = null

    const requestSkip = () => {
      if (!exit) exit = { start: performance.now(), duration: scene.timings.skipMs, skipped: true, backendReady: false }
    }
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        requestSkip()
      }
    }
    skip.current = requestSkip
    window.addEventListener('keydown', keydown)

    const draw = (now: number) => {
      const elapsed = now - start
      const reducedMotion = motion.matches
      if (!exit) {
        pose = reducedMotion ? timing.revealMs : Math.min(elapsed, timing.revealMs)
        if (pose >= timing.revealMs) {
          const phase = selectBackendPhase(useBackendStore.getState().snapshot)
          if (phase !== 'connecting') {
            exit = {
              start: now,
              duration: reducedMotion ? scene.timings.skipMs : timing.dissolveMs,
              skipped: false,
              backendReady: phase === 'ready',
            }
          } else {
            waitMs = Math.max(0, elapsed - (reducedMotion ? 0 : timing.revealMs))
          }
        }
      }
      const progress = exit ? Math.min(1, (now - exit.start) / exit.duration) : 0
      scene.draw(pose, {
        theme, reducedMotion, waitMs, exitProgress: progress, skipped: exit?.skipped, backendReady: exit?.backendReady,
      })
      if (progress >= 1) onDismiss()
      else frame = requestAnimationFrame(draw)
    }
    scene.draw(motion.matches ? timing.revealMs : 0, { theme, reducedMotion: motion.matches })
    frame = requestAnimationFrame(draw)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('keydown', keydown)
      skip.current = () => {}
      scene.dispose()
    }
  }, [onDismiss, theme])

  return (
    <div ref={host} data-testid="curtain-splash" className="fixed inset-0 z-[100]" onPointerDown={() => skip.current()}>
      <button type="button" className="sr-only focus:not-sr-only focus:absolute focus:right-4 focus:top-4 focus:z-10 focus:rounded focus:bg-background focus:p-2" onClick={() => skip.current()}>
        跳过开屏
      </button>
    </div>
  )
}
