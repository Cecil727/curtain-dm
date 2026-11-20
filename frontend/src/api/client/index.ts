/**
 * api client 统一出口（架构文档 §三：`frontend/src/api/` = schema.d.ts + fetch/SSE 封装）。
 *
 * 分层（每层只做一件事，互不越界）：
 *   errors.ts —— 错误码表 + `ApiError`（跨边界值的唯一归一入口）
 *   http.ts   —— 类型化 fetch（契约泛型来自 `schema.d.ts` 的 `paths`）
 *   sse.ts    —— EventSource 生命周期封装（事件订阅 / 错误回调 / 主动关闭）
 *   poll.ts   —— 有界退避轮询（启动竞态用；时钟与休眠可注入）
 *
 * 用法（业务模块只 import 本文件，不直接 import 子模块）：
 *
 * ```ts
 * import { apiRequest, connectSse, isApiError, pollUntilReady } from '@/api/client'
 *
 * // 1) 常规请求：返回值类型由契约推导，无需手写
 * const health = await apiRequest('get', '/api/health')
 *
 * // 2) SSE：订阅命名事件 + 主动关闭
 * const conn = connectSse('http://127.0.0.1:8756/api/tasks/1/events', {
 *   onEvent: ({ event, data }) => console.log(event, data),
 *   onError: (error) => console.warn(error.code, error.message),
 * }, { events: ['progress', 'done'] })
 * conn.close()
 *
 * // 3) 启动期轮询：首帧 loading → 就绪 / 超时
 * const outcome = await pollUntilReady({
 *   attempt: (signal) => apiRequest('get', '/api/health', { signal, timeoutMs: 3000 }),
 *   timeoutMs: 30_000,
 * })
 * ```
 */

export { API_ERROR_CODES, ApiError, isApiError, toApiError } from './errors.ts'
export type { ApiErrorCode, ApiErrorInit } from './errors.ts'
export { dismissLlmSetupIssue, reportLlmSetupIssue, useLlmSetupStore } from './llm-setup.ts'
export type { LlmSetupIssue } from './llm-setup.ts'

export { DEFAULT_TIMEOUT_MS, apiRequest } from './http.ts'
export type {
  ApiMethod,
  ApiOperation,
  ApiPath,
  ApiPathParams,
  ApiQuery,
  ApiRequestBody,
  ApiRequestOptions,
  ApiSuccessBody,
} from './http.ts'

export { DEFAULT_CONNECT_TIMEOUT_MS, connectSse } from './sse.ts'
export type { SseConnection, SseEvent, SseHandlers, SseOptions } from './sse.ts'

export {
  DEFAULT_BACKOFF_FACTOR,
  DEFAULT_INITIAL_INTERVAL_MS,
  DEFAULT_MAX_INTERVAL_MS,
  pollUntilReady,
} from './poll.ts'
export type { PollOptions, PollOutcome, PollRetryInfo } from './poll.ts'
