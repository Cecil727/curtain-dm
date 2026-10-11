/**
 * 仓库管理 store（D4R4）：全局知识库只读、API 管理双模式、检索调试区。
 *
 * 数据流遵守设置页范式：PUT 成功后必须 GET 回读，⛔ 不做乐观更新。
 * API Key 只允许存在后端；本 store 仅保存用户正在输入的内存草稿，刷新即失效。
 */

import { create } from 'zustand'

import { apiRequest, toApiError } from '@/api/client'
import type { ApiRequestBody } from '@/api/client'
import type { components } from '@/api/schema'

import { isProfileRequiredError } from './profiles-core.ts'
import {
  buildClearKeyPatch,
  buildEndpointPatch,
  buildModePatch,
  buildRetrievalRequest,
  corpusMetaToView,
  decideRetrievalScope,
  defaultEndpointDraft,
  emptyHitsText,
  endpointDirty,
  probeResultToState,
  retrievalErrorText,
  validateEndpointDraft,
} from './vault-core.ts'
import type {
  CorpusMetaView,
  EndpointDraft,
  LlmMode,
  ProbeViewState,
  PublicEndpoint,
  RetrievalScope,
  VaultPageKey,
} from './vault-core.ts'

export type CorpusMeta = components['schemas']['CorpusMetaResponse']
export type RetrievalHit = components['schemas']['RetrievalHitPayload']

export type VaultPhase = 'idle' | 'loading' | 'ready' | 'error'
export type RetrievalPhase = 'idle' | 'loading' | 'ready' | 'empty' | 'notice' | 'error'

export interface RetrievalDebugState {
  query: string
  topK: number
  scope: RetrievalScope
  phase: RetrievalPhase
  hits: RetrievalHit[]
  notice: string | null
  errorCode: string | null
  errorMessage: string | null
}

interface EndpointRecord {
  global: PublicEndpoint | null
  play: PublicEndpoint | null
  prepare: PublicEndpoint | null
  npc: PublicEndpoint | null
}

interface DraftRecord {
  global: EndpointDraft
  play: EndpointDraft
  prepare: EndpointDraft
  npc: EndpointDraft
}

interface ProbeRecord {
  global: ProbeViewState
  play: ProbeViewState
  prepare: ProbeViewState
  npc: ProbeViewState
}

export interface VaultStore {
  corpusPhase: VaultPhase
  corpusMeta: CorpusMeta | null
  corpusView: CorpusMetaView | null
  corpusErrorCode: string | null
  corpusErrorMessage: string | null

  configPhase: VaultPhase
  configErrorMessage: string | null
  mode: LlmMode
  endpoints: EndpointRecord
  drafts: DraftRecord
  savingTarget: VaultPageKey | null
  clearingTarget: VaultPageKey | null
  modeSaving: boolean
  probeStates: ProbeRecord

  retrieval: RetrievalDebugState

  hydrate: () => Promise<void>
  refreshConfig: () => Promise<void>
  refreshCorpus: () => Promise<void>
  setMode: (mode: LlmMode) => Promise<void>
  setDraft: (target: VaultPageKey, patch: Partial<EndpointDraft>) => void
  applyPreset: (target: VaultPageKey) => void
  saveEndpoint: (target: VaultPageKey) => Promise<boolean>
  clearEndpointKey: (target: VaultPageKey) => Promise<boolean>
  testEndpoint: (target: VaultPageKey) => Promise<void>
  probeEndpoint: (target: VaultPageKey) => Promise<void>
  setRetrievalQuery: (value: string) => void
  setRetrievalTopK: (value: number) => void
  setRetrievalScope: (value: RetrievalScope) => void
  runRetrieval: (activeProfile: string | null) => Promise<void>
  resetRetrieval: () => void
}

function idleProbe(): ProbeViewState {
  return { phase: 'idle', code: null, message: null, latencyMs: null }
}

function initialProbeRecord(): ProbeRecord {
  return { global: idleProbe(), play: idleProbe(), prepare: idleProbe(), npc: idleProbe() }
}

function initialDraftRecord(): DraftRecord {
  return {
    global: defaultEndpointDraft(),
    play: defaultEndpointDraft(),
    prepare: defaultEndpointDraft(),
    npc: defaultEndpointDraft(),
  }
}

function initialRetrieval(): RetrievalDebugState {
  return {
    query: '',
    topK: 8,
    scope: 'global',
    phase: 'idle',
    hits: [],
    notice: null,
    errorCode: null,
    errorMessage: null,
  }
}

function projectEndpoint(value: components['schemas']['PublicLlmEndpointConfig'] | null | undefined): PublicEndpoint | null {
  if (value === null || value === undefined) {
    return null
  }
  return { baseUrl: value.baseUrl, model: value.model, hasApiKey: value.hasApiKey }
}

function draftFromEndpoint(endpoint: PublicEndpoint | null): EndpointDraft {
  if (endpoint === null) {
    return defaultEndpointDraft()
  }
  return { baseUrl: endpoint.baseUrl, model: endpoint.model, apiKey: '' }
}

function endpointRecord(config: components['schemas']['PublicAppConfig']): EndpointRecord {
  return {
    global: projectEndpoint(config.llm.global),
    play: projectEndpoint(config.llm.pages['play']),
    prepare: projectEndpoint(config.llm.pages['prepare']),
    npc: projectEndpoint(config.llm.pages['npc']),
  }
}

function draftRecord(endpoints: EndpointRecord): DraftRecord {
  return {
    global: draftFromEndpoint(endpoints.global),
    play: draftFromEndpoint(endpoints.play),
    prepare: draftFromEndpoint(endpoints.prepare),
    npc: draftFromEndpoint(endpoints.npc),
  }
}

function errorText(error: unknown): string {
  return toApiError(error, 'HTTP_ERROR').message
}

export const useVaultStore = create<VaultStore>()((set, get) => {
  const readConfig = async (): Promise<void> => {
    const config = await apiRequest('get', '/api/system/config')
    const endpoints = endpointRecord(config)
    set({
      configPhase: 'ready',
      configErrorMessage: null,
      mode: config.llm.mode,
      endpoints,
      drafts: draftRecord(endpoints),
    })
  }

  const readCorpus = async (): Promise<void> => {
    const meta = await apiRequest('get', '/api/retrieval/corpus-meta')
    set({
      corpusPhase: 'ready',
      corpusMeta: meta,
      corpusView: corpusMetaToView(meta),
      corpusErrorCode: null,
      corpusErrorMessage: null,
    })
  }

  const refreshConfig = async (): Promise<void> => {
    set({ configPhase: 'loading', configErrorMessage: null })
    try {
      await readConfig()
    } catch (error) {
      const apiError = toApiError(error, 'HTTP_ERROR')
      set({ configPhase: 'error', configErrorMessage: apiError.message })
    }
  }

  const refreshCorpus = async (): Promise<void> => {
    set({ corpusPhase: 'loading', corpusErrorCode: null, corpusErrorMessage: null })
    try {
      await readCorpus()
    } catch (error) {
      const apiError = toApiError(error, 'HTTP_ERROR')
      set({
        corpusPhase: 'error',
        corpusMeta: null,
        corpusView: null,
        corpusErrorCode: apiError.code,
        corpusErrorMessage:
          apiError.code === 'CORPUS_NOT_FOUND'
            ? '语料缺失或损坏，请重新安装应用。'
            : apiError.message,
      })
    }
  }

  const persistConfigPatch = async (
    patch: ApiRequestBody<'/api/system/config', 'put'>,
  ): Promise<boolean> => {
    set({ configErrorMessage: null })
    try {
      await apiRequest('put', '/api/system/config', { body: patch })
      await readConfig()
      return true
    } catch (error) {
      set({ configErrorMessage: errorText(error) })
      return false
    }
  }

  return {
    corpusPhase: 'idle',
    corpusMeta: null,
    corpusView: null,
    corpusErrorCode: null,
    corpusErrorMessage: null,

    configPhase: 'idle',
    configErrorMessage: null,
    mode: 'global',
    endpoints: { global: null, play: null, prepare: null, npc: null },
    drafts: initialDraftRecord(),
    savingTarget: null,
    clearingTarget: null,
    modeSaving: false,
    probeStates: initialProbeRecord(),

    retrieval: initialRetrieval(),

    hydrate: async () => {
      await Promise.all([get().refreshConfig(), get().refreshCorpus()])
    },

    refreshConfig,
    refreshCorpus,

    setMode: async (mode) => {
      if (mode === get().mode || get().modeSaving) {
        return
      }
      set({ modeSaving: true, configErrorMessage: null })
      try {
        const ok = await persistConfigPatch(buildModePatch(mode))
        if (!ok) {
          return
        }
      } finally {
        set({ modeSaving: false })
      }
    },

    setDraft: (target, patch) => {
      set((state) => ({
        drafts: {
          ...state.drafts,
          [target]: { ...state.drafts[target], ...patch },
        },
      }))
    },

    applyPreset: (target) => {
      set((state) => ({
        drafts: {
          ...state.drafts,
          [target]: {
            ...state.drafts[target],
            baseUrl: 'https://api.deepseek.com',
            model: 'deepseek-flash',
          },
        },
      }))
    },

    saveEndpoint: async (target) => {
      if (get().savingTarget !== null || get().clearingTarget !== null) {
        return false
      }
      const draft = get().drafts[target]
      const validation = validateEndpointDraft(draft)
      if (validation !== null) {
        set({ configErrorMessage: validation })
        return false
      }
      set({ savingTarget: target, configErrorMessage: null })
      try {
        const ok = await persistConfigPatch(buildEndpointPatch(target, draft))
        if (ok) {
          set((state) => ({ probeStates: { ...state.probeStates, [target]: idleProbe() } }))
        }
        return ok
      } finally {
        set({ savingTarget: null })
      }
    },

    clearEndpointKey: async (target) => {
      if (get().savingTarget !== null || get().clearingTarget !== null) {
        return false
      }
      set({ clearingTarget: target, configErrorMessage: null })
      try {
        const ok = await persistConfigPatch(buildClearKeyPatch(target))
        if (ok) {
          set((state) => ({ probeStates: { ...state.probeStates, [target]: idleProbe() } }))
        }
        return ok
      } finally {
        set({ clearingTarget: null })
      }
    },

    testEndpoint: async (target) => {
      const current = get().probeStates[target]
      if (current.phase === 'loading' || get().savingTarget !== null || get().clearingTarget !== null) {
        return
      }
      const dirty = endpointDirty(get().endpoints[target], get().drafts[target])
      if (dirty) {
        const saved = await get().saveEndpoint(target)
        if (!saved) {
          set((state) => ({
            probeStates: {
              ...state.probeStates,
              [target]: {
                phase: 'error',
                code: 'CONFIG_INVALID',
                message: state.configErrorMessage ?? '配置未保存，无法探活。',
                latencyMs: null,
              },
            },
          }))
          return
        }
      }
      await get().probeEndpoint(target)
    },

    probeEndpoint: async (target) => {
      const current = get().probeStates[target]
      if (current.phase === 'loading') {
        return
      }
      set((state) => ({
        probeStates: { ...state.probeStates, [target]: { ...idleProbe(), phase: 'loading' } },
      }))
      try {
        const result = await apiRequest('post', '/api/llm/probe', { body: { page: target } })
        set((state) => ({
          probeStates: { ...state.probeStates, [target]: probeResultToState(result) },
        }))
      } catch (error) {
        const apiError = toApiError(error, 'HTTP_ERROR')
        set((state) => ({
          probeStates: {
            ...state.probeStates,
            [target]: {
              phase: 'error',
              code: apiError.code,
              message: apiError.message,
              latencyMs: null,
            },
          },
        }))
      }
    },

    setRetrievalQuery: (value) => {
      set((state) => ({
        retrieval: {
          ...state.retrieval,
          query: value,
          phase: 'idle',
          hits: [],
          notice: null,
          errorCode: null,
          errorMessage: null,
        },
      }))
    },

    setRetrievalTopK: (value) => {
      set((state) => ({
        retrieval: {
          ...state.retrieval,
          topK: value,
          phase: 'idle',
          hits: [],
          notice: null,
          errorCode: null,
          errorMessage: null,
        },
      }))
    },

    setRetrievalScope: (value) => {
      set((state) => ({
        retrieval: {
          ...state.retrieval,
          scope: value,
          phase: 'idle',
          hits: [],
          notice: null,
          errorCode: null,
          errorMessage: null,
        },
      }))
    },

    resetRetrieval: () => {
      set({ retrieval: initialRetrieval() })
    },

    runRetrieval: async (activeProfile) => {
      const { query, topK, scope } = get().retrieval
      const request = buildRetrievalRequest(query, topK, scope)
      if (!request.ok) {
        set((state) => ({
          retrieval: {
            ...state.retrieval,
            phase: 'error',
            hits: [],
            notice: null,
            errorCode: 'RETRIEVAL_INVALID',
            errorMessage: request.message,
          },
        }))
        return
      }

      const decision = decideRetrievalScope(scope, activeProfile)
      if (decision.kind !== 'search') {
        set((state) => ({
          retrieval: {
            ...state.retrieval,
            phase: 'notice',
            hits: [],
            notice: decision.message,
            errorCode: null,
            errorMessage: null,
          },
        }))
        return
      }

      set((state) => ({
        retrieval: {
          ...state.retrieval,
          phase: 'loading',
          hits: [],
          notice: null,
          errorCode: null,
          errorMessage: null,
        },
      }))

      try {
        const result = await apiRequest('post', '/api/retrieval/search', { body: request.body })
        if (result.hits.length === 0) {
          set((state) => ({
            retrieval: {
              ...state.retrieval,
              phase: 'empty',
              hits: [],
              notice: emptyHitsText(scope),
              errorCode: null,
              errorMessage: null,
            },
          }))
          return
        }
        set((state) => ({
          retrieval: {
            ...state.retrieval,
            phase: 'ready',
            hits: result.hits,
            notice: null,
            errorCode: null,
            errorMessage: null,
          },
        }))
      } catch (error) {
        const apiError = toApiError(error, 'HTTP_ERROR')
        const profileRequired = isProfileRequiredError(apiError)
        const specific = retrievalErrorText(apiError.code, apiError.detail ?? null)
        const shouldNotice = profileRequired || apiError.code === 'NOT_IMPLEMENTED'
        if (shouldNotice) {
          set((state) => ({
            retrieval: {
              ...state.retrieval,
              phase: 'notice',
              hits: [],
              notice: specific ?? '请先在左上角选择档案。',
              errorCode: apiError.code,
              errorMessage: null,
            },
          }))
          return
        }
        set((state) => ({
          retrieval: {
            ...state.retrieval,
            phase: 'error',
            hits: [],
            notice: null,
            errorCode: apiError.code,
            errorMessage: specific ?? apiError.message,
          },
        }))
      }
    },
  }
})
