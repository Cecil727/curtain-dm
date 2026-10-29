import { useEffect } from 'react'

import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'
import { usePrepareStore } from '@/stores/prepare'
import { useProfilesStore } from '@/stores/profiles'

import { CandidateParseSection } from './candidate-parse-section'
import { ModuleFilesSection } from './module-files-section'
import { ModuleNpcSection } from './module-npc-section'
import { PresetLibrarySection } from './preset-library-section'

/**
 * 备团页（D5R2）：2×2 四区块骨架。
 *
 * 左上 原始模组文件（上传唯一入口，F-02-4）/ 右上 模组 NPC 库（空态 D6R3）/
 * 左下 候选解析区（两态，向导 D5R3）/ 右下 预设 NPC 库（使用侧只读，D5R1 接口）。
 *
 * 档案级接线：模组文件 / 任务走 `ensureProfile((activeProfile, epoch))`；
 * 预设 NPC 库是全局数据，由 presets store 单独消费（⛔ 不接 epoch）。
 */
export default function PreparePage() {
  const backendSnapshot = useBackendStore((state) => state.snapshot)
  const backendPhase = selectBackendPhase(backendSnapshot)
  const backendReady = backendPhase === 'ready'
  const activeProfile = useProfilesStore((state) => state.activeProfile)
  const epoch = useProfilesStore((state) => state.epoch)
  const ensureProfile = usePrepareStore((state) => state.ensureProfile)

  useEffect(() => {
    if (backendReady) {
      ensureProfile(activeProfile, epoch)
    }
  }, [backendReady, activeProfile, epoch, ensureProfile])

  const profileMissing = backendReady && activeProfile === null
  const interactionDisabled = !backendReady || activeProfile === null

  return (
    <section className="art-page art-bg-prepare prepare-page mx-auto flex min-h-0 w-full max-w-7xl flex-1 flex-col gap-4">
      <header className="flex shrink-0 flex-col gap-1">
        <h1 className="font-heading text-xl font-semibold">备团</h1>
        <p className="text-muted-foreground text-sm">
          上传模组、解析候选人格并装配 NPC；记忆点处理方式可在设置中选择。
        </p>
      </header>

      {backendReady ? null : (
        <div className="border-border bg-muted/40 text-muted-foreground shrink-0 rounded-xl border px-4 py-3 text-sm">
          后端未就绪（{BACKEND_PHASE_LABEL[backendPhase]}），备团页暂不可用。
        </div>
      )}

      {profileMissing ? (
        <div
          role="status"
          className="border-border bg-muted/40 text-muted-foreground shrink-0 rounded-xl border px-4 py-3 text-sm"
        >
          尚未选择模组档案，请先在左上角选择或创建档案——模组文件与投喂任务都是档案级数据。
        </div>
      ) : null}

      <div className="prepare-grid grid min-h-0 flex-1 gap-4" aria-label="备团四区工作台">
        <ModuleFilesSection disabled={interactionDisabled} profileMissing={profileMissing} />
        <ModuleNpcSection />
        <CandidateParseSection disabled={interactionDisabled} profileMissing={profileMissing} />
        <PresetLibrarySection disabled={!backendReady} />
      </div>
    </section>
  )
}