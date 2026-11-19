import { useEffect } from 'react'

import { AudioPanel } from '@/components/audio/audio-panel'
import { ConsolePanel } from '@/components/console/console-panel'
import { NpcConsolePanel } from '@/components/npc/npc-console-panel'
import { Card, CardHeader, CardTitle } from '@/components/ui/card'
import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'
import { useConsoleStore } from '@/stores/console'
import { useProfilesStore } from '@/stores/profiles'
import { usePrepareStore } from '@/stores/prepare'

/** 开团页：总控台、音频与 NPC 入口；战斗卡保留布局扩展位。 */
export default function PlayPage() {
  const backendSnapshot = useBackendStore((state) => state.snapshot)
  const backendPhase = selectBackendPhase(backendSnapshot)
  const backendReady = backendPhase === 'ready'
  const activeProfile = useProfilesStore((state) => state.activeProfile)
  const epoch = useProfilesStore((state) => state.epoch)
  const ensureProfile = useConsoleStore((state) => state.ensureProfile)

  const ensurePrepareProfile = usePrepareStore((state) => state.ensureProfile)
  const refreshNpcRoster = usePrepareStore((state) => state.refreshNpcRoster)

  useEffect(() => {
    if (backendReady) {
      ensureProfile(activeProfile, epoch)
    }
  }, [backendReady, activeProfile, epoch, ensureProfile])

  useEffect(() => {
    if (backendReady) {
      // 新作用域由 ensureProfile 自动读取 roster；同作用域进入开团页时再刷新一次。
      ensurePrepareProfile(activeProfile, epoch)
      if (activeProfile !== null && usePrepareStore.getState().npcRosterPhase !== 'loading') {
        void refreshNpcRoster()
      }
    }
  }, [backendReady, activeProfile, epoch, ensurePrepareProfile, refreshNpcRoster])

  return (
    <section className="art-page play-page min-h-0 flex-1">
      <header className="shrink-0">
        <h1 className="font-heading text-xl font-semibold">开团</h1>
      </header>

      {backendReady ? null : (
        <div className="border-border bg-muted/40 text-muted-foreground shrink-0 rounded-xl border px-4 py-3 text-sm">
          后端未就绪（{BACKEND_PHASE_LABEL[backendPhase]}），总控台暂不可用。
        </div>
      )}

      <div className="play-grid grid min-h-0 flex-1 grid-rows-1 gap-4 lg:grid-cols-(--play-columns)">
        <ConsolePanel disabled={!backendReady} profileMissing={backendReady && activeProfile === null} />

        <aside data-testid="play-module-panels" className="play-tools hidden min-h-0 overflow-y-auto overscroll-contain *:shrink-0 lg:flex lg:flex-col lg:gap-4" aria-label="模块面板扩展位">
          <AudioPanel disabled={!backendReady} />
          <NpcConsolePanel key={String(activeProfile) + ':' + String(epoch)}
            disabled={!backendReady} profileMissing={activeProfile === null} />
          <Card size="sm" data-testid="play-combat-panel" aria-label="战斗辅助">
            <CardHeader>
              <div className="flex items-center justify-between gap-2">
                <CardTitle role="heading" aria-level={2}>战斗辅助</CardTitle>
                <span className="text-muted-foreground text-xs">待开放</span>
              </div>
            </CardHeader>
          </Card>
        </aside>
      </div>
    </section>
  )
}
