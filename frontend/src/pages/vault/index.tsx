import { useEffect } from 'react'

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'
import { useProfilesStore } from '@/stores/profiles'
import { useVaultStore } from '@/stores/vault'

import { ApiManagementSection } from './api-management-section'
import { CorpusSection } from './corpus-section'
import { RetrievalSection } from './retrieval-section'

/** 仓库管理页（D4R4）：全局知识库只读 → API 管理 → 检索调试区。 */
export default function VaultPage() {
  const backendSnapshot = useBackendStore((state) => state.snapshot)
  const backendPhase = selectBackendPhase(backendSnapshot)
  const backendReady = backendPhase === 'ready'
  const activeProfile = useProfilesStore((state) => state.activeProfile)
  const epoch = useProfilesStore((state) => state.epoch)

  const corpusPhase = useVaultStore((state) => state.corpusPhase)
  const configPhase = useVaultStore((state) => state.configPhase)
  const hydrate = useVaultStore((state) => state.hydrate)

  const resetRetrieval = useVaultStore((state) => state.resetRetrieval)

  useEffect(() => {
    if (backendReady && corpusPhase === 'idle' && configPhase === 'idle') {
      void hydrate()
    }
  }, [backendReady, corpusPhase, configPhase, hydrate])

  useEffect(() => {
    resetRetrieval()
  }, [epoch, resetRetrieval])

  return (
    <section className="mx-auto flex w-full max-w-5xl flex-col gap-4">
      <header className="flex flex-col gap-1">
        <h1 className="font-heading text-xl font-semibold">仓库管理</h1>
        <p className="text-muted-foreground text-sm">
          全局知识库只读信息、API 双模式配置与检索调试；全局预设 NPC 库留 Day 6。
        </p>
      </header>

      {backendReady ? null : (
        <div className="border-border bg-muted/40 text-muted-foreground rounded-xl border px-4 py-3 text-sm">
          后端未就绪（{BACKEND_PHASE_LABEL[backendPhase]}），仓库管理暂不可用。
        </div>
      )}

      <CorpusSection disabled={!backendReady} />
      <ApiManagementSection disabled={!backendReady} />
      <RetrievalSection disabled={!backendReady} activeProfile={activeProfile} />

      <Card size="sm" className="opacity-75">
        <CardHeader>
          <CardTitle>全局预设 NPC 库</CardTitle>
          <CardDescription>Day 6 占位：经典传奇人物 / 经典种族预设 / 自定义预设三组折叠与管理。</CardDescription>
        </CardHeader>
        <CardContent className="text-muted-foreground text-xs">
          本轮不实装上传立绘、删除与「上传新预设人物.json」入口。
        </CardContent>
      </Card>
    </section>
  )
}
