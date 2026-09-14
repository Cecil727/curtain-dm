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
} as const

/** 统一错误码。 */
export type ApiErrorCode = keyof typeof API_ERROR_CODES

/** 可安全重试的错误码（前端轮询/重连用；业务型错误不在此列）。 */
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

  const message = fallbackMessage ?? (value instanceof Error ? value.message : String(value))
  return new ApiError({ code: fallbackCode, message, cause: value })
}

// ---------------------------------------------------------------------------
// Day 2 扩展位：LLM 层错误码（本轮**只留位不实现**）
// ---------------------------------------------------------------------------
// 架构文档 §4.2：LLMClient 适配层对「API 未配置 / Key 探活失败」返回明确错误码，
// 前端据此弹红色告警「API配置不可用，请前往仓库管理页面检查」（PRD 待确认 #30）。
// Day 2 落地时按三步接：① 本表补三个 code（LLM_NOT_CONFIGURED / LLM_INVALID_KEY /
// LLM_INSUFFICIENT_BALANCE）；② 后端错误响应体带 error_code 字段（Pydantic 模型随
// gen-api 进 schema.d.ts），`toApiError()` 加「error_code → ApiErrorCode」映射表，
// 未命中回落 HTTP_ERROR；③ 三者**不加入** RETRYABLE_CODES（配置/额度问题重试无意义）。
