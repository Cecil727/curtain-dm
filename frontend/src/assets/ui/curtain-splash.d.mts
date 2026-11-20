type Theme = 'classical' | 'modern'
export function mountCurtainSplash(host: HTMLElement): {
  draw(timeMs: number, options?: {
    theme?: Theme
    reducedMotion?: boolean
    waitMs?: number | null
    exitProgress?: number
    skipped?: boolean
    backendReady?: boolean
  }): void
  timings: {
    classical: { revealMs: number; dissolveMs: number; titleSettledMs: number; holdMs: number }
    modern: { revealMs: number; dissolveMs: number }
    skipMs: number
  }
  ready: Promise<void>
  dispose(): void
}
