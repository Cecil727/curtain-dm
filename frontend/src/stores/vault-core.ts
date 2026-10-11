/**
 * 仓库管理页纯逻辑核心（D4R4，React 无关，Node type stripping 可直载）。
 *
 * 这里只放可独立测试的映射与构造：
 * - probe 五码 → 明确中文失败原因；
 * - corpus-meta → 只读展示字段；
 * - API 管理模式 / 端点 patch 构造；
 * - 检索 scope 分支与请求体校验。
 *
 * ⛔ 本文件不引入 React、Zustand、`@/` 别名或任何运行时依赖。
 */

/** LLM 双模式（与后端 `LlmMode` 同值）。 */
export type LlmMode = 'global' | 'per_page'

/** API 管理可操作的端点目标；`global` 是全局模式，`play` / `prepare` 是分页面模式。 */
export type VaultPageKey = 'global' | 'play' | 'prepare' | 'npc'

/** 检索范围（与 `/api/retrieval/search` 契约同值）。 */
export type RetrievalScope = 'global' | 'module' | 'npc'

/** 后端脱敏端点配置在前端的投影。 */
export interface PublicEndpoint {
  baseUrl: string
  model: string
  hasApiKey: boolean
}

/** 端点表单内存草稿；`apiKey` 永不落 localStorage / IndexedDB。 */
export interface EndpointDraft {
  baseUrl: string
  model: string
  apiKey: string
}

/** probe 结果投影。 */
export interface ProbeViewState {
  phase: 'idle' | 'loading' | 'success' | 'error'
  code: string | null
  message: string | null
  latencyMs: number | null
  reasoningModel?: boolean | null
}

/** probe 五码中文失败原因（文案与 errors.ts 既有五码口径一致）。 */
export const PROBE_ERROR_TEXT: Readonly<Record<string, string>> = {
  LLM_NOT_CONFIGURED: '尚未配置 API Key，请粘贴 Key 并保存后重试。',
  LLM_INVALID_KEY: 'API Key 无效或已失效，请检查后重新粘贴。',
  LLM_INSUFFICIENT_BALANCE: '账户余额或额度不足，请前往服务商控制台充值。',
  LLM_NETWORK_ERROR: '网络异常（连接失败或超时），请检查网络后重试。',
  LLM_UPSTREAM_ERROR: '上游服务返回错误，请稍后重试或检查 Base URL。',
}

/** DeepSeek 预制默认值（PRD §1.5）。 */
export const DEFAULT_DEEPSEEK_BASE_URL = 'https://api.deepseek.com'
export const DEFAULT_DEEPSEEK_MODEL = 'deepseek-flash'

/** 空端点草稿：默认 Base URL / 模型名预填，Key 保持为空。 */
export function defaultEndpointDraft(): EndpointDraft {
  return {
    baseUrl: DEFAULT_DEEPSEEK_BASE_URL,
    model: DEFAULT_DEEPSEEK_MODEL,
    apiKey: '',
  }
}

/** probe 结果 → UI 状态；成功固定显示绿勾语义与延迟。 */
export function probeResultToState(result: {
  ok: boolean
  errorCode?: string | null
  message?: string | null
  latencyMs: number
  reasoningModel?: boolean | null
}): ProbeViewState {
  if (result.ok) {
    return {
      phase: 'success',
      code: null,
      message: `连接成功，响应 ${String(result.latencyMs)} ms`,
      latencyMs: result.latencyMs,
      reasoningModel: result.reasoningModel ?? null,
    }
  }
  const code = result.errorCode ?? 'LLM_UPSTREAM_ERROR'
  return {
    phase: 'error',
    code,
    message: PROBE_ERROR_TEXT[code] ?? result.message?.trim() ?? `探活失败（${code}）`,
    latencyMs: result.latencyMs,
    reasoningModel: null,
  }
}

/** 数字千分位格式化（纯函数，避免依赖 ICU 区域差异）。 */
export function formatInteger(value: number): string {
  const safe = Number.isFinite(value) ? Math.trunc(value) : 0
  return String(safe).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

/** 可选计数格式化；null 显示「未提供」。 */
export function formatOptionalInteger(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? formatInteger(value) : '未提供'
}

/**
 * 构建时间展示（只取秒级，保留 UTC 标记，避免时区环境差异）。
 *
 * 后端 manifest / corpus_meta 是 ISO8601；解析不了时原样回显。
 */
export function formatBuiltAt(value: string): string {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})/.exec(value)
  return match === null ? value : `${match[1]} ${match[2]} UTC`
}

/** 只读信息页展示字段（数据源 = GET /api/retrieval/corpus-meta）。 */
export interface CorpusMetaView {
  corpusVersion: string
  docCountText: string
  chunkCountText: string
  builtAtText: string
  sourceStatement: string
  counters: readonly { label: string; value: string }[]
}

/** corpus-meta → 只读展示字段（唯一映射点）。 */
export function corpusMetaToView(meta: {
  corpusVersion: string
  docCount: number
  chunkCount: number
  builtAt: string
  sourceStatement: string
  navPageCount?: number | null
  aliasCount?: number | null
  spellMetaCount?: number | null
  navEdgesCount?: number | null
}): CorpusMetaView {
  return {
    corpusVersion: meta.corpusVersion,
    docCountText: formatInteger(meta.docCount),
    chunkCountText: formatInteger(meta.chunkCount),
    builtAtText: formatBuiltAt(meta.builtAt),
    sourceStatement: meta.sourceStatement,
    counters: [
      { label: '导航页', value: formatOptionalInteger(meta.navPageCount) },
      { label: '别名条目', value: formatOptionalInteger(meta.aliasCount) },
      { label: '法术元数据', value: formatOptionalInteger(meta.spellMetaCount) },
      { label: '导航边', value: formatOptionalInteger(meta.navEdgesCount) },
    ],
  }
}

/** 模式切换只发送 mode（省略 = 不变语义）。 */
export function buildModePatch(mode: LlmMode): { llm: { mode: LlmMode } } {
  return { llm: { mode } }
}

/**
 * 端点保存 patch。
 *
 * `apiKey` 为空串时字段整体省略 = 保持后端原 Key 不变；要清除须走
 * `buildClearKeyPatch()` 的显式空串。
 */
export function buildEndpointPatch(
  target: VaultPageKey,
  draft: EndpointDraft,
): {
  llm: {
    global?: { baseUrl: string; model: string; apiKey?: string }
    pages?: Record<string, { baseUrl: string; model: string; apiKey?: string }>
  }
} {
  const endpoint: { baseUrl: string; model: string; apiKey?: string } = {
    baseUrl: draft.baseUrl.trim(),
    model: draft.model.trim(),
  }
  const key = draft.apiKey.trim()
  if (key !== '') {
    endpoint.apiKey = key
  }
  if (target === 'global') {
    return { llm: { global: endpoint } }
  }
  return { llm: { pages: { [target]: endpoint } } }
}

/** 显式清除某端点 Key（后端空串语义 = 清除）。 */
export function buildClearKeyPatch(target: VaultPageKey): {
  llm: {
    global?: { apiKey: string }
    pages?: Record<string, { apiKey: string }>
  }
} {
  if (target === 'global') {
    return { llm: { global: { apiKey: '' } } }
  }
  return { llm: { pages: { [target]: { apiKey: '' } } } }
}

/** 校验端点草稿；返回中文错误或 null。 */
export function validateEndpointDraft(draft: EndpointDraft): string | null {
  const baseUrl = draft.baseUrl.trim()
  const model = draft.model.trim()
  if (baseUrl === '') {
    return 'Base URL 不能为空。'
  }
  if (!baseUrl.startsWith('http://') && !baseUrl.startsWith('https://')) {
    return 'Base URL 必须以 http:// 或 https:// 开头。'
  }
  if (model === '') {
    return '模型名不能为空。'
  }
  return null
}

/** 端点是否有未保存改动；Key 草稿非空也视为 dirty（因为服务端永不回显 Key）。 */
export function endpointDirty(server: PublicEndpoint | null, draft: EndpointDraft): boolean {
  if (server === null) {
    return true
  }
  return (
    server.baseUrl !== draft.baseUrl.trim() ||
    server.model !== draft.model.trim() ||
    draft.apiKey.trim() !== ''
  )
}

/** scope 分支判别（调用检索前的本地前置检查）。 */
export type ScopeDecision =
  | { kind: 'search' }
  | { kind: 'profile_required'; message: string }
  | { kind: 'placeholder'; message: string }

export function decideRetrievalScope(
  scope: RetrievalScope,
  activeProfile: string | null | undefined,
): ScopeDecision {
  if (scope === 'npc') {
    return { kind: 'placeholder', message: 'NPC 记忆点库建成后实装（D7）。' }
  }
  if (
    scope === 'module' &&
    (activeProfile === null || activeProfile === undefined || activeProfile.trim() === '')
  ) {
    return { kind: 'profile_required', message: '请先在左上角选择档案。' }
  }
  return { kind: 'search' }
}

/** 零命中提示：模组库合法空态与全局查询无结果分开口径。 */
export function emptyHitsText(scope: RetrievalScope): string {
  return scope === 'module' ? '模组库暂无内容。' : '无结果，建议换问法。'
}

/** 检索请求体构造 + 客户端前置校验。 */
export type RetrievalRequestResult =
  | {
      ok: true
      body: {
        query: string
        topK: number
        scope: RetrievalScope
        includeContext: boolean
      }
    }
  | { ok: false; message: string }

export function buildRetrievalRequest(
  query: string,
  topK: number,
  scope: RetrievalScope,
): RetrievalRequestResult {
  const trimmed = query.trim()
  if (trimmed === '') {
    return { ok: false, message: '请输入检索问题。' }
  }
  if (trimmed.length > 4000) {
    return { ok: false, message: '检索问题过长（最多 4000 字）。' }
  }
  if (!Number.isInteger(topK) || topK < 1 || topK > 20) {
    return { ok: false, message: 'Top-N 必须是 1..20 的整数。' }
  }
  return {
    ok: true,
    body: { query: trimmed, topK, scope, includeContext: false },
  }
}

/**
 * 后端检索错误码 → 运行时提示（没有专属码时返回 null，由 store 回落 ApiError 文案）。
 *
 * 幕间包 E：`PROFILE_REQUIRED` 改按一等码判定；第二参数（原 detail 嗅探用）保留为
 * `_detail` 只为兼容既有调用点（`stores/vault.ts` 本轮不在白名单内）。
 */
export function retrievalErrorText(code: string | null, _detail: string | null): string | null {
  if (code === 'CORPUS_NOT_FOUND') {
    return '语料缺失或损坏，请重新安装应用。'
  }
  if (code === 'RETRIEVAL_INVALID') {
    return '检索参数不合法，请检查查询词、Top-N 与检索范围。'
  }
  if (code === 'NOT_IMPLEMENTED') {
    return 'NPC 记忆点库建成后实装（D7）。'
  }
  if (code === 'PROFILE_REQUIRED') {
    return '请先在左上角选择档案。'
  }
  return null
}
