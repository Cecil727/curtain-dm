/**
 * 设置模块 store（Day 2 · R3 实装；PRD §7.4 归档策略 + v2.10 单次回复长度上限）。
 *
 * 数据流（**服务端为准**，⛔ 不做乐观更新）：
 *
 * ```
 * 设置页挂载 → 后端 health 就绪 → hydrateFromBackend()  → GET /api/system/config
 * 用户改动   → setArchivePolicy / setGeneration → PUT /api/system/config
 *                                              → GET /api/system/config（以回读为准刷新）
 * ```
 *
 * 写操作失败（PUT 或回读失败）只把 `hydration` 置 `error` + 记 `errorMessage`，
 * **保留服务端旧值**（值字段一律不从本地推演）——页面据此提示并给「重试」按钮。
 *
 * 红线提醒（架构文档 §一 红线 #4：API Key 只存后端）：本 store 里的 `llm` 是**脱敏视图**
 * （只有 `hasApiKey` 布尔值），`llmKeyDraft` 是内存草稿（刷新即失效，绝不落前端存储），
 * 前端不写 localStorage / IndexedDB，也不直连任何外部 API。
 *
 * Day 2 · R3 边界：API 管理（端点 / Key / 模型 + 测试连接）归仓库管理页（PRD v2.4/7.3）——
 * `llm` / `llmKeyDraft` 形状**原样保留**（归属由 D3 的 vault store 接管后再定）。
 */

import { create } from 'zustand'

import { apiRequest, toApiError } from '@/api/client'
import type { ApiRequestBody } from '@/api/client'

/** 归档策略三档（PRD §7.4：全局唯一生效；与后端 `archivePolicy` 枚举一一对应）。 */
export type ArchivePolicy = 'auto' | 'ask' | 'never'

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

/** LLM 全局接入配置（脱敏视图；OpenAI 兼容端点，默认 DeepSeek）。 */
export interface LlmConfig {
  /** 端点基址，如 `https://api.deepseek.com`。 */
  baseUrl: string
  /** 模型名，如 `deepseek-flash`。 */
  model: string
  /** 是否已在**后端**配置过 Key（前端只拿布尔值，永远不拿明文）。 */
  hasApiKey: boolean
}

/** `PUT /api/system/config` 的请求体类型（直接取自 OpenAPI 契约，契约漂移即编译报错）。 */
type AppConfigPatch = ApiRequestBody<'/api/system/config', 'put'>

/**
 * 设置 store 形状。
 *
 * ⚠️ `llm` / `llmKeyDraft` / `setLlmKeyDraft` 是 R4 就有的形状，**保持不变**
 * （API 管理 UI 归仓库管理页，D3 实装时再迁移）。
 */
export interface SettingsStore {
  /** LLM 全局配置（脱敏展示；改配置走仓库管理页）。 */
  llm: LlmConfig
  /** LLM Key 输入草稿（仅内存：刷新即失效，绝不落前端存储）。 */
  llmKeyDraft: string
  /** 写入 Key 草稿（当前设置页无该输入框，保留形状供 D3 vault 页接管）。 */
  setLlmKeyDraft: (value: string) => void

  /** 归档策略（PRD §7.4，初值 = 服务端值）。 */
  archivePolicy: ArchivePolicy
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
}

/** 未配置时的默认形状（不猜用户环境）。 */
const INITIAL_LLM_CONFIG: LlmConfig = {
  baseUrl: '',
  model: '',
  hasApiKey: false,
}

/** 归档策略默认档（与后端 `archive_policy` 默认值一致：ask）。 */
export const DEFAULT_ARCHIVE_POLICY: ArchivePolicy = 'ask'

/** 生成参数默认档（与后端 `GenerationConfig` 默认值一致：8192 = PRD v2.10 默认）。 */
export const DEFAULT_GENERATION: GenerationConfig = {
  consoleMaxTokens: 8192,
  npcMaxTokens: 8192,
}

/** 服务端脱敏配置里本 store 消费的三个字段。 */
type SettingsSnapshot = Pick<SettingsStore, 'llm' | 'archivePolicy' | 'generation'>

export const useSettingsStore = create<SettingsStore>()((set) => {
  /** 投影公开契约 → store 形状（唯一映射点；字段改名由 schema.d.ts 编译期兜住）。 */
  const project = (config: {
    llm: { global: LlmConfig }
    archivePolicy: ArchivePolicy
    generation: GenerationConfig
  }): SettingsSnapshot => ({
    llm: {
      baseUrl: config.llm.global.baseUrl,
      model: config.llm.global.model,
      hasApiKey: config.llm.global.hasApiKey,
    },
    archivePolicy: config.archivePolicy,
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
    llm: INITIAL_LLM_CONFIG,
    llmKeyDraft: '',
    setLlmKeyDraft: (value) => {
      set({ llmKeyDraft: value })
    },
    archivePolicy: DEFAULT_ARCHIVE_POLICY,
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
    setArchivePolicy: (value) => writeThenRefresh({ archivePolicy: value }),
    setGeneration: (partial) => writeThenRefresh({ generation: partial }),
  }
})
