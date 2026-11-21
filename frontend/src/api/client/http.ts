/**
 * 类型化 fetch 封装（架构文档 §2.2：REST JSON = OpenAPI 契约，Pydantic 为单一事实来源）。
 *
 * 类型从哪来：`schema.d.ts`（openapi-typescript 生成物）导出的 `paths`。
 * 调用方只写**字面量路径 + 方法**，请求体/查询参数/响应体类型全部由编译器推导：
 *
 * ```ts
 * const health = await apiRequest('get', '/api/health')          // HealthResponse
 * const task = await apiRequest('post', '/api/tasks', { body: { kind: 'corpus' } })
 * ```
 *
 * 契约漂移的处置方式：后端改 Pydantic 模型 → 重跑 gen-api → **本文件与调用点编译期报错**
 * （正是 R3 契约流水线的目的），而不是运行时静默拿到错形状的数据。
 *
 * 运行时取值来源统一走 `api/base.ts` 的 `apiUrl()`：dev 相对路径 + Vite 代理，
 * 生产直连 `127.0.0.1:8756`（⛔ 前端禁止直连任何外部 API）。
 *
 * ⚠️ 本文件被 `scripts/smoke-health-poll.mjs` 用 Node 24 原生 type stripping 直接加载：
 *  - 运行时 import 一律用**带 .ts 后缀的相对路径**（Node ESM 不解析无后缀、不认 `@/` 别名）；
 *  - 类型 import 用 `import type`（type stripping 直接擦除，别名不参与运行时解析）。
 */

import type { paths } from '@/api/schema'

import { apiUrl } from '../base.ts'
import {
  API_ERROR_CODES,
  ApiError,
  readBackendErrorBody,
  toApiError,
} from './errors.ts'
import type { ApiErrorCode, BackendErrorBody } from './errors.ts'
import { reportLlmSetupIssue } from './llm-setup.ts'

/** 单次请求默认超时（ms）。轮询等场景请在调用点传更小的 `timeoutMs`。 */
export const DEFAULT_TIMEOUT_MS = 15_000

/** 错误 `detail` 保留的最大字符数（避免把整页 HTML 错误页灌进 UI/日志）。 */
const MAX_DETAIL_LENGTH = 2_000

/** 契约里被支持的 HTTP 方法（`schema.d.ts` 的 path item 只会出现这些）。 */
type HttpMethod = 'get' | 'post' | 'put' | 'patch' | 'delete'

/** schema 里全部路径（字面量联合）。 */
export type ApiPath = keyof paths

/**
 * 某路径**真实存在**的方法。
 *
 * `schema.d.ts` 对不存在的方法写成 `put?: never`，所以必须剔除 `never`——
 * 否则 `apiRequest('put', '/api/health')` 这种明显错误能通过类型检查。
 */
export type ApiMethod<P extends ApiPath> = {
  [M in Extract<keyof paths[P], HttpMethod>]: NonNullable<paths[P][M]> extends never ? never : M
}[Extract<keyof paths[P], HttpMethod>]

/** 某路径某方法的 operation 对象（含 parameters / requestBody / responses）。 */
export type ApiOperation<
  P extends ApiPath,
  M extends ApiMethod<P>,
> = NonNullable<paths[P][M]>

/** 把 `never` 归一成 `void`（无响应体/无请求体的端点用 void 表达，而不是 never）。 */
type AsVoid<T> = [T] extends [never] ? void : T

/**
 * 单个状态码键是否属于 2xx。
 *
 * ⚠️ 坑：openapi-typescript 把 `"200"` 生成为**数字字面量键** `200`（`operations` 接口里），
 * 而 `"2XX"` 之类的通配键仍是字符串——两种情况都要认，否则响应体类型会静默退化成 `void`。
 */
type IsSuccessStatus<S> = S extends string
  ? S extends `2${string}`
    ? true
    : false
  : S extends number
    ? `${S}` extends `2${string}`
      ? true
      : false
    : false

/** 从 `responses` 里挑出 2xx 的键（`200` / `"2XX"` …）。 */
type SuccessStatusKey<Responses> = {
  [S in keyof Responses]: IsSuccessStatus<S> extends true ? S : never
}[keyof Responses]

/** 取某个 response 的 `application/json` 体类型。 */
type JsonBodyOf<Response> = Response extends { content: infer Content }
  ? Content extends Record<'application/json', infer Body>
    ? Body
    : never
  : never

/**
 * 成功响应体类型（2xx + `application/json`）。
 *
 * 无 2xx 定义或无 JSON 体（204 等）时退化为 `void`。
 */
export type ApiSuccessBody<P extends ApiPath, M extends ApiMethod<P>> = AsVoid<
  ApiOperation<P, M> extends { responses: infer Responses }
    ? JsonBodyOf<Responses[SuccessStatusKey<Responses>]>
    : never
>

/** 请求体类型（`requestBody` 的 `application/json`）；无请求体时退化为 `void`。 */
export type ApiRequestBody<P extends ApiPath, M extends ApiMethod<P>> = AsVoid<
  ApiOperation<P, M> extends { requestBody?: infer Body }
    ? NonNullable<Body> extends { content: infer Content }
      ? Content extends Record<'application/json', infer Json>
        ? Json
        : never
      : never
    : never
>

/** 查询参数类型（`parameters.query`）；无查询参数时为 `never`（传了就报错）。 */
export type ApiQuery<P extends ApiPath, M extends ApiMethod<P>> = AsVoid<
  ApiOperation<P, M> extends { parameters: { query?: infer Query } }
    ? NonNullable<Query>
    : never
>

/** 从路径模板 `"/api/tasks/{task_id}"` 里提取参数名 → `"task_id"`。 */
type PathParamNames<P extends string> = P extends `${string}{${infer Name}}${infer Rest}`
  ? Name | PathParamNames<Rest>
  : never

/** 路径参数表；路径里没有占位符时退化为 `never`（不允许随便传）。 */
export type ApiPathParams<P extends ApiPath> = AsVoid<
  Readonly<Record<PathParamNames<P>, string | number>>
>

/** `apiRequest` 的可选项。 */
export interface ApiRequestOptions<P extends ApiPath, M extends ApiMethod<P>> {
  /** 路径参数：替换路径模板里的 `{name}` 占位符。 */
  pathParams?: ApiPathParams<P>
  /** 查询参数（类型来自契约的 `parameters.query`）。 */
  query?: ApiQuery<P, M>
  /** 请求体（类型来自契约的 `requestBody`）。 */
  body?: ApiRequestBody<P, M>
  /** 外部中断信号（组件卸载、用户取消）。 */
  signal?: AbortSignal
  /** HTTP 缓存策略。 */
  cache?: RequestCache
  /** 单次请求超时（ms），默认 `DEFAULT_TIMEOUT_MS`。 */
  timeoutMs?: number
  /** 附加请求头。 */
  headers?: Readonly<Record<string, string>>
}

/** 组合信号的结果：外部中断 + 超时。 */
interface ComposedSignal {
  signal: AbortSignal
  /** 是否由本封装的超时定时器触发（用于把 AbortError 区分为 TIMEOUT） */
  timedOut: () => boolean
  cleanup: () => void
}

/** 运行时类型守卫：判断任意值是否是「字符串键的对象」（用于安全遍历查询参数）。 */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** 组合调用方信号与超时定时器；`cleanup` 必须放在 finally 里调用。 */
function composeSignal(external: AbortSignal | undefined, timeoutMs: number): ComposedSignal {
  const controller = new AbortController()
  let timedOut = false

  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)

  const onExternalAbort = (): void => {
    controller.abort()
  }

  if (external !== undefined) {
    if (external.aborted) {
      controller.abort()
    } else {
      external.addEventListener('abort', onExternalAbort, { once: true })
    }
  }

  return {
    signal: controller.signal,
    timedOut: () => timedOut,
    cleanup: () => {
      clearTimeout(timer)
      external?.removeEventListener('abort', onExternalAbort)
    },
  }
}

/** 归一 fetch 失败原因：主动中断 > 超时 > 后端不可达。 */
function failureCode(composed: ComposedSignal, external: AbortSignal | undefined): ApiErrorCode {
  if (external?.aborted === true) {
    return 'ABORTED'
  }
  return composed.timedOut() ? 'TIMEOUT' : 'BACKEND_UNREACHABLE'
}

/** 组装带上下文的 `ApiError`（保留 code 与底层 cause）。 */
function contextualError(
    code: ApiErrorCode,
    context: string,
    cause: unknown,
    extra?: { httpStatus?: number; detail?: string },
): ApiError {
  const base = toApiError(cause, code)
  return new ApiError({
    code,
    message: `${context}：${base.message}`,
    httpStatus: extra?.httpStatus,
    detail: extra?.detail,
    cause,
  })
}

/**
 * 尝试把错误响应体文本解析成**后端顶层错误体**（`{errorCode, message}`）。
 *
 * 门槛与 `readBackendErrorBody` 一致（对象 + 非空字符串 `errorCode`）：解析失败 /
 * 形状不符一律返回 `undefined`，调用方按普通 HTTP 错误处理（⛔ 不猜、不回显原始 HTML）。
 */
function tryParseBackendErrorBody(text: string): BackendErrorBody | undefined {
  if (text.trim() === '') {
    return undefined
  }
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return undefined
  }
  return readBackendErrorBody(parsed)
}

/** 把路径模板里的 `{name}` 替换为路径参数（缺失即调用方 bug → `CLIENT_MISUSE`）。 */
function fillPathParams(path: string, pathParams: unknown): string {
  return path.replace(/\{([^}]+)\}/g, (_match, rawName: string) => {
    const name = rawName.trim()
    if (!isRecord(pathParams)) {
      throw new ApiError({
        code: 'CLIENT_MISUSE',
        message: `${API_ERROR_CODES.CLIENT_MISUSE}：路径 ${path} 缺少路径参数 ${name}`,
      })
    }
    const value = pathParams[name]
    if (typeof value !== 'string' && typeof value !== 'number') {
      throw new ApiError({
        code: 'CLIENT_MISUSE',
        message: `${API_ERROR_CODES.CLIENT_MISUSE}：路径 ${path} 缺少路径参数 ${name}`,
      })
    }
    return encodeURIComponent(String(value))
  })
}

/** 追加查询参数（跳过 null/undefined；数组按重复键展开，对象的 String() 形式一律丢弃）。 */
function appendQuery(searchParams: URLSearchParams, query: unknown): void {
  if (!isRecord(query)) {
    return
  }

  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null) {
      continue
    }
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== undefined && item !== null) {
          searchParams.append(key, String(item))
        }
      }
      continue
    }
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      searchParams.append(key, String(value))
    }
  }
}

/** 拼出「基址 + 路径 + 查询串」。 */
function buildUrl(path: string, pathParams: unknown, query: unknown): string {
  const searchParams = new URLSearchParams()
  appendQuery(searchParams, query)
  const searchQuery = searchParams.toString()
  const search = searchQuery === '' ? '' : `?${searchQuery}`
  return apiUrl(`${fillPathParams(path, pathParams)}${search}`)
}

/**
 * 发起一次类型化请求，返回契约里的成功响应体。
 *
 * @param method HTTP 方法（必须是该路径在契约里真实存在的）
 * @param path 契约里的路径字面量，如 `'/api/health'`
 * @param options 路径参数 / 查询参数 / 请求体 / 中断信号 / 超时
 * @returns 2xx 响应体（无响应体的端点解析为 `undefined`，类型上是 `void`）
 * @throws ApiError 所有失败路径统一抛 `ApiError`，`code` 见 `errors.ts` 的码表
 */
export function apiRequest<P extends ApiPath, M extends ApiMethod<P>>(
  method: M, path: P, options: ApiRequestOptions<P, M> & { responseType: 'blob' },
): Promise<Blob>
export function apiRequest<P extends ApiPath, M extends ApiMethod<P>>(
  method: M, path: P, options?: ApiRequestOptions<P, M>,
): Promise<ApiSuccessBody<P, M>>
export async function apiRequest<P extends ApiPath, M extends ApiMethod<P>>(
  method: M,
  path: P,
  options: ApiRequestOptions<P, M> & { responseType?: 'blob' } = {},
): Promise<ApiSuccessBody<P, M> | Blob> {
  const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS
  const url = buildUrl(path, options.pathParams, options.query)
  const context = `${method.toUpperCase()} ${url}`
  const composed = composeSignal(options.signal, timeoutMs)

  try {
    const headers = new Headers()
    headers.set('Accept', 'application/json')
    for (const [key, value] of Object.entries(options.headers ?? {})) {
      headers.set(key, value)
    }

    const init: RequestInit = { method: method.toUpperCase(), headers, signal: composed.signal }
    if (options.cache !== undefined) init.cache = options.cache
    if (options.body !== undefined) {
      headers.set('Content-Type', 'application/json')
      init.body = JSON.stringify(options.body)
    }

    let response: Response
    try {
      response = await fetch(url, init)
    } catch (error) {
      throw contextualError(failureCode(composed, options.signal), `${context} 失败`, error)
    }

    if (response.ok && options.responseType === 'blob') {
      try {
        return await response.blob()
      } catch (error) {
        throw contextualError(failureCode(composed, options.signal), context + ' 读取图片失败', error)
      }
    }

    let text: string
    try {
      text = await response.text()
    } catch (error) {
      throw contextualError(failureCode(composed, options.signal), `${context} 读取响应失败`, error)
    }

    if (!response.ok) {
      // ⏭️ 接点（Day 2 R3 执行）：后端错误体是**顶层** `{errorCode, message}`——先按码映射
      // （命中 BACKEND_ERROR_CODE_MAP 则用专属码，如 TASK_NOT_FOUND / LLM_*），未命中回落
      // HTTP_ERROR，消息文本一律用后端给的中文说明（用户看不到裸状态码）。
      const backendBody = tryParseBackendErrorBody(text)
      if (backendBody !== undefined) {
        const mapped = toApiError(backendBody, 'HTTP_ERROR')
        reportLlmSetupIssue(mapped.code)
        throw new ApiError({
          code: mapped.code,
          message: mapped.code === 'NPC_ALREADY_ASSEMBLED' ? mapped.message : `${context}：${mapped.message}`,
          httpStatus: response.status,
          detail: mapped.detail ?? text.slice(0, MAX_DETAIL_LENGTH),
          cause: backendBody,
        })
      }
      throw new ApiError({
        code: 'HTTP_ERROR',
        httpStatus: response.status,
        message: `${context}：HTTP ${response.status} ${response.statusText}`,
        detail: text.slice(0, MAX_DETAIL_LENGTH),
      })
    }

    if (text.trim() === '') {
      // 断言依据：契约声明无响应体（204/空 body）时 `ApiSuccessBody` 就是 `void`，
      // 「空 body ⇔ void」这一事实在此处做类型投影（唯一的空 body 来源）。
      return undefined as ApiSuccessBody<P, M>
    }

    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch (error) {
      throw contextualError('INVALID_RESPONSE', `${context} 响应解析失败`, error, {
        detail: text.slice(0, MAX_DETAIL_LENGTH),
      })
    }

    // 断言依据：2xx + 合法 JSON 即认定与 `schema.d.ts` 契约一致——后端 Pydantic 模型
    // 是契约的单一事实来源（架构文档 §2.2）；本轮不做运行时 schema 校验（Day 2+ 若接
    // 不可信来源再引入校验层），类型不符由编译期而非运行期兜底。
    return parsed as ApiSuccessBody<P, M>
  } finally {
    composed.cleanup()
  }
}
