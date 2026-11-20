/**
 * SSE 封装（架构文档 §2.2：LLM 流式输出 / 长任务进度走 SSE，前端 EventSource 消费）。
 *
 * 职责边界：
 * - 只管「连接生命周期」——建立、事件派发、错误回调、主动关闭/中断、连接超时；
 * - **不管**业务事件语义（`event: token` / `event: done` / `event: progress` 由后端与
 *   调用方按契约约定），因此本轮后端还没有真实 SSE 端点也能先把封装立起来。
 *
 * ⚠️ 两个必须知道的 EventSource 特性（Day 2 接 LLM 流式时踩坑点）：
 *  1. **自动重连**：断线后浏览器会自己重连，无法关闭。所以「流正常结束」不能靠
 *     EventSource 的关闭事件判断——约定由后端在流末尾发一个终止事件（如 `event: done`），
 *     前端收到后调用返回的 `close()`。
 *  2. **无自定义请求头**：EventSource 不能带 Authorization 之类的头，所以鉴权必须放在
 *     后端（架构文档 §4.2：API Key 只存后端），前端只连本地 8756。
 *
 * ⚠️ 本文件被 `scripts/smoke-sse.mjs` 用 Node 24 原生 type stripping 直接加载：
 * 运行时 import 只能用带 `.ts` 后缀的相对路径，且不得引入 `@/` 别名。
 */

import { API_ERROR_CODES, ApiError, readBackendErrorBody } from './errors.ts'
import { reportLlmSetupIssue } from './llm-setup.ts'

/** 连接建立前等待 `onopen` 的默认上限（ms）。 */
export const DEFAULT_CONNECT_TIMEOUT_MS = 10_000

/**
 * `EventSource.readyState === 2` 即 CLOSED。
 *
 * 用字面量而不是 `EventSource.CLOSED`：静态常量在部分宿主实现里缺失
 * （Node 的原生 EventSource 就是如此），读它会抛 TypeError。
 */
const READY_STATE_CLOSED = 2

/** 派发给调用方的 SSE 事件（未命名事件的名称为 `'message'`）。 */
export interface SseEvent {
  /** 事件名（`event:` 字段；未写则为 `'message'`）。 */
  event: string
  /** 原始 `data` 文本（约定多为 JSON，由调用方按契约解析）。 */
  data: string
  /** 服务端 `lastEventId`（断点续传用，无则为空串）。 */
  lastEventId: string
}

/** 事件与生命周期回调（全部可选）。 */
export interface SseHandlers {
  /** 连接建立（收到 `onopen`；此时才说明后端真的开始推流了）。 */
  onOpen?: () => void
  /** 收到事件（含未命名 `message` 事件与 `events` 列表里的命名事件）。 */
  onEvent?: (event: SseEvent) => void
  /**
   * 错误回调。注意：EventSource 会自动重连，**非 CLOSED 态的 error 不代表终局**；
   * 终局（`readyState === CLOSED`）时 `error.detail` 会写明，调用方据此决定是否重试/提示。
   */
  onError?: (error: ApiError) => void
}

/** 连接可选项。 */
export interface SseOptions {
  /** 额外订阅的命名事件；未命名事件（`message`）始终订阅。 */
  events?: readonly string[]
  /** 连接超时（ms）：超时仍无 `onopen` 即判定失败并关闭。 */
  connectTimeoutMs?: number
  /** 主动中断信号：`abort()` 等价于 `close()`，并回调 `ABORTED`。 */
  signal?: AbortSignal
  /**
   * EventSource 实现注入（默认用全局 `EventSource`）。
   * 浏览器/WebView 用原生实现；Node 24 也内置 EventSource，冒烟脚本据此直接复用本封装。
   */
  createEventSource?: (url: string) => EventSource
}

/** 连接句柄：唯一需要保存的东西，`close()` 幂等。 */
export interface SseConnection {
  /** 主动关闭（不再重连、不再回调）。 */
  close: () => void
  /** 是否已关闭（含被外部中断）。 */
  readonly closed: boolean
}

/**
 * 建立一条 SSE 连接。
 *
 * @param url 完整 URL（生产为 `http://127.0.0.1:8756/...`；dev 经 Vite 代理时用同源相对地址）
 * @param handlers 事件与错误回调
 * @param options 命名事件列表 / 连接超时 / 中断信号 / EventSource 注入
 * @returns 连接句柄（务必在组件卸载时 `close()`，否则订阅泄漏）
 */
export function connectSse(
  url: string,
  handlers: SseHandlers = {},
  options: SseOptions = {},
): SseConnection {
  const connectTimeoutMs = options.connectTimeoutMs ?? DEFAULT_CONNECT_TIMEOUT_MS
  const factory = options.createEventSource ?? ((target: string) => new EventSource(target))
  const source = factory(url)

  let closed = false
  let opened = false

  const detach = (): void => {
    clearTimeout(connectTimer)
    options.signal?.removeEventListener('abort', onAbort)
  }

  const close = (): void => {
    if (closed) {
      return
    }
    closed = true
    detach()
    source.close()
  }

  const connection: SseConnection = {
    close,
    get closed(): boolean {
      return closed
    },
  }

  const fail = (code: 'TIMEOUT' | 'ABORTED' | 'SSE_DISCONNECTED', detail: string): void => {
    handlers.onError?.(
      new ApiError({ code, message: `${API_ERROR_CODES[code]}：${detail}`, detail }),
    )
  }

  const onAbort = (): void => {
    if (closed) {
      return
    }
    close()
    fail('ABORTED', url)
  }

  const connectTimer = setTimeout(() => {
    if (closed || opened) {
      return
    }
    close()
    fail('TIMEOUT', `${url} 在 ${connectTimeoutMs}ms 内未建立连接`)
  }, connectTimeoutMs)

  if (options.signal !== undefined) {
    if (options.signal.aborted) {
      onAbort()
      return connection
    }
    options.signal.addEventListener('abort', onAbort, { once: true })
  }

  const emit = (name: string, event: MessageEvent<unknown>): void => {
    const data = typeof event.data === 'string' ? event.data : String(event.data)
    if (name === 'error') {
      try {
        reportLlmSetupIssue(readBackendErrorBody(JSON.parse(data))?.errorCode)
      } catch {
        // The consumer still receives malformed error events through its normal path.
      }
    }
    handlers.onEvent?.({
      event: name,
      data,
      lastEventId: event.lastEventId,
    })
  }

  source.onopen = (): void => {
    if (closed) {
      return
    }
    opened = true
    clearTimeout(connectTimer)
    handlers.onOpen?.()
  }

  source.onmessage = (event: MessageEvent): void => {
    if (closed) {
      return
    }
    emit('message', event)
  }

  for (const name of options.events ?? []) {
    source.addEventListener(name, (event: Event): void => {
      if (closed || !(event instanceof MessageEvent)) {
        return
      }
      emit(name, event)
    })
  }

  source.onerror = (): void => {
    if (closed) {
      return // 主动 close() 也会触发一次 error，不当作故障上报
    }
    const state =
      source.readyState === READY_STATE_CLOSED
        ? 'CLOSED（终局，不再自动重连）'
        : 'CONNECTING（浏览器将自动重连）'
    fail('SSE_DISCONNECTED', `${url} readyState=${state}`)
  }

  return connection
}
