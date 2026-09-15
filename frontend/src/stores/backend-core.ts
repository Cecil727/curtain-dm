/**
 * 全局后端就绪态轮询的**纯逻辑核心**（React 无关）。
 *
 * 为什么单独一层：R4 把 R3 的「App.tsx 单页轮询状态机」提升为**全局唯一**轮询
 * （Zustand store 持有三态，页面与徽标只消费、绝不各自轮询）。但 store 依赖 React，
 * Node 无法直载；于是拆成三块：
 *
 *   backend-core.ts（本文件）—— 纯逻辑：时钟/休眠可注入，Node type stripping 直载
 *   backend.ts               —— Zustand 壳：模块级单例 poller + store state（React 侧）
 *   scripts/smoke-backend-store.mjs —— 直接驱动本文件，断言三态流转与 attempts
 *
 * 状态语义与 R3 完全一致（T-014~T-019 的竞态行为不回归）：
 * - 首帧一律 `connecting`：**没有「一次性失败」态**——sidecar 冷启动约 1s，把
 *   ECONNREFUSED / Vite 代理 500 当错误呈现就是 R2 遗留竞态；
 * - 轮满 `timeoutMs` 才允许出现失败态（`timeout`）；
 * - `aborted`（组件卸载 / 被新轮次中断）不构成失败态，投影回 `connecting`；
 * - 旧轮次的结果**绝不覆盖**新轮次（轮次号守卫，等价 R3 里 `round` 依赖的语义）。
 *
 * ⚠️ 本文件被 `frontend/scripts/smoke-backend-store.mjs` 用 Node 24 原生 type stripping
 * 直接加载：运行时 import 只能是**带 `.ts` 后缀的相对路径**，禁止 `@/` 别名与 React 依赖；
 * 类型 import 一律 `import type`（type stripping 直接擦除，不参与运行时解析）。
 */

import { pollUntilReady } from '../api/client/poll.ts'
import type { ApiError } from '../api/client/errors.ts'
import type { PollOutcome } from '../api/client/poll.ts'
import type { HealthResponse } from '../api/health.ts'

/** 单次尝试超时（ms）：远小于总时限，避免某一次卡死吃满整个轮询窗口（R3 定案参数）。 */
export const ATTEMPT_TIMEOUT_MS = 3_000

/** 轮询总时限（ms）：冷启动约 1s，30s 是「绝不误判」的宽松上限（R3 定案参数）。 */
export const POLL_TIMEOUT_MS = 30_000

/** UI 三态（`PollOutcome.kind` 的投影）。 */
export type BackendPhase = 'connecting' | 'ready' | 'timeout'

/**
 * 三态中文文案——顶栏徽标与页面占位区**共用**，避免两处措辞漂移；
 * 冒烟脚本也据此断言「timeout 文案 = 后端未响应」。
 */
export const BACKEND_PHASE_LABEL = {
  connecting: '连接中…',
  ready: '后端就绪',
  timeout: '后端未响应',
} as const satisfies Readonly<Record<BackendPhase, string>>

/**
 * 全局后端状态快照（store 的 state 形状）。
 *
 * 单一事实来源是 `outcome`（`PollOutcome` 三态）+ `attempts`；UI 需要的三态由
 * `selectBackendPhase()` 投影得到——避免「phase 字段与 outcome 不同步」这类非法组合。
 */
export interface BackendSnapshot {
  /** 最近一轮轮询的结果；`null` = 本轮尚未结束（connecting）。 */
  readonly outcome: PollOutcome<HealthResponse> | null
  /** 当前轮已尝试次数（connecting 期间为已失败次数；终态为总次数）。 */
  readonly attempts: number
  /** connecting 期间已等待时长（ms）；终态为 0。 */
  readonly elapsedMs: number
}

/** 初始快照：尚未开始轮询（表现为 connecting）。 */
export const INITIAL_BACKEND_SNAPSHOT: BackendSnapshot = {
  outcome: null,
  attempts: 0,
  elapsedMs: 0,
}

/**
 * 快照 → UI 三态。
 *
 * @param snapshot store 快照
 * @returns `connecting` / `ready` / `timeout`
 */
export function selectBackendPhase(snapshot: BackendSnapshot): BackendPhase {
  const outcome = snapshot.outcome
  if (outcome === null) {
    return 'connecting'
  }
  switch (outcome.kind) {
    case 'ready':
      return 'ready'
    case 'timeout':
      return 'timeout'
    case 'aborted':
      // 中断不是失败：回到 connecting（只有应用卸载 / 被新轮次取代时才可能出现）
      return 'connecting'
    default:
      // 穷尽性守卫：PollOutcome 新增分支时，此处立刻编译报错
      return outcome satisfies never
  }
}

/**
 * 就绪时的健康响应（徽标显示版本、页面门控都用它）。
 *
 * @param snapshot store 快照
 * @returns 契约响应 `HealthResponse`；未就绪为 `null`
 */
export function selectHealth(snapshot: BackendSnapshot): HealthResponse | null {
  const outcome = snapshot.outcome
  return outcome !== null && outcome.kind === 'ready' ? outcome.value : null
}

/**
 * timeout 时的最后一次错误（UI 展示错误码/详情用）。
 *
 * @param snapshot store 快照
 * @returns 最后一次 `ApiError`；非 timeout 态为 `null`
 */
export function selectLastError(snapshot: BackendSnapshot): ApiError | null {
  const outcome = snapshot.outcome
  return outcome !== null && outcome.kind === 'timeout' ? outcome.lastError : null
}

/** `createBackendPoller` 的可选项。 */
export interface BackendPollerOptions {
  /**
   * 单次尝试。实现方必须**自己限制单次超时**（如
   * `fetchHealth({ signal, timeoutMs: ATTEMPT_TIMEOUT_MS })`），否则某一次卡死会吃满总时限。
   */
  attempt: (signal: AbortSignal) => Promise<HealthResponse>
  /** 轮询总时限（ms），默认 `POLL_TIMEOUT_MS`。 */
  timeoutMs?: number
  /** 首次间隔（ms），默认沿用 `poll.ts` 的 500ms。 */
  initialIntervalMs?: number
  /** 间隔上限（ms），默认沿用 `poll.ts` 的 2000ms。 */
  maxIntervalMs?: number
  /** 退避倍率，默认沿用 `poll.ts` 的 1.5。 */
  backoffFactor?: number
  /** 快照变化回调（store 用它写 zustand state；冒烟脚本用它采集时序）。 */
  onSnapshot?: (snapshot: BackendSnapshot) => void
  /** 注入时钟（冒烟脚本用假时钟），默认 `Date.now`。 */
  now?: () => number
  /** 注入休眠（冒烟脚本用假时钟），默认 `setTimeout`。 */
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>
}

/** 全局轮询句柄。 */
export interface BackendPoller {
  /** 同步读当前快照（不触发轮询）。 */
  getSnapshot: () => BackendSnapshot
  /** 启动全局轮询；**幂等**——StrictMode 双挂载 / 多点调用只跑一轮。 */
  start: () => void
  /** 手动重试：中断当前轮并立刻重开一轮（徽标「重试」按钮）。 */
  retry: () => void
  /** 是否有轮询在飞（in-flight 守卫的观察点，冒烟脚本据此等待收敛）。 */
  readonly inFlight: boolean
  /** 停止轮询并清空订阅（应用卸载 / 测试清理）。 */
  dispose: () => void
}

/**
 * 创建全局轮询器。整个前端**只应创建一个**（`stores/backend.ts` 的模块级单例）。
 *
 * @param options 尝试函数、总时限、注入时钟与快照回调
 * @returns 轮询句柄（`start` 幂等、`retry` 重开一轮、`dispose` 收尾）
 */
export function createBackendPoller(options: BackendPollerOptions): BackendPoller {
  const timeoutMs = options.timeoutMs ?? POLL_TIMEOUT_MS
  const listeners = new Set<(snapshot: BackendSnapshot) => void>()
  if (options.onSnapshot !== undefined) {
    listeners.add(options.onSnapshot)
  }

  let snapshot: BackendSnapshot = INITIAL_BACKEND_SNAPSHOT
  let controller: AbortController | null = null
  let round = 0
  let started = false
  let disposed = false

  const emit = (next: BackendSnapshot): void => {
    snapshot = next
    for (const listener of listeners) {
      listener(snapshot)
    }
  }

  const runRound = (): void => {
    round += 1
    const myRound = round
    // 旧轮次先中断：其结果会以 aborted 返回，并被下面的轮次号守卫丢弃
    controller?.abort()
    const mine = new AbortController()
    controller = mine
    // 首帧即 connecting（attempts 归零）：不残留上一轮的终态
    emit({ outcome: null, attempts: 0, elapsedMs: 0 })

    void pollUntilReady({
      attempt: options.attempt,
      timeoutMs,
      initialIntervalMs: options.initialIntervalMs,
      maxIntervalMs: options.maxIntervalMs,
      backoffFactor: options.backoffFactor,
      now: options.now,
      sleep: options.sleep,
      signal: mine.signal,
      onRetry: ({ attempt, elapsedMs }) => {
        if (round !== myRound || disposed) {
          return
        }
        emit({ outcome: null, attempts: attempt, elapsedMs })
      },
    })
      .then((outcome) => {
        if (round !== myRound || disposed) {
          return // 旧轮次结果绝不覆盖新轮次（R3 `round` 依赖语义）
        }
        controller = null
        emit({ outcome, attempts: outcome.attempts, elapsedMs: 0 })
      })
      .catch((error: unknown) => {
        // poll.ts 已把所有失败归一为 outcome，正常不会走到这里；
        // 兜底吞掉未处理 rejection，保持 connecting（下一轮 start/retry 可重来）
        if (round === myRound && !disposed) {
          controller = null
          console.warn('[backend-poller] 轮询内部异常（视为未就绪）', error)
        }
      })
  }

  const start = (): void => {
    // 幂等 + in-flight 守卫：StrictMode 双挂载、多个页面同时挂载都只跑一轮
    if (disposed || started) {
      return
    }
    started = true
    runRound()
  }

  const retry = (): void => {
    if (disposed) {
      return
    }
    started = true
    runRound() // 内部会先中断旧轮次
  }

  const dispose = (): void => {
    if (disposed) {
      return
    }
    disposed = true
    round += 1 // 让在飞轮次的结果失效
    controller?.abort()
    controller = null
    listeners.clear()
  }

  return {
    getSnapshot: () => snapshot,
    start,
    retry,
    dispose,
    get inFlight(): boolean {
      return controller !== null
    },
  }
}
