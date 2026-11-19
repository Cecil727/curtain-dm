import { useEffect } from 'react'

import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'
import { useProfilesStore } from '@/stores/profiles'
import { useSettingsStore } from '@/stores/settings'
import { useVaultStore } from '@/stores/vault'

import { ApiManagementSection } from './api-management-section'
import { CorpusSection } from './corpus-section'
import { PresetNpcSection } from './preset-npc-section'
import { RetrievalSection } from './retrieval-section'

/** 仓库管理页（D5R1）：全局知识库只读 → 全局预设 NPC 库 → API 管理 → 检索调试区。 */
export default function VaultPage() {
  const backendSnapshot = useBackendStore((state) => state.snapshot)
  const backendPhase = selectBackendPhase(backendSnapshot)
  const backendReady = backendPhase === 'ready'
  const activeProfile = useProfilesStore((state) => state.activeProfile)
  const epoch = useProfilesStore((state) => state.epoch)

  const corpusPhase = useVaultStore((state) => state.corpusPhase)
  const configPhase = useVaultStore((state) => state.configPhase)
  const hydrate = useVaultStore((state) => state.hydrate)
  const settingsPhase = useSettingsStore((state) => state.hydration)
  const hydrateSettings = useSettingsStore((state) => state.hydrateFromBackend)

  const resetRetrieval = useVaultStore((state) => state.resetRetrieval)

  useEffect(() => {
    if (backendReady && corpusPhase === 'idle' && configPhase === 'idle') {
      void hydrate()
    }
  }, [backendReady, corpusPhase, configPhase, hydrate])

  useEffect(() => {
    resetRetrieval()
  }, [epoch, resetRetrieval])

  useEffect(() => {
    if (backendReady && settingsPhase === 'idle') void hydrateSettings()
  }, [backendReady, settingsPhase, hydrateSettings])

  return (
    <section className="art-page">
      <header>
        <h1 className="font-heading text-xl font-semibold">仓库管理</h1>
      </header>

      {backendReady ? null : (
        <div className="border-border bg-muted/40 text-muted-foreground rounded-xl border px-4 py-3 text-sm">
          后端未就绪（{BACKEND_PHASE_LABEL[backendPhase]}），仓库管理暂不可用。
        </div>
      )}

      <CorpusSection disabled={!backendReady} />
      <PresetNpcSection disabled={!backendReady} />
      <ApiManagementSection disabled={!backendReady} />
      <RetrievalSection disabled={!backendReady} activeProfile={activeProfile} />
    </section>
  )
}
