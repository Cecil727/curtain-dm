/**
 * 有界退避轮询（消灭 R2 遗留竞态：webview 首帧 vs sidecar 冷启动约 1s）。
 *
 * 场景：Tauri 壳拉起 Python sidecar 需要时间，而 webview 首帧可能**早于** 8756 监听。
 * 单次 fetch 会把「还没起来」误判成「后端坏了」——所以启动期一律走轮询：
 * 首帧 = `connecting`，退避重试，要么 `ready`，要么到点 `timeout`。
 *
 * 与纯 UI 的边界：本文件不碰 React，`now` / `sleep` / `shouldRetry` 全部可注入，
 * 因此 `scripts/smoke-health-poll.mjs` 能用假时钟做**单元级模拟**（不靠人眼看界面）。
 *
 * 默认参数（对应验收口径「约 500ms 间隔、上限 30s」）：
 * - 首次间隔 500ms，每次 ×1.5，封顶 2000ms（冷启动前几百 ms 抓得紧，之后不刷屏）；
 * - 总时长上限由调用方传 `timeoutMs`（App 用 30_000）。
 *
 * ⚠️ 本文件被 Node 24 原生 type stripping 直接加载：运行时 import 只允许带 `.ts`
 *    后缀的相对路径，不得引入 `@/` 别名。
 */

import { toApiError } from './errors.ts'
import type { ApiError } from './errors.ts'

/** 首次重试间隔（ms）。 */
export const DEFAULT_INITIAL_INTERVAL_MS = 500

/** 重试间隔上限（ms）。 */
export const DEFAULT_MAX_INTERVAL_MS = 2_000

/** 退避倍率。 */
export const DEFAULT_BACKOFF_FACTOR = 1.5

/** 每次重试前的进度回调信息。 */
export interface PollRetryInfo {
  /** 已完成的尝试次数（第 N 次失败后回调）。 */
  attempt: number
  /** 本次失败的错误。 */
  error: ApiError
  /** 下一次尝试前的等待时长（ms，已被总时限裁剪）。 */
  nextDelayMs: number
  /** 从开始轮询到现在的耗时（ms）。 */
  elapsedMs: number
}

/** 轮询结果：三态互斥且穷尽。 */
export type PollOutcome<T> =
  /** 成功（第 `attempts` 次尝试拿到结果）。 */
  | { kind: 'ready'; value: T; attempts: number }
  /** 到点仍未成功（`lastError` 为最后一次失败原因）。 */
  | { kind: 'timeout'; attempts: number; lastError: ApiError | null }
  /** 被外部信号中断（组件卸载等），不视为失败。 */
  | { kind: 'aborted'; attempts: number }

/** 轮询可选项。 */
export interface PollOptions<T> {
  /**
   * 单次尝试。**每次尝试的超时应由本回调内部自己限制**（例如
   * `fetchHealth({ signal, timeoutMs: 3000 })`），避免一次卡死吃满总时限。
   */
  attempt: (signal: AbortSignal) => Promise<T>
  /** 总时限（ms）：超过即返回 `timeout`。 */
  timeoutMs: number
  /** 首次间隔（ms），默认 `DEFAULT_INITIAL_INTERVAL_MS`。 */
  initialIntervalMs?: number
  /** 间隔上限（ms），默认 `DEFAULT_MAX_INTERVAL_MS`。 */
  maxIntervalMs?: number
  /** 退避倍率，默认 `DEFAULT_BACKOFF_FACTOR`。 */
  backoffFactor?: number
  /**
   * 是否继续重试。默认**全部重试**（`ABORTED` 除外）：启动竞态下连 Vite 代理返回的
   * HTTP 500 也只代表「后端还没监听」，同样要继续等。
   */
  shouldRetry?: (error: ApiError) => boolean
  /** 每次重试前的进度回调（UI 显示「已尝试 N 次」用）。 */
  onRetry?: (info: PollRetryInfo) => void
  /** 外部中断信号。 */
  signal?: AbortSignal
  /** 注入时钟（测试用），默认 `Date.now`。 */
  now?: () => number
  /** 注入休眠（测试用），默认 `setTimeout`，且在中断时立刻返回。 */
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>
}

/** 默认休眠实现：可被中断（中断后立即 resolve，由主循环检查中断态）。 */
function defaultSleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise<void>((resolve) => {
    const timer = setTimeout(resolve, ms)
    signal?.addEventListener(
      'abort',
      () => {
        clearTimeout(timer)
        resolve()
      },
      { once: true },
    )
  })
}

/** 永不中断的信号（调用方没传 signal 时使用；避免每轮 new AbortController）。 */
const NEVER_ABORTED = new AbortController().signal

/**
 * 反复调用 `attempt`，直到成功 / 超时 / 中断。
 *
 * @param options 尝试函数、总时限与退避参数（见 `PollOptions`）
 * @returns 三态结果（`ready` / `timeout` / `aborted`）
 */
export async function pollUntilReady<T>(options: PollOptions<T>): Promise<PollOutcome<T>> {
  const now = options.now ?? (() => Date.now())
  const sleep = options.sleep ?? defaultSleep
  const shouldRetry = options.shouldRetry ?? (() => true)
  const initialInterval = options.initialIntervalMs ?? DEFAULT_INITIAL_INTERVAL_MS
  const maxInterval = options.maxIntervalMs ?? DEFAULT_MAX_INTERVAL_MS
  const factor = options.backoffFactor ?? DEFAULT_BACKOFF_FACTOR
  const signal = options.signal ?? NEVER_ABORTED

  const startedAt = now()
  let attempts = 0
  let lastError: ApiError | null = null
  let delay = initialInterval

  for (;;) {
    if (signal.aborted) {
      return { kind: 'aborted', attempts }
    }

    attempts += 1
    try {
      const value = await options.attempt(signal)
      return { kind: 'ready', value, attempts }
    } catch (error) {
      const apiError = toApiError(error, 'BACKEND_UNREACHABLE')
      if (apiError.code === 'ABORTED') {
        return { kind: 'aborted', attempts }
      }
      lastError = apiError
      if (!shouldRetry(apiError)) {
        return { kind: 'timeout', attempts, lastError }
      }
    }

    const elapsedMs = now() - startedAt
    if (elapsedMs >= options.timeoutMs) {
      return { kind: 'timeout', attempts, lastError }
    }

    // 最后一次等待不能越过总时限（否则超时判定会被等待本身推迟）
    const nextDelayMs = Math.min(delay, options.timeoutMs - elapsedMs)
    options.onRetry?.({ attempt: attempts, error: lastError, nextDelayMs, elapsedMs })

    await sleep(nextDelayMs, signal)
    if (signal.aborted) {
      return { kind: 'aborted', attempts }
    }
    delay = Math.min(maxInterval, Math.round(delay * factor))
  }
}
