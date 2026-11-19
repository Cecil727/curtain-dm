/**
 * 设置模块 store（Day 2 · R3 实装；PRD §7.4 归档策略 + v2.10 单次回复长度上限）。
 *
 * 数据流（服务端回读为准；显示原模组名开关支持乐观更新，失败回滚）：
 *
 * ```
 * 设置页挂载 → 后端 health 就绪 → hydrateFromBackend()  → GET /api/system/config
 * 用户改动   → setArchivePolicy / setGeneration → PUT /api/system/config
 *                                              → GET /api/system/config（以回读为准刷新）
 * ```
 *
 * 写操作失败（PUT 或回读失败）只把 `hydration` 置 `error` + 记 `errorMessage`，
 * 保留服务端旧值；显示名开关单独乐观更新，失败时回滚——页面据此提示并给「重试」按钮。
 *
 * D4R4 归属决断：LLM 端点 / Key 草稿已整体迁入 `stores/vault.ts`（API 管理 UI 归仓库管理页），
 * 本 store 管理归档策略、生成参数与 NPC 原模组名显示开关，⛔ 不再保留第二份 `llmKeyDraft` 形状。
 */

import { create } from 'zustand'

import { apiRequest, toApiError } from '@/api/client'
import type { ApiRequestBody } from '@/api/client'
import type { components } from '@/api/schema'

/** 归档策略三档（PRD §7.4：全局唯一生效；与后端 `archivePolicy` 枚举一一对应）。 */
export type ArchivePolicy = 'auto' | 'ask' | 'never'
export type NpcPortraitStyle = components['schemas']['PublicAppConfig']['npcPortraitStyle']
export const DEFAULT_NPC_PORTRAIT_STYLE: NpcPortraitStyle = 'official'

/**
 * 生成参数（PRD v2.10「单次回复长度上限」）。
 *
 * `null` = **不限制**（实现语义：不向上游发送 `max_tokens` 字段），不是「回默认」。
 * - `consoleMaxTokens`：主控台对话上限（**R3 已被 chat 任务消费**）；
 * - `npcMaxTokens`：NPC 对话窗口上限（全体 NPC 全局生效；本轮仅持久化 + UI，M4 消费）。
 */
export interface GenerationConfig {
  consoleMaxTokens: number | null
  npcMaxTokens: number | null
}

/**
 * hydrate / 写操作的状态机。
 *
 * - `idle`：尚未拉取（页面挂载前的初值）；
 * - `loading`：正在拉取或写后回读；
 * - `ready`：本地与服务端一致；
 * - `error`：拉取或写失败（值字段仍是最后一次服务端值）。
 */
export type HydrationPhase = 'idle' | 'loading' | 'ready' | 'error'

/** `PUT /api/system/config` 的请求体类型（直接取自 OpenAPI 契约，契约漂移即编译报错）。 */
type AppConfigPatch = ApiRequestBody<'/api/system/config', 'put'>

/** 设置 store 形状（API 管理相关字段已迁 vault store）。 */
export interface SettingsStore {
  /** 归档策略（PRD §7.4，初值 = 服务端值）。 */
  archivePolicy: ArchivePolicy
  showOriginalModuleName: boolean
  memoryPointsEnabled: boolean
  npcPortraitStyle: NpcPortraitStyle
  moduleNameSettingSaving: boolean
  /** 生成参数（PRD v2.10，初值 = 服务端值）。 */
  generation: GenerationConfig
  /** hydrate / 写操作状态。 */
  hydration: HydrationPhase
  /** 最近一次失败的中文说明（成功 / 进行中为 null）。 */
  errorMessage: string | null

  /** 拉取脱敏配置（页面挂载时调用；GET 契约 = `/api/system/config`）。 */
  hydrateFromBackend: () => Promise<void>
  /** 改归档策略（PUT 后**以 GET 回读为准**刷新）。 */
  setArchivePolicy: (value: ArchivePolicy) => Promise<void>
  /** 改生成参数：只传要改的字段；显式 `null` = 不限制。 */
  setGeneration: (partial: Partial<GenerationConfig>) => Promise<void>
  setShowOriginalModuleName: (value: boolean) => Promise<void>
  setMemoryPointsEnabled: (value: boolean) => Promise<void>
  setNpcPortraitStyle: (value: NpcPortraitStyle) => Promise<void>
}

/** 归档策略默认档（与后端 `archive_policy` 默认值一致：ask）。 */
export const DEFAULT_ARCHIVE_POLICY: ArchivePolicy = 'ask'
export const DEFAULT_SHOW_ORIGINAL_MODULE_NAME = true

/** 生成参数默认档（与后端 `GenerationConfig` 默认值一致：8192 = PRD v2.10 默认）。 */
export const DEFAULT_GENERATION: GenerationConfig = {
  consoleMaxTokens: 8192,
  npcMaxTokens: 8192,
}

type SettingsSnapshot = Pick<SettingsStore, 'archivePolicy' | 'generation' | 'showOriginalModuleName' | 'memoryPointsEnabled' | 'npcPortraitStyle'>

export const useSettingsStore = create<SettingsStore>()((set, get) => {
  /** 投影公开契约 → store 形状（唯一映射点；字段改名由 schema.d.ts 编译期兜住）。 */
  const project = (config: components['schemas']['PublicAppConfig']): SettingsSnapshot => ({
    archivePolicy: config.archivePolicy,
    showOriginalModuleName: config.showOriginalModuleName,
    memoryPointsEnabled: config.memoryPointsEnabled ?? false,
    npcPortraitStyle: config.npcPortraitStyle ?? DEFAULT_NPC_PORTRAIT_STYLE,
    generation: {
      consoleMaxTokens: config.generation.consoleMaxTokens,
      npcMaxTokens: config.generation.npcMaxTokens,
    },
  })

  /** GET 回读并整体刷新（写后回读与 hydrate 共用同一条路径）。 */
  const readBackend = async (): Promise<void> => {
    const config = await apiRequest('get', '/api/system/config')
    set({ ...project(config), hydration: 'ready', errorMessage: null })
  }

  /** 写后回读：PUT 成功不等于本地一致（以 GET 为准）；失败只置错误态，⛔ 不动值字段。 */
  const writeThenRefresh = async (patch: AppConfigPatch): Promise<void> => {
    set({ hydration: 'loading', errorMessage: null })
    try {
      await apiRequest('put', '/api/system/config', { body: patch })
      await readBackend()
    } catch (error) {
      set({ hydration: 'error', errorMessage: toApiError(error, 'HTTP_ERROR').message })
    }
  }

  return {
    archivePolicy: DEFAULT_ARCHIVE_POLICY,
    showOriginalModuleName: DEFAULT_SHOW_ORIGINAL_MODULE_NAME,
    memoryPointsEnabled: false,
    npcPortraitStyle: DEFAULT_NPC_PORTRAIT_STYLE,
    moduleNameSettingSaving: false,
    generation: DEFAULT_GENERATION,
    hydration: 'idle',
    errorMessage: null,
    hydrateFromBackend: async () => {
      set({ hydration: 'loading', errorMessage: null })
      try {
        await readBackend()
      } catch (error) {
        set({ hydration: 'error', errorMessage: toApiError(error, 'HTTP_ERROR').message })
      }
    },
    setMemoryPointsEnabled: (value) => writeThenRefresh({ memoryPointsEnabled: value }),
    setNpcPortraitStyle: (value) => writeThenRefresh({ npcPortraitStyle: value }),
    setArchivePolicy: (value) => writeThenRefresh({ archivePolicy: value }),
    setGeneration: (partial) => writeThenRefresh({ generation: partial }),
    setShowOriginalModuleName: async (value) => {
      if (get().moduleNameSettingSaving || get().hydration === 'loading') return
      const previous = get().showOriginalModuleName
      set({ showOriginalModuleName: value, moduleNameSettingSaving: true, errorMessage: null })
      try {
        await apiRequest('put', '/api/system/config', { body: { showOriginalModuleName: value } })
        await readBackend()
      } catch (error) {
        set({ showOriginalModuleName: previous, hydration: 'error', errorMessage: toApiError(error, 'HTTP_ERROR').message })
      } finally {
        set({ moduleNameSettingSaving: false })
      }
    },
  }
})
