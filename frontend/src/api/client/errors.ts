/**
 * 前端统一错误码表与错误对象（架构文档 §2.2 通信协议）。
 *
 * 设计取舍：
 * - **错误码是字符串字面量联合**（`as const` 表 + `keyof typeof`），不是 TS enum
 *   （tsconfig 开了 `erasableSyntaxOnly`；enum 有运行时产物，且不利于类型收窄）。
 * - `ApiError` 把「码 / HTTP 状态 / 原始细节 / 底层异常」聚合在一个对象里，
 *   UI 只需要 `error.code` 决定提示文案，不必自己嗅探 `Error.message`。
 * - 所有错误最终都由 `toApiError()` 归一：**跨边界进来的值一律当 unknown 处理**
 *   （fetch 抛的可能是 DOMException、TypeError，也可能是别的实现抛的怪东西）。
 * - **后端顶层 `errorCode` → 前端 `ApiErrorCode`** 走 `BACKEND_ERROR_CODE_MAP`
 *   （Day 2 R2 接线）：后端错误体形状是顶层 `{errorCode, message}`（不套 `detail`
 *   外壳，见 `backend/app/api/modules/{system,llm}.py`），未命中的 code 回落 `HTTP_ERROR`。
 *
 * ⚠️ 本文件被 `scripts/smoke-sse.mjs` / `scripts/smoke-health-poll.mjs` 用
 *    Node 24 原生 type stripping 直接加载，因此**不得**引入任何运行时依赖
 *    （尤其是 `@/` 别名，Node 解析不了）。
 */

/** 错误码表：code → 中文释义（默认 message）。新增 code 必须同步此表。 */
export const API_ERROR_CODES = {
  /** 后端不可达 / 网络异常：连接被拒（sidecar 尚未就绪）、连接中断、代理失败等。 */
  BACKEND_UNREACHABLE: '后端不可达（服务未就绪或网络异常）',
  /** HTTP 状态错误：非 2xx 响应（4xx/5xx）。 */
  HTTP_ERROR: '后端返回了错误状态',
  /** 超时：超过 `timeoutMs` 仍未拿到响应。 */
  TIMEOUT: '请求超时',
  /** 主动中断：调用方通过 AbortSignal 取消（组件卸载、用户点取消）。 */
  ABORTED: '请求已被主动中断',
  /** SSE 断开：EventSource 触发 error（含服务端关闭、网络抖动、重连中）。 */
  SSE_DISCONNECTED: 'SSE 连接已断开',
  /** 响应体不可解析：2xx 但 body 不是合法 JSON（契约/代理层异常）。 */
  INVALID_RESPONSE: '响应体不是合法 JSON',
  /** 调用方参数有误（如路径参数缺失）——前端 bug，不是后端故障，不可重试。 */
  CLIENT_MISUSE: '调用方参数有误',
  /**
   * LLM 端点未配置（Day 2 R2）：分页面模式下该页没有端点配置，或端点缺 API Key。
   * 后端**绝不静默回退**到全局配置（架构文档 §4.2），前端据此提示去仓库管理页配置。
   */
  LLM_NOT_CONFIGURED: 'LLM 端点未配置，请前往仓库管理页面检查',
  /** LLM 鉴权失败（后端 `LLM_INVALID_KEY`）：API Key 无效 / 已失效 / 被吊销。 */
  LLM_INVALID_KEY: 'LLM API Key 无效或已失效，请前往仓库管理页面检查',
  /** LLM 余额或额度不足（后端 `LLM_INSUFFICIENT_BALANCE`）：需充值或更换 Key。 */
  LLM_INSUFFICIENT_BALANCE: 'LLM 账户余额 / 额度不足，请前往仓库管理页面检查',
  /** LLM 上游网络不通（后端 `LLM_NETWORK_ERROR`）：连接被拒 / DNS 失败 / 超时。 */
  LLM_NETWORK_ERROR: 'LLM 上游网络异常（连接失败或超时），请检查网络后重试',
  /** LLM 上游其它错误（后端 `LLM_UPSTREAM_ERROR`）：429、5xx 或响应结构异常。 */
  LLM_UPSTREAM_ERROR: 'LLM 上游服务返回错误，请稍后重试',
  /**
   * 任务不存在（Day 2 R3 后端 `TASK_NOT_FOUND`）：id 未知 / 已被内存上限（32 条）逐出 /
   * 后端进程重启过（统一任务模型是**进程内存态**，重启不持久化）。
   */
  TASK_NOT_FOUND: '任务不存在或已过期，请重新发起',
  /**
   * 任务参数非法（Day 2 R3 后端 `TASK_INVALID`）：任务类型不在枚举内，或 params 形状
   * 不符合该类型（如 chat 的 messages 为空、demo_progress 的 stages 为空数组）。
   */
  TASK_INVALID: '任务参数非法（任务类型或参数形状不支持）',
  /** 档案不存在（D4R3 `PROFILE_NOT_FOUND`）：删除 / 切换目标已不存在。 */
  PROFILE_NOT_FOUND: '模组档案不存在，请刷新列表后重试',
  /** 档案有进行中任务（D4R3 `PROFILE_BUSY`）：禁止删除正在写入的档案。 */
  PROFILE_BUSY: '该档案有进行中的任务，暂时不能删除',
  SESSION_CONFLICT: '会话已更新或任务仍在进行',
  /**
   * 尚未选择模组档案（`PROFILE_REQUIRED`，幕间包 E 补一等码）：总控台 / 模组库检索 /
   * 模组投喂等档案级功能在无激活档案时返回 409。前端据此提示去左上角选择或创建档案。
   * ⛔ 不进 `RETRYABLE_CODES`——没选档案不是抖动，重试只会拿到同一个 409。
   */
  PROFILE_REQUIRED: '尚未选择模组档案，请先在左上角选择或创建档案',

  // D4R4 检索 / 语料层（均不进 RETRYABLE_CODES）
  RETRIEVAL_INVALID: '检索请求参数非法，请检查查询词、条数与检索范围',
  DICT_INVALID: '叙事化重写请求参数非法，请检查输入文本与提示内容',
  NOT_IMPLEMENTED: '该功能尚未实装',
  CORPUS_NOT_FOUND: '全局知识库语料缺失或损坏，请重新安装应用',

  // D5R1 全局预设 NPC 库（`/api/presets` 面；两者均不进 RETRYABLE_CODES）
  PRESET_INVALID: '预设人物内容非法（JSON 损坏 / spec 不符 / 名字为空 / 立绘格式或体积超限）',
  PRESET_NOT_FOUND: '预设人物不存在或已被删除，请刷新列表后重试',
  // D5R2 备团页模组上传（`/api/modules` 面；⛔ 不进 RETRYABLE_CODES——上传体非法不是抖动）
  MODULE_UPLOAD_INVALID:
    '模组文件不符合上传要求：仅支持 .txt / .docx / .pdf，解码后体积须在 1B ~ 50MB 之间',
  MODULE_NOT_FOUND: '归档区没有此模组，请先完成模组投喂',
  CANDIDATES_INVALID: '候选清单更新非法，请刷新后重试',
  CANDIDATES_NOT_CONFIRMED: '请先确认出场人格并选择目标角色',
  MODULE_REVISION_CHANGED: '模组原文或确认结果已更新，请重新确认当前阶段',
  MEMORY_POINTS_INVALID: '记忆点请求或更新非法，请刷新后重试',
  CHARACTER_NOT_FOUND: '候选角色不存在或未被选为目标角色，请刷新列表',

  NPC_ALREADY_ASSEMBLED: '已存在同名 NPC',
  NPC_NOT_FOUND: 'NPC 不存在或立绘文件缺失，请刷新列表',
  POINT_NOT_FOUND: '记忆点不存在或已被删除，请刷新列表',
  NPC_POINTS_READ_ONLY: '全知人格不支持编辑记忆点',
  PORTRAIT_INVALID_FORMAT: '立绘格式或内容非法，仅支持 png / jpeg / webp 且不超过 5 MB',
} as const

/** 统一错误码。 */
export type ApiErrorCode = keyof typeof API_ERROR_CODES

/**
 * 可安全重试的错误码（前端轮询/重连用；业务型错误不在此列）。
 *
 * ⚠️ 五个 `LLM_*` 码**故意不在**本表里（Day 2 R2 定案）：配置缺失 / Key 失效 /
 * 余额不足 / 上游错误重试都不会自愈，只会刷出一串同样的失败；网络类
 * `LLM_NETWORK_ERROR` 的重试**已由后端 LLMClient 内部完成**（≤2 次指数退避），
 * 前端再套一层只会放大上游压力。
 *
 * ⚠️ 两个任务层码（`TASK_NOT_FOUND` / `TASK_INVALID`，Day 2 R3）同样**不在**本表：
 * 任务 id 过期（内存态任务表 / 重启不持久化）与参数非法都不是抖动，重试只会拿到同样的结果。
 */
const RETRYABLE_CODES: ReadonlySet<ApiErrorCode> = new Set<ApiErrorCode>([
  'BACKEND_UNREACHABLE',
  'TIMEOUT',
  'SSE_DISCONNECTED',
])

/** `ApiError` 构造入参。 */
export interface ApiErrorInit {
  /** 错误码（决定 UI 文案分支）。 */
  code: ApiErrorCode
  /** 覆盖默认文案；省略则用 `API_ERROR_CODES[code]`。 */
  message?: string
  /** HTTP 状态码（仅 `HTTP_ERROR` 有）。 */
  httpStatus?: number
  /** 原始细节（错误响应体片段、SSE readyState 等），仅用于开发自检展示。 */
  detail?: string
  /** 底层异常（保留原始栈）。 */
  cause?: unknown
}

/** 前端统一错误对象：api 层所有失败都抛它，UI 据此分支。 */
export class ApiError extends Error {
  readonly code: ApiErrorCode
  readonly httpStatus: number | undefined
  readonly detail: string | undefined

  constructor(init: ApiErrorInit) {
    super(init.message ?? API_ERROR_CODES[init.code], { cause: init.cause })
    this.name = 'ApiError'
    this.code = init.code
    this.httpStatus = init.httpStatus
    this.detail = init.detail
  }

  /** 该错误是否值得自动重试（轮询、SSE 重连用）。 */
  get retryable(): boolean {
    return RETRYABLE_CODES.has(this.code)
  }
}

/** 运行时类型守卫：判断任意值是否为本模块产出的 `ApiError`。 */
export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError
}

/**
 * 后端错误响应体的**结构化子集**（顶层 camelCase）。
 *
 * 完整契约见 `backend/app/api/modules/system.py` 的 `ApiErrorResponse` /
 * `llm.py` 的 422 响应（都随 gen-api 进 `schema.d.ts`）；这里只需要前端做映射用的
 * 两个字段，因此声明成子集而不是 `any`，避免把整包后端 body 灌进 UI。
 */
export interface BackendErrorBody {
  /** 机器可读错误码，如 `LLM_INVALID_KEY` / `CONFIG_INVALID` / `PROFILE_EXISTS`。 */
  errorCode: string
  /** 中文说明（后端已保证不含任何凭据明文）。 */
  message?: string
}

/**
 * 后端 `errorCode` → 前端 `ApiErrorCode` 的映射表（Day 2 R2 接线）。
 *
 * 只列前端**需要单独分支**的后端码（当前 = 五个 `LLM_*`）；其余后端码
 * （`CONFIG_INVALID` / `PROFILE_*` 等）没有专属前端码，按 `toApiError()` 的约定
 * **回落 `HTTP_ERROR`**——消息文本仍用后端给的中文说明，用户不会看到裸状态码。
 */
const BACKEND_ERROR_CODE_MAP: Readonly<Record<string, ApiErrorCode>> = {
  LLM_NOT_CONFIGURED: 'LLM_NOT_CONFIGURED',
  LLM_INVALID_KEY: 'LLM_INVALID_KEY',
  LLM_INSUFFICIENT_BALANCE: 'LLM_INSUFFICIENT_BALANCE',
  LLM_NETWORK_ERROR: 'LLM_NETWORK_ERROR',
  LLM_UPSTREAM_ERROR: 'LLM_UPSTREAM_ERROR',
  // Day 2 R3 统一任务模型（/api/tasks）
  TASK_NOT_FOUND: 'TASK_NOT_FOUND',
  TASK_INVALID: 'TASK_INVALID',
  // D4R3 档案删除（均不进入 RETRYABLE_CODES）
  PROFILE_NOT_FOUND: 'PROFILE_NOT_FOUND',
  PROFILE_BUSY: 'PROFILE_BUSY',
  SESSION_CONFLICT: 'SESSION_CONFLICT',
  // 幕间包 E：无激活档案 409（一等码；⛔ 同样不进 RETRYABLE_CODES）
  PROFILE_REQUIRED: 'PROFILE_REQUIRED',
  // D4R4 检索 / 语料层
  RETRIEVAL_INVALID: 'RETRIEVAL_INVALID',
  DICT_INVALID: 'DICT_INVALID',
  NOT_IMPLEMENTED: 'NOT_IMPLEMENTED',
  CORPUS_NOT_FOUND: 'CORPUS_NOT_FOUND',
  // D5R1 全局预设 NPC 库（`/api/presets` 面；⛔ 同样不进 RETRYABLE_CODES）
  PRESET_INVALID: 'PRESET_INVALID',
  PRESET_NOT_FOUND: 'PRESET_NOT_FOUND',
  // D5R2 备团页模组上传（`/api/modules` 面）
  MODULE_UPLOAD_INVALID: 'MODULE_UPLOAD_INVALID',
  MODULE_NOT_FOUND: 'MODULE_NOT_FOUND',
  CANDIDATES_INVALID: 'CANDIDATES_INVALID',
  CANDIDATES_NOT_CONFIRMED: 'CANDIDATES_NOT_CONFIRMED',
  MODULE_REVISION_CHANGED: 'MODULE_REVISION_CHANGED',
  MEMORY_POINTS_INVALID: 'MEMORY_POINTS_INVALID',
  CHARACTER_NOT_FOUND: 'CHARACTER_NOT_FOUND',

  NPC_ALREADY_ASSEMBLED: 'NPC_ALREADY_ASSEMBLED',
  NPC_NOT_FOUND: 'NPC_NOT_FOUND',
  POINT_NOT_FOUND: 'POINT_NOT_FOUND',
  NPC_POINTS_READ_ONLY: 'NPC_POINTS_READ_ONLY',
  PORTRAIT_INVALID_FORMAT: 'PORTRAIT_INVALID_FORMAT',
}

/**
 * 运行时守卫：把任意值识别成后端顶层错误体。
 *
 * 判定条件 = 「对象 + 非空字符串 `errorCode`」——后端错误体形状唯一（顶层
 * `{errorCode, message}`），因此命中即认定；`message` 非字符串时按缺省处理。
 */
export function readBackendErrorBody(value: unknown): BackendErrorBody | undefined {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) {
    return undefined
  }
  const record = value as Record<string, unknown>
  const errorCode = record.errorCode
  if (typeof errorCode !== 'string' || errorCode === '') {
    return undefined
  }
  const message = record.message
  return { errorCode, message: typeof message === 'string' && message !== '' ? message : undefined }
}

/**
 * 后端 `errorCode` → 前端 `ApiErrorCode`（**未命中回落 `HTTP_ERROR`**）。
 *
 * @param errorCode 后端顶层 `errorCode` 原值
 */
export function mapBackendErrorCode(errorCode: string): ApiErrorCode {
  return BACKEND_ERROR_CODE_MAP[errorCode] ?? 'HTTP_ERROR'
}

/**
 * 把任意值归一成 `ApiError`（跨边界值的唯一入口）。
 *
 * @param value 任意捕获到的值（`catch (e)` 里的是 `unknown`）
 * @param fallbackCode 无法识别时采用的错误码
 * @param fallbackMessage 可选的自定义兜底文案
 */
export function toApiError(
  value: unknown,
  fallbackCode: ApiErrorCode,
  fallbackMessage?: string,
): ApiError {
  if (isApiError(value)) {
    return value
  }

  // 后端顶层错误体（Day 2 R2）：按 errorCode 映射到前端码；未命中回落 HTTP_ERROR。
  const backendError = readBackendErrorBody(value)
  if (backendError !== undefined) {
    const code = mapBackendErrorCode(backendError.errorCode)
    return new ApiError({
      code,
      message: code === 'NPC_ALREADY_ASSEMBLED' ? API_ERROR_CODES[code] : backendError.message ?? fallbackMessage ?? API_ERROR_CODES[code],
      detail: backendError.errorCode,
      cause: value,
    })
  }

  const message = fallbackMessage ?? (value instanceof Error ? value.message : String(value))
  return new ApiError({ code: fallbackCode, message, cause: value })
}

// ---------------------------------------------------------------------------
// Day 2 · R2 已接线：LLM 层错误码（三步全部落地）
// ---------------------------------------------------------------------------
// 架构文档 §4.2：LLMClient 适配层对「API 未配置 / Key 探活失败 / 余额不足 / 网络异常 /
// 上游错误」返回**五个明确错误码**，前端据此弹红色告警「API配置不可用，请前往仓库管理
// 页面检查」（PRD 待确认 #30）。三步接线（本文件内全部完成）：
//   ① API_ERROR_CODES 补五个 `LLM_*`（中文释义）；
//   ② toApiError() 经 BACKEND_ERROR_CODE_MAP 把后端顶层 errorCode 映射成 ApiErrorCode，
//      未命中回落 HTTP_ERROR；
//   ③ 五者均**不在** RETRYABLE_CODES。
//
// 后端唯一口径：`backend/app/core/llm/errors.py`（五码常量 + 分类函数），
// HTTP 门面 `backend/app/api/modules/llm.py`（POST /api/llm/probe 恒 200）。
//
// ⏭️ 留给后续轮次的消费点（本轮⛔ 不改这些文件）：
//   - vault 页（D3）消费 `POST /api/llm/probe` 的 `ProbeResult`：`ok=false` 时按
//     `errorCode` 分支渲染失败原因（探活失败**不是** HTTP 错误，不会走到本文件的
//     HTTP 错误通道）。
//
// Day 2 · R3 已接线（同一套三步）：`API_ERROR_CODES` 补 `TASK_NOT_FOUND` / `TASK_INVALID`
// 两个任务层错误码，`BACKEND_ERROR_CODE_MAP` 同步映射——两者同样**不进** `RETRYABLE_CODES`
// （任务 id 过期 / 参数非法重试都不会自愈）。接线点见 `client/http.ts` 的 4xx 分支：
// 已解析的后端错误体交给 `toApiError(body, 'HTTP_ERROR')`，命中本表即按码分支、未命中回落
// `HTTP_ERROR`（消息文本仍用后端给的中文说明）。
