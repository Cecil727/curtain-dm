import { useEffect } from 'react'

import { AudioPanel } from '@/components/audio/audio-panel'
import { ConsolePanel } from '@/components/console/console-panel'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'
import { useConsoleStore } from '@/stores/console'
import { useProfilesStore } from '@/stores/profiles'

/** 开团页：D4R3 只装总控台区块；音频 / NPC / 战斗面板留扩展位。 */
export default function PlayPage() {
  const backendSnapshot = useBackendStore((state) => state.snapshot)
  const backendPhase = selectBackendPhase(backendSnapshot)
  const backendReady = backendPhase === 'ready'
  const activeProfile = useProfilesStore((state) => state.activeProfile)
  const epoch = useProfilesStore((state) => state.epoch)
  const ensureProfile = useConsoleStore((state) => state.ensureProfile)

  useEffect(() => {
    if (backendReady) {
      ensureProfile(activeProfile, epoch)
    }
  }, [backendReady, activeProfile, epoch, ensureProfile])

  return (
    <section className="art-page art-bg-play mx-auto flex w-full max-w-7xl flex-col gap-4">
      <header className="flex flex-col gap-1">
        <h1 className="font-heading text-xl font-semibold">开团</h1>
        <p className="text-muted-foreground text-sm">
          DM 驾驶舱：使用总控台查规则与辅助叙事，通过音频区检索配乐。
        </p>
      </header>

      {backendReady ? null : (
        <div className="border-border bg-muted/40 text-muted-foreground rounded-xl border px-4 py-3 text-sm">
          后端未就绪（{BACKEND_PHASE_LABEL[backendPhase]}），总控台暂不可用。
        </div>
      )}

      <div className="grid min-h-0 gap-4 xl:grid-cols-(--play-columns)">
        <ConsolePanel disabled={!backendReady} profileMissing={backendReady && activeProfile === null} />

        <aside data-testid="play-module-panels" className="hidden xl:flex xl:flex-col xl:gap-4" aria-label="模块面板扩展位">
          <AudioPanel disabled={!backendReady} />
          {(['NPC 控制台', '战斗辅助'] as const).map((title) => (
            <Card key={title} size="sm" className="opacity-65">
              <CardHeader>
                <CardTitle>{title}</CardTitle>
                <CardDescription>后续排期接入</CardDescription>
              </CardHeader>
              <CardContent className="text-muted-foreground text-xs">
                布局扩展位已预留，本轮不实装交互。
              </CardContent>
            </Card>
          ))}
        </aside>
      </div>
    </section>
  )
}