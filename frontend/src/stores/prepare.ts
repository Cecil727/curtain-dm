/**
 * 备团页 store：模组文件清单、投喂任务与 NPC 候选提取任务。
 *
 * 档案级状态：模组文件 / 任务 / inbox 全是当前激活档案的数据，因此接
 * `ensureProfile((activeProfile, epoch))` 模式（切档案 / epoch 递增 → 全量重置重取）。
 * 预设 NPC 库（右下区块）是**全局**数据，由 `stores/presets` 单独消费，⛔ 不经本 store、
 * ⛔ 不接 epoch。
 *
 * SSE 单入口：`POST /api/modules/upload` → `GET /api/tasks/{taskId}/events`
 * （事件名 progress / done / error，与 core/llm 的任务事件契约同形）。
 * 在途投喂和中断恢复入口从档案检查点读取。
 */

import { create } from 'zustand'

import { apiUrl } from '@/api/base'
import { apiRequest, connectSse, toApiError } from '@/api/client'
import type { SseConnection } from '@/api/client'
import type { components } from '@/api/schema'
import { requireLlmApi } from '@/lib/require-llm-api'

import { useBackendStore } from './backend'
import { isProfileRequiredError } from './profiles-core.ts'
import {
  arrayBufferToBase64,
  buildUploadRequest,
  initialModuleTaskState,
  initialCandidateTaskState,
  reduceCandidateTaskEvent,
  initialMemoryPointTaskState,
  initialAssemblyTaskState,
  reduceAssemblyTaskEvent,
  reduceMemoryPointTaskEvent,
  memoryPointsCanGenerate,
  NPC_ZERO_ID,
  moduleErrorText,
  reduceModuleTaskEvent,
  taskIsActive,
} from './prepare-core.ts'
import type { ModuleTaskState, CandidateTaskState, MemoryPointTaskState, AssemblyTaskState } from './prepare-core.ts'

export type ModuleFile = components['schemas']['ModuleFilePayload']
export type RecoveryItem = components['schemas']['RecoveryItem']
export type CandidateState = components['schemas']['CandidatesState']
export type MemoryPointsState = components['schemas']['MemoryPointsState']
export type NpcRoster = components['schemas']['NpcRosterState']

export type FilesPhase = 'idle' | 'loading' | 'ready' | 'error'

function reconnectBackend(): void {
  const backend = useBackendStore.getState()
  if (backend.snapshot.outcome?.kind === 'ready') backend.retry()
}

export interface PrepareStore {
  /** 当前作用域档案名（null = 无激活档案）。 */
  profile: string | null
  profileRequired: boolean
  files: ModuleFile[]
  filesPhase: FilesPhase
  filesErrorCode: string | null
  filesErrorMessage: string | null
  task: ModuleTaskState
  recovery: RecoveryItem[]
  recoveryAction: string | null
  memoryPointTask: MemoryPointTaskState
  assemblyTask: AssemblyTaskState
  npcRoster: NpcRoster | null
  npcRosterPhase: FilesPhase
  npcRosterError: string | null
  presetAssemblyId: string | null
  assemblyError: string | null
  memoryPoints: MemoryPointsState | null
  memoryPointsPhase: FilesPhase
  memoryPointsError: string | null
  removedPointIds: string[]
  memoryPointsSaving: boolean
  candidateTask: CandidateTaskState
  candidates: CandidateState | null
  candidatesPhase: FilesPhase
  candidatesError: string | null
  candidateSelectedIds: string[]
  candidateRemovedIds: string[]
  localError: string | null
  uploading: boolean

  ensureProfile: (profile: string | null, epoch: number) => void
  refreshFiles: () => Promise<void>
  uploadModule: (file: File) => Promise<void>
  cancelModuleTask: () => Promise<void>
  refreshRecovery: () => Promise<void>
  resumeIngest: (item: RecoveryItem) => Promise<void>
  dismissRecovery: (item: RecoveryItem) => Promise<void>
  refreshMemoryPoints: () => Promise<void>
  generateMemoryPoints: (moduleName: string, characterId?: string) => Promise<void>
  refreshNpcRoster: () => Promise<void>
  npcMutationId: string | null
  portraitRevision: Record<string, number>
  candidatesClearing: boolean
  uploadNpcPortrait: (npcId: string, imageBase64: string, mimeType: string) => Promise<boolean>
  deleteNpc: (npcId: string) => Promise<boolean>
  clearCandidates: () => Promise<void>
  assembleGenerate: (characterId: string) => Promise<void>
  assemblePreset: (characterId: string, presetCharacterId: string) => Promise<void>
  subscribeAssemblyTask: (taskId: string, profile: string, scope: string | null) => void
  cancelAssemblyTask: () => Promise<void>
  subscribeMemoryPointTask: (taskId: string, profile: string, scope: string | null) => void
  cancelMemoryPointTask: () => Promise<void>
  removePoint: (id: string) => void
  confirmMemoryPoints: () => Promise<void>
  refreshCandidates: () => Promise<void>
  extractCandidates: (moduleName: string) => Promise<void>
  subscribeCandidateTask: (taskId: string, profile: string, scope: string | null) => void
  toggleCandidate: (id: string) => void
  removeCandidate: (id: string) => void
  confirmCandidates: () => Promise<void>
  subscribeTask: (taskId: string, profile: string) => void
  reportLocalError: (message: string) => void
  clearLocalError: () => void
  reset: () => void
}

let activeScope: string | null = null
let connection: SseConnection | null = null
let candidateConnection: SseConnection | null = null
let memoryPointConnection: SseConnection | null = null
let assemblyConnection: SseConnection | null = null
let recoveryRead = 0

function closeAssemblyConnection(): void {
  assemblyConnection?.close()
  assemblyConnection = null
}

function closeConnection(): void {
  connection?.close()
  connection = null
}

function closeCandidateConnection(): void {
  candidateConnection?.close()
  candidateConnection = null
}

function closeMemoryPointConnection(): void {
  memoryPointConnection?.close()
  memoryPointConnection = null
}

function filesErrorText(code: string | null, message: string | null): string {
  if (code === 'PROFILE_REQUIRED') {
    return '尚未选择模组档案，请先在左上角选择或创建档案。'
  }
  return message ?? '模组文件清单读取失败，请稍后重试。'
}

export const usePrepareStore = create<PrepareStore>()((set, get) => ({
  profile: null,
  profileRequired: false,
  files: [],
  filesPhase: 'idle',
  filesErrorCode: null,
  filesErrorMessage: null,
  task: initialModuleTaskState(),
  recovery: [],
  recoveryAction: null,
  memoryPointTask: initialMemoryPointTaskState(),
  assemblyTask: initialAssemblyTaskState(),
  npcRoster: null,
  npcRosterPhase: 'idle',
  npcRosterError: null,
  npcMutationId: null,
  portraitRevision: {},
  candidatesClearing: false,
  presetAssemblyId: null,
  assemblyError: null,

  memoryPoints: null,
  memoryPointsPhase: 'idle',
  memoryPointsError: null,
  removedPointIds: [],
  memoryPointsSaving: false,
  candidateTask: initialCandidateTaskState(),
  candidates: null,
  candidatesPhase: 'idle',
  candidatesError: null,
  candidateSelectedIds: [],
  candidateRemovedIds: [],
  localError: null,
  uploading: false,

  ensureProfile: (profile, epoch) => {
    const nextScope = profile === null ? null : `${profile}\u0000${String(epoch)}`
    if (nextScope === activeScope) {
      return
    }
    activeScope = nextScope
    closeConnection()
    closeCandidateConnection()
    closeMemoryPointConnection()
    closeAssemblyConnection()
    set({
      profile,
      profileRequired: false,
      files: [],
      filesPhase: profile === null ? 'ready' : 'loading',
      filesErrorCode: null,
      filesErrorMessage: null,
      task: initialModuleTaskState(),
      recovery: [],
      recoveryAction: null,
      memoryPointTask: initialMemoryPointTaskState(),
      memoryPoints: null,
      memoryPointsPhase: 'idle',
      memoryPointsError: null,
      removedPointIds: [],
      memoryPointsSaving: false,
      candidateTask: initialCandidateTaskState(),
      candidates: null,
      assemblyTask: initialAssemblyTaskState(),
      npcRoster: null,
      npcRosterPhase: 'idle',
      npcRosterError: null,
      npcMutationId: null,
      portraitRevision: {},
      candidatesClearing: false,
      presetAssemblyId: null,
      assemblyError: null,
      candidatesPhase: profile === null ? 'ready' : 'loading',
      candidatesError: null,
      candidateSelectedIds: [],
      candidateRemovedIds: [],
      localError: null,
      uploading: false,
    })
    if (profile !== null) {
      void get().refreshFiles()
      void get().refreshCandidates()
      void get().refreshMemoryPoints()
      void get().refreshNpcRoster()
    }
  },

  refreshFiles: async () => {
    const profile = get().profile
    const scope = activeScope
    if (profile === null) {
      set({ files: [], filesPhase: 'ready', profileRequired: true })
      return
    }
    void get().refreshRecovery()
    set({ filesPhase: 'loading' })
    try {
      const raw = await apiRequest('get', '/api/modules/files')
      if (activeScope !== scope) {
        return
      }
      set({
        files: raw.files,
        filesPhase: 'ready',
        filesErrorCode: null,
        filesErrorMessage: null,
        profileRequired: false,
      })
    } catch (error) {
      const apiError = toApiError(error, 'HTTP_ERROR')
      if (activeScope !== scope) {
        return
      }
      if (isProfileRequiredError(apiError)) {
        set({
          files: [],
          filesPhase: 'ready',
          filesErrorCode: null,
          filesErrorMessage: null,
          profileRequired: true,
        })
        return
      }
      set({
        filesPhase: 'error',
        filesErrorCode: apiError.code,
        filesErrorMessage: filesErrorText(apiError.code, apiError.message),
      })
    }
  },

  uploadModule: async (file) => {
    const profile = get().profile
    const scope = activeScope
    if (profile === null || get().uploading || taskIsActive(get().task) || get().recoveryAction !== null) {
      return
    }
    set({
      uploading: true,
      localError: null,
      task: { ...initialModuleTaskState(), phase: 'uploading', fileName: file.name },
    })
    try {
      const buffer = await file.arrayBuffer()
      if (activeScope !== scope) return
      const request = buildUploadRequest(file.name, file.size, arrayBufferToBase64(buffer))
      if (!request.ok) {
        set({ uploading: false, task: initialModuleTaskState(), localError: request.message })
        return
      }
      const created = await apiRequest('post', '/api/modules/upload', {
        body: { ...request.body, expectedProfile: profile },
      })
      if (activeScope !== scope) {
        return
      }
      set({
        uploading: false,
        task: {
          ...initialModuleTaskState(),
          phase: 'running',
          fileName: created.fileName,
          taskId: created.taskId,
          stage: '清单',
        },
      })
      get().subscribeTask(created.taskId, profile)
    } catch (error) {
      const apiError = toApiError(error, 'HTTP_ERROR')
      if (activeScope !== scope) {
        return
      }
      if (isProfileRequiredError(apiError)) {
        set({
          uploading: false,
          task: initialModuleTaskState(),
          profileRequired: true,
          localError: null,
        })
        return
      }
      set({
        uploading: false,
        task: initialModuleTaskState(),
        localError: moduleErrorText(apiError.code, apiError.message),
      })
    }
  },

  cancelModuleTask: async () => {
    const { task } = get()
    if (task.phase !== 'running' || task.taskId === null || task.cancelling) return
    const scope = activeScope
    set({ task: { ...task, cancelling: true }, localError: null })
    try {
      await apiRequest('post', '/api/tasks/{task_id}/cancel', { pathParams: { task_id: task.taskId } })
    } catch (error) {
      if (activeScope === scope && get().task.taskId === task.taskId && get().task.phase === 'running') {
        set({ task: { ...get().task, cancelling: false }, localError: toApiError(error, 'HTTP_ERROR').message })
      }
    }
  },

  refreshRecovery: async () => {
    const profile = get().profile
    const scope = activeScope
    if (profile === null) return
    const read = ++recoveryRead
    try {
      const recovery = await apiRequest('get', '/api/modules/recovery')
      if (activeScope !== scope || read !== recoveryRead) return
      set({ recovery })
      const running = recovery.find((item) => item.kind === 'module_ingest' && item.status === 'running')
      if (running && get().task.taskId !== running.taskId && !taskIsActive(get().task) && get().recoveryAction === null) {
        set({ task: { ...initialModuleTaskState(), phase: 'running', taskId: running.taskId,
          fileName: running.label, stage: '正在恢复进度…' } })
        get().subscribeTask(running.taskId, profile)
      }
    } catch {
      // 文件清单独立可用。下次重连、切档或手动刷新时再次读取检查点。
    }
  },

  resumeIngest: async (item) => {
    const profile = get().profile
    const scope = activeScope
    if (profile === null || taskIsActive(get().task) || get().recoveryAction !== null) return
    set({ recoveryAction: item.id, localError: null })
    try {
      const created = await apiRequest('post', '/api/modules/recovery/{checkpoint_id}/resume', {
        pathParams: { checkpoint_id: item.id },
      })
      if (activeScope !== scope) return
      recoveryRead += 1
      set({ recovery: get().recovery.filter((entry) => entry.id !== item.id),
        task: { ...initialModuleTaskState(), phase: 'running', fileName: item.label,
          taskId: created.taskId, stage: '正在继续投喂…' } })
      get().subscribeTask(created.taskId, profile)
    } catch (error) {
      if (activeScope === scope) set({ localError: toApiError(error, 'HTTP_ERROR').message })
    } finally {
      if (activeScope === scope) set({ recoveryAction: null })
    }
  },

  dismissRecovery: async (item) => {
    const scope = activeScope
    if (scope === null || get().recoveryAction !== null) return
    set({ recoveryAction: item.id })
    try {
      await apiRequest('delete', '/api/modules/recovery/{checkpoint_id}', { pathParams: { checkpoint_id: item.id } })
      if (activeScope === scope) {
        recoveryRead += 1
        set({ recovery: get().recovery.filter((entry) => entry.id !== item.id) })
      }
    } catch (error) {
      if (activeScope === scope) set({ localError: toApiError(error, 'HTTP_ERROR').message })
    } finally {
      if (activeScope === scope) set({ recoveryAction: null })
    }
  },

  subscribeTask: (taskId, profile) => {
    closeConnection()
    const scope = activeScope
    const isCurrent = () => activeScope === scope && get().profile === profile && get().task.taskId === taskId
    connection = connectSse(
      apiUrl(`/api/tasks/${taskId}/events`),
      {
        onEvent: ({ event, data }) => {
          if (!isCurrent()) return
          const next = reduceModuleTaskEvent(get().task, event, data)
          set({ task: next })
          if (event === 'done' || event === 'error') {
            closeConnection()
            void get().refreshFiles()
          }
        },
        onError: (error) => {
          if (!isCurrent()) return
          // EventSource 自动重连会带 Last-Event-ID：非 CLOSED 的断线只提示，不主动收流。
          if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
            set((state) => ({ task: { ...state.task, stage: '连接中断，正在重连…' } }))
            return
          }
          closeConnection()
          set((state) => ({
            task: {
              ...state.task,
              phase: 'error',
              errorCode: error.code,
              errorMessage: moduleErrorText(error.code, error.message),
            },
          }))
          reconnectBackend()
        },
      },
      { events: ['progress', 'done', 'error'] },
    )
  },

  refreshCandidates: async () => {
    const profile = get().profile
    const scope = activeScope
    if (profile === null) {
      set({ candidates: null, candidatesPhase: 'ready' })
      return
    }
    set({ candidatesPhase: 'loading' })
    try {
      const raw = await apiRequest('get', '/api/modules/candidates')
      if (activeScope !== scope) return
      const state = raw.exists && raw.state?.items.length ? raw.state : null
      set({
        candidates: state,
        candidatesPhase: 'ready',
        candidatesError: null,
        candidateSelectedIds: state?.selectedIds ?? [],
        candidateRemovedIds: [],
      })
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      if (isProfileRequiredError(apiError)) {
        set({ profileRequired: true, candidatesPhase: 'ready', candidates: null })
        return
      }
      set({ candidatesPhase: 'error', candidatesError: apiError.message })
    }
  },

  extractCandidates: async (moduleName) => {
    const profile = get().profile
    const scope = activeScope
    if (profile === null || get().candidateTask.phase === 'running') return
    set({
      candidateTask: { ...initialCandidateTaskState(), phase: 'running', moduleName, stage: '创建任务' },
      candidatesError: null,
    })
    try {
      await requireLlmApi('prepare')
      if (activeScope !== scope) return
      const created = await apiRequest('post', '/api/modules/candidates/extract', {
        body: { moduleName },
      })
      if (activeScope !== scope) return
      set((state) => ({ candidateTask: { ...state.candidateTask, taskId: created.taskId } }))
      get().subscribeCandidateTask(created.taskId, profile, scope)
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      set((state) => ({
        candidateTask: {
          ...state.candidateTask,
          phase: 'error',
          errorCode: apiError.code,
          errorMessage: apiError.message,
        },
        profileRequired: isProfileRequiredError(apiError),
      }))
    }
  },

  subscribeCandidateTask: (taskId, profile, scope) => {
    closeCandidateConnection()
    candidateConnection = connectSse(
      apiUrl(`/api/tasks/${taskId}/events`),
      {
        onEvent: ({ event, data }) => {
          if (activeScope !== scope || get().profile !== profile) {
            closeCandidateConnection()
            return
          }
          const next = reduceCandidateTaskEvent(get().candidateTask, event, data)
          set({ candidateTask: next })
          if (event === 'done') {
            closeCandidateConnection()
            if (next.phase === 'done') void get().refreshCandidates()
          } else if (event === 'error') {
            closeCandidateConnection()
          }
        },
        onError: (error) => {
          if (activeScope !== scope || get().profile !== profile) return
          if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
            set((state) => ({
              candidateTask: { ...state.candidateTask, stage: '连接中断，正在重连…' },
            }))
            return
          }
          closeCandidateConnection()
          set((state) => ({
            candidateTask: {
              ...state.candidateTask,
              phase: 'error',
              errorCode: error.code,
              errorMessage: error.message,
            },
          }))
          reconnectBackend()
        },
      },
      { events: ['progress', 'done', 'error'] },
    )
  },

  toggleCandidate: (id) => {
    if (id === NPC_ZERO_ID) return
    const state = get()
    if (!state.candidates?.items.some((item) => item.id === id) || state.candidateRemovedIds.includes(id)) return
    const selected = state.candidateSelectedIds
    set({
      candidateSelectedIds: selected.includes(id)
        ? selected.filter((candidateId) => candidateId !== id)
        : [...selected, id],
    })
  },

  removeCandidate: (id) => {
    if (id === NPC_ZERO_ID) return
    const state = get()
    if (!state.candidates?.items.some((item) => item.id === id) || state.candidateRemovedIds.includes(id)) return
    set({
      candidateRemovedIds: [...state.candidateRemovedIds, id],
      candidateSelectedIds: state.candidateSelectedIds.filter((candidateId) => candidateId !== id),
    })
  },

  confirmCandidates: async () => {
    const profile = get().profile
    const scope = activeScope
    if (profile === null || get().candidates === null) return
    const { candidateRemovedIds, candidateSelectedIds } = get()
    try {
      const state = await apiRequest('put', '/api/modules/candidates', {
        body: { removedIds: candidateRemovedIds, selectedIds: candidateSelectedIds, confirmed: true, clearUnassembled: false },
      })
      if (activeScope !== scope) return
      set({
        candidates: state,
        candidateSelectedIds: state.selectedIds,
        candidateRemovedIds: [],
        candidatesError: null,
      })
      // 使用候选批次快照；切换全局设置不影响当前批次。
      if (state.memoryPointsEnabled === false && state.selectedIds.length > 0) {
        const memory = get().memoryPoints
        const current = memory?.moduleName === state.moduleName && memory.moduleId === state.moduleId &&
          memory.generatedAt >= (state.confirmedAt ?? '') && memory.confirmed
        if (!current) await get().generateMemoryPoints(state.moduleName)
      }
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      set({ candidatesError: apiError.message })
    }
  },
  refreshMemoryPoints: async () => {
    const scope = activeScope
    if (get().profile === null) return
    set({ memoryPointsPhase: 'loading' })
    try {
      const response = await apiRequest('get', '/api/modules/memory-points')
      if (activeScope !== scope) return
      set({ memoryPoints: response.state ?? null, memoryPointsPhase: 'ready', memoryPointsError: null, removedPointIds: [] })
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      set({ memoryPointsPhase: 'error', memoryPointsError: apiError.message, profileRequired: isProfileRequiredError(apiError) })
    }
  },

  generateMemoryPoints: async (moduleName, characterId) => {
    const state = get()
    const { profile, candidates } = state
    const scope = activeScope
    if (profile === null || state.memoryPointTask.phase === 'running' || state.memoryPointsSaving ||
      candidates === null || candidates.moduleName !== moduleName ||
      !memoryPointsCanGenerate(candidates.confirmed, candidates.selectedIds, state.candidateSelectedIds, state.candidateRemovedIds)) return
    set({ memoryPointTask: { ...initialMemoryPointTaskState(), phase: 'running', moduleName, stage: '创建任务' }, memoryPointsError: null })
    try {
      await requireLlmApi('prepare')
      if (activeScope !== scope) return
      const created = await apiRequest('post', '/api/modules/memory-points/generate', { body: { moduleName, ...(characterId === undefined ? {} : { characterId }) } })
      if (activeScope !== scope) return
      set((current) => ({ memoryPoints: characterId === undefined ? null : current.memoryPoints, removedPointIds: [], memoryPointTask: { ...current.memoryPointTask, taskId: created.taskId } }))
      get().subscribeMemoryPointTask(created.taskId, profile, scope)
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      set((current) => ({ memoryPointTask: { ...current.memoryPointTask, phase: 'error', errorCode: apiError.code, errorMessage: apiError.message }, profileRequired: isProfileRequiredError(apiError) }))
    }
  },

  subscribeMemoryPointTask: (taskId, profile, scope) => {
    closeMemoryPointConnection()
    memoryPointConnection = connectSse(apiUrl(`/api/tasks/${taskId}/events`), {
      onEvent: ({ event, data }) => {
        if (activeScope !== scope || get().profile !== profile) return
        const next = reduceMemoryPointTaskEvent(get().memoryPointTask, event, data)
        set({ memoryPointTask: next })
        if (event === 'done') {
          closeMemoryPointConnection()
          void get().refreshMemoryPoints()
        } else if (event === 'error') {
          closeMemoryPointConnection()
        }
      },
      onError: (error) => {
        if (activeScope !== scope || get().profile !== profile) return
        if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
          set((current) => ({ memoryPointTask: { ...current.memoryPointTask, stage: '连接中断，正在重连…' } }))
          return
        }
        closeMemoryPointConnection()
        set((current) => ({ memoryPointTask: { ...current.memoryPointTask, phase: 'error', errorCode: error.code, errorMessage: error.message } }))
        reconnectBackend()
      },
    }, { events: ['progress', 'done', 'error'] })
  },

  cancelMemoryPointTask: async () => {
    const scope = activeScope
    const taskId = get().memoryPointTask.taskId
    if (taskId === null || get().memoryPointTask.phase !== 'running') return
    try {
      await apiRequest('post', '/api/tasks/{task_id}/cancel', { pathParams: { task_id: taskId } })
    } catch (error) {
      if (activeScope !== scope) return
      set({ memoryPointsError: toApiError(error, 'HTTP_ERROR').message })
    }
  },

  removePoint: (id) => {
    const state = get()
    if (state.memoryPointTask.phase === 'running' || state.memoryPointsSaving || state.memoryPoints?.confirmed ||
      state.removedPointIds.includes(id) || !state.memoryPoints?.items.some((item) => item.points.some((point) => point.id === id))) return
    set({ removedPointIds: [...state.removedPointIds, id] })
  },

  confirmMemoryPoints: async () => {
    const state = get()
    const scope = activeScope
    if (state.profile === null || state.memoryPoints === null || state.memoryPointTask.phase === 'running' || state.memoryPointsSaving) return
    set({ memoryPointsSaving: true, memoryPointsError: null })
    try {
      const confirmed = await apiRequest('put', '/api/modules/memory-points', {
        body: { removedPointIds: state.removedPointIds, confirmed: true },
      })
      if (activeScope !== scope) return
      set({ memoryPoints: confirmed, removedPointIds: [], memoryPointsSaving: false })
    } catch (error) {
      if (activeScope !== scope) return
      set({ memoryPointsSaving: false, memoryPointsError: toApiError(error, 'HTTP_ERROR').message })
    }
  },
  uploadNpcPortrait: async (npcId, imageBase64, mimeType) => {
    const { profile, npcMutationId } = get()
    const scope = activeScope
    if (profile === null || npcMutationId !== null) return false
    set({ npcMutationId: npcId, npcRosterError: null })
    try {
      const result = await apiRequest('post', '/api/npc/{npcId}/portrait', {
        pathParams: { npcId }, body: { imageBase64, mimeType },
      })
      if (activeScope !== scope || get().profile !== profile) return false
      set((state) => ({
        npcRoster: state.npcRoster ? { ...state.npcRoster, items: state.npcRoster.items.map((item) =>
          item.npcId === npcId ? result.item : item) } : null,
        portraitRevision: { ...state.portraitRevision, [npcId]: (state.portraitRevision[npcId] ?? 0) + 1 },
      }))
      return true
    } catch (error) {
      if (activeScope !== scope || get().profile !== profile) return false
      set({ npcRosterError: toApiError(error, 'HTTP_ERROR').message })
      return false
    } finally {
      if (activeScope === scope && get().profile === profile) set({ npcMutationId: null })
    }
  },

  deleteNpc: async (npcId) => {
    const { profile, npcMutationId } = get()
    const scope = activeScope
    if (profile === null || npcMutationId !== null) return false
    set({ npcMutationId: npcId, npcRosterError: null })
    try {
      await apiRequest('delete', '/api/npc/{npcId}', { pathParams: { npcId } })
      if (activeScope !== scope || get().profile !== profile) return false
      await get().refreshNpcRoster()
      return activeScope === scope && get().profile === profile && get().npcRosterPhase === 'ready'
    } catch (error) {
      if (activeScope !== scope || get().profile !== profile) return false
      set({ npcRosterError: toApiError(error, 'HTTP_ERROR').message })
      return false
    } finally {
      if (activeScope === scope && get().profile === profile) set({ npcMutationId: null })
    }
  },

  clearCandidates: async () => {
    const state = get()
    const scope = activeScope
    const profile = state.profile
    if (profile === null || state.candidates === null || state.candidatesClearing ||
      state.candidateTask.phase === 'running' || state.memoryPointTask.phase === 'running' ||
      state.assemblyTask.phase === 'running' || state.presetAssemblyId !== null || state.memoryPointsSaving) return
    set({ candidatesClearing: true, candidatesError: null })
    try {
      await apiRequest('put', '/api/modules/candidates', { body: {
        clearUnassembled: true, removedIds: [], selectedIds: [], confirmed: state.candidates.confirmed,
      } })
      if (activeScope !== scope || get().profile !== profile) return
      await get().refreshCandidates()
      if (activeScope !== scope || get().profile !== profile) return
      await get().refreshMemoryPoints()
    } catch (error) {
      if (activeScope !== scope || get().profile !== profile) return
      set({ candidatesError: toApiError(error, 'HTTP_ERROR').message })
    } finally {
      if (activeScope === scope && get().profile === profile) set({ candidatesClearing: false })
    }
  },

  refreshNpcRoster: async () => {
    const scope = activeScope
    if (get().profile === null) return
    set({ npcRosterPhase: 'loading' })
    try {
      const raw = await apiRequest('get', '/api/npc/roster')
      if (activeScope !== scope) return
      set({ npcRoster: raw.state ?? null, npcRosterPhase: 'ready', npcRosterError: null })
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      set({ npcRosterPhase: 'error', npcRosterError: apiError.message, profileRequired: isProfileRequiredError(apiError) })
    }
  },

  assembleGenerate: async (characterId) => {
    const { profile, assemblyTask, presetAssemblyId } = get()
    const scope = activeScope
    if (profile === null || assemblyTask.phase === 'running' || presetAssemblyId !== null) return
    set({ assemblyTask: { ...initialAssemblyTaskState(), characterId, phase: 'running', stage: '创建装配任务' }, assemblyError: null })
    try {
      await requireLlmApi('prepare')
      if (activeScope !== scope) return
      const created = await apiRequest('post', '/api/npc/assemble-generate', { body: { characterId } })
      if (activeScope !== scope) return
      set((state) => ({ assemblyTask: { ...state.assemblyTask, taskId: created.taskId } }))
      get().subscribeAssemblyTask(created.taskId, profile, scope)
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      set((state) => ({
        assemblyTask: { ...state.assemblyTask, phase: 'error', errorCode: apiError.code, errorMessage: apiError.message },
        profileRequired: isProfileRequiredError(apiError),
      }))
    }
  },

  subscribeAssemblyTask: (taskId, profile, scope) => {
    closeAssemblyConnection()
    assemblyConnection = connectSse(apiUrl(`/api/tasks/${taskId}/events`), {
      onEvent: ({ event, data }) => {
        if (activeScope !== scope || get().profile !== profile) return
        const next = reduceAssemblyTaskEvent(get().assemblyTask, event, data)
        set({ assemblyTask: next })
        if (event === 'done' || event === 'error') {
          closeAssemblyConnection()
          if (next.phase === 'done') void get().refreshNpcRoster()
        }
      },
      onError: (error) => {
        if (activeScope !== scope || get().profile !== profile) return
        if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
          set((state) => ({ assemblyTask: { ...state.assemblyTask, stage: '连接中断，正在重连' } }))
          return
        }
        closeAssemblyConnection()
        set((state) => ({ assemblyTask: { ...state.assemblyTask, phase: 'error', errorCode: error.code, errorMessage: error.message } }))
        reconnectBackend()
      },
    }, { events: ['progress', 'done', 'error'] })
  },

  cancelAssemblyTask: async () => {
    const scope = activeScope
    const { taskId, phase } = get().assemblyTask
    if (taskId === null || phase !== 'running') return
    try {
      await apiRequest('post', '/api/tasks/{task_id}/cancel', { pathParams: { task_id: taskId } })
    } catch (error) {
      if (activeScope !== scope) return
      set({ assemblyError: toApiError(error, 'HTTP_ERROR').message })
    }
  },

  assemblePreset: async (characterId, presetCharacterId) => {
    const scope = activeScope
    if (get().profile === null || get().presetAssemblyId !== null || get().assemblyTask.phase === 'running') return
    set({ presetAssemblyId: characterId, assemblyError: null })
    try {
      await apiRequest('post', '/api/npc/assemble-preset', { body: { characterId, presetCharacterId } })
      if (activeScope !== scope) return
      set({ presetAssemblyId: null })
      await get().refreshNpcRoster()
    } catch (error) {
      if (activeScope !== scope) return
      const apiError = toApiError(error, 'HTTP_ERROR')
      set({ presetAssemblyId: null, assemblyError: apiError.message, profileRequired: isProfileRequiredError(apiError) })
    }
  },

  reportLocalError: (message) => set({ localError: message }),

  clearLocalError: () => set({ localError: null }),

  reset: () => {
    activeScope = null
    closeConnection()
    closeCandidateConnection()
    closeMemoryPointConnection()
    closeAssemblyConnection()
    set({
      profile: null,
      profileRequired: false,
      files: [],
      filesPhase: 'idle',
      filesErrorCode: null,
      filesErrorMessage: null,
      task: initialModuleTaskState(),
      recovery: [],
      recoveryAction: null,
      memoryPointTask: initialMemoryPointTaskState(),
      memoryPoints: null,
      memoryPointsPhase: 'idle',
      memoryPointsError: null,
      removedPointIds: [],
      memoryPointsSaving: false,
      candidateTask: initialCandidateTaskState(),
      candidates: null,
      assemblyTask: initialAssemblyTaskState(),
      npcRoster: null,
      npcRosterPhase: 'idle',
      npcRosterError: null,
      npcMutationId: null,
      portraitRevision: {},
      candidatesClearing: false,
      presetAssemblyId: null,
      assemblyError: null,
      candidatesPhase: 'idle',
      candidatesError: null,
      candidateSelectedIds: [],
      candidateRemovedIds: [],
      localError: null,
      uploading: false,
    })
  },
}))
