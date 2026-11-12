import { Monitor } from 'lucide-react'
import { CurtainIcon } from '@/components/ui/curtain-icon'
import { useEffect } from 'react'

import { AudioPanel } from '@/components/audio/audio-panel'
import { ConsolePanel } from '@/components/console/console-panel'
import { NpcConsolePanel } from '@/components/npc/npc-console-panel'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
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
    <section className="art-page min-h-0 flex-1">
      <header className="flex shrink-0 flex-col gap-1">
        <h1 className="font-heading text-xl font-semibold">开团</h1>
        <p className="text-muted-foreground text-sm">
          DM 驾驶舱：使用总控台查规则与辅助叙事，通过音频区检索配乐。
        </p>
      </header>

      {backendReady ? null : (
        <div className="border-border bg-muted/40 text-muted-foreground shrink-0 rounded-xl border px-4 py-3 text-sm">
          后端未就绪（{BACKEND_PHASE_LABEL[backendPhase]}），总控台暂不可用。
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-rows-1 gap-4 xl:grid-cols-(--play-columns)">
        <ConsolePanel disabled={!backendReady} profileMissing={backendReady && activeProfile === null} />

        <aside data-testid="play-module-panels" className="hidden min-h-0 overflow-y-auto overscroll-contain *:shrink-0 xl:flex xl:flex-col xl:gap-4" aria-label="模块面板扩展位">
          <AudioPanel disabled={!backendReady} />
          <NpcConsolePanel key={String(activeProfile) + ':' + String(epoch)}
            disabled={!backendReady} profileMissing={activeProfile === null} />
          <Card size="sm" className="opacity-65" data-testid="play-combat-panel" aria-label="战斗辅助">
            <CardHeader>
              <CardTitle className="flex items-center gap-2"><CurtainIcon name="combat-cast" fallback={Monitor} />战斗辅助</CardTitle>
              <CardDescription>已移入 backlog，v0.1.0 后评估</CardDescription>
            </CardHeader>
            <CardContent className="text-muted-foreground text-xs">
              布局扩展位已预留。
            </CardContent>
          </Card>
        </aside>
      </div>
    </section>
  )
}