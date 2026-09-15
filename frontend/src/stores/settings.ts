/**
 * 设置模块 store（**占位形状，Day 2 实装**）。
 *
 * 本轮只定形状、不接任何真实逻辑（设置页的输入框与按钮全部 disabled 占位）。
 * 字段与后端 `backend/app/core/config.py` 的持久化配置一一对应。
 *
 * 红线提醒（架构文档 §一 红线 #4：API Key 只存后端）：
 * - 前端输入框里的内容是**内存草稿**（`llmKeyDraft`），提交后经 8756 交后端落盘；
 * - 前端不写 localStorage / IndexedDB，也不直连任何外部 API。
 *
 * Day 2 落地点：
 * 1) 持久化：后端 config.py 落用户数据目录；前端启动时拉回**脱敏**配置（不回传 Key 明文），
 *    页面按 `hasApiKey` 渲染「已配置」态；
 * 2) 探活：设置页「测试连接」→ 后端 probe 接口（LLMClient）→ 秒级返回错误码，
 *    前端按 `API_ERROR_CODES` 分支提示；
 * 3) 双模式：PRD F-01-4 的「全局 API / 分页面 API」在 store 里表现为
 *    `llm.global` + `llm.overrides`（本轮先只定义 global）。
 */

import { create } from 'zustand'

/** LLM 全局接入配置（OpenAI 兼容端点，默认 DeepSeek）。 */
export interface LlmConfig {
  /** 端点基址，如 `https://api.deepseek.com`。 */
  baseUrl: string
  /** 模型名，如 `deepseek-chat`。 */
  model: string
  /** 是否已在**后端**配置过 Key（前端只拿布尔值，永远不拿明文）。 */
  hasApiKey: boolean
}

/** 设置 store 形状。 */
export interface SettingsStore {
  /** LLM 全局配置（展示口径；改配置走 Day 2 的表单提交）。 */
  llm: LlmConfig
  /** LLM Key 输入草稿（仅内存：刷新即失效，绝不落前端存储）。 */
  llmKeyDraft: string
  /** 写入 Key 草稿（Day 2 由设置页输入框 onChange 调用）。 */
  setLlmKeyDraft: (value: string) => void
  // Day 2 扩展位（本轮故意不定义，避免留下空实现）：
  //   testLlmConnection: () => Promise<ProbeOutcome>   —— 调后端 probe 探活
  //   hydrateFromBackend: () => Promise<void>          —— 启动时拉脱敏配置
}

/** 未配置时的默认形状（不猜用户环境，全部留空）。 */
const INITIAL_LLM_CONFIG: LlmConfig = {
  baseUrl: '',
  model: '',
  hasApiKey: false,
}

export const useSettingsStore = create<SettingsStore>()((set) => ({
  llm: INITIAL_LLM_CONFIG,
  llmKeyDraft: '',
  setLlmKeyDraft: (value) => {
    set({ llmKeyDraft: value })
  },
}))
