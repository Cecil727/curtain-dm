#!/usr/bin/env node
/**
 * R3 health 轮询冒烟（验收标准 #5）——脚本内**有界**，任何路径都会退出。
 *
 * 两个模式：
 *
 *   node scripts/smoke-health-poll.mjs unit
 *      假时钟单元级模拟：不联网、不等待，把 `pollUntilReady` 的状态机跑穷
 *      （冷启动 N 次失败后成功 / 代理 500 也重试 / 30s 有界超时 / 主动中断）。
 *
 *   node scripts/smoke-health-poll.mjs live <baseUrl>
 *      真实链路：用**前端真实客户端**（`apiRequest` + `pollUntilReady`）轮询 `/api/health`。
 *      baseUrl 可指 Vite dev（http://localhost:5173，走代理）或直连 sidecar
 *      （http://127.0.0.1:8756，prod 形态）。配合「先起前端、后起后端」即可复现
 *      R2 竞态场景：首帧必然失败 → 后端就绪后自动转成功。
 *
 * 为什么能直接跑前端源码：Node 24 原生 type stripping（脚本 import 带 `.ts` 后缀的
 * 相对路径；模块内的 `@/` 均为 `import type`，运行时被擦除）。
 */

import { ApiError } from '../frontend/src/api/client/errors.ts'
import { pollUntilReady } from '../frontend/src/api/client/poll.ts'

/** 与 App.tsx 保持一致的参数（验收口径：约 500ms 间隔、上限 30s）。 */
const POLL_TIMEOUT_MS = 30_000
const ATTEMPT_TIMEOUT_MS = 3_000

/** 假时钟：`now`/`sleep` 可注入是 `poll.ts` 为单元级模拟留的口子。 */
function makeClock() {
  let virtual = 0
  return {
    now: () => virtual,
    sleep: async (ms) => {
      virtual += ms
    },
    elapsed: () => virtual,
  }
}

const checks = []

/**
 * 记录一条断言结果。
 * @param {string} name 断言描述
 * @param {boolean} ok 是否通过
 * @param {string} detail 证据（实际值）
 */
function check(name, ok, detail = '') {
  checks.push(ok)
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${name}${detail === '' ? '' : ` — ${detail}`}`)
}

/** 后端就绪时的正常响应体（与 Pydantic HealthResponse 契约一致）。 */
const READY_BODY = { status: 'ok', service: 'curtain-backend', version: '1.0.1' }

/** 单元级模拟：把轮询状态机跑穷。 */
async function runUnit() {
  console.log('[unit] 假时钟单元级模拟（不联网、不等待）')

  // A) R2 竞态本体：sidecar 冷启动 → 前 3 次连接被拒 → 第 4 次成功
  {
    const clock = makeClock()
    const delays = []
    let calls = 0

    const outcome = await pollUntilReady({
      attempt: async () => {
        calls += 1
        if (calls <= 3) {
          throw new ApiError({
            code: 'BACKEND_UNREACHABLE',
            message: 'fetch failed（ECONNREFUSED，sidecar 尚未监听）',
          })
        }
        return READY_BODY
      },
      timeoutMs: POLL_TIMEOUT_MS,
      now: clock.now,
      sleep: clock.sleep,
      onRetry: (info) => delays.push(info.nextDelayMs),
    })

    check(
      'A 冷启动：前 3 次 ECONNREFUSED 不产生终态错误，第 4 次尝试转 ready',
      outcome.kind === 'ready' && outcome.attempts === 4,
      `kind=${outcome.kind} attempts=${outcome.attempts}`,
    )
    check(
      'A 退避节奏：500 / 750 / 1125ms（首次 500ms、×1.5、封顶 2000ms）',
      delays.join(',') === '500,750,1125',
      `delays=${delays.join(',')}`,
    )
    check('A 有界：就绪前虚拟耗时 2375ms', clock.elapsed() === 2375, `elapsed=${clock.elapsed()}ms`)
  }

  // B) dev 形态下的真实表现：Vite 代理在后端未监听时会返回 HTTP 500，同样必须继续等
  {
    const clock = makeClock()
    let calls = 0

    const outcome = await pollUntilReady({
      attempt: async () => {
        calls += 1
        if (calls <= 2) {
          throw new ApiError({
            code: 'HTTP_ERROR',
            httpStatus: 500,
            message: 'GET /api/health：HTTP 500 Internal Server Error（代理 ECONNREFUSED）',
          })
        }
        return READY_BODY
      },
      timeoutMs: POLL_TIMEOUT_MS,
      now: clock.now,
      sleep: clock.sleep,
    })

    check(
      'B 代理 500（dev 形态后端未起）默认继续重试，第 3 次尝试转 ready',
      outcome.kind === 'ready' && outcome.attempts === 3,
      `kind=${outcome.kind} attempts=${outcome.attempts}`,
    )
  }

  // C) 后端始终不起 → 30s 到点走 timeout（有界，且不抛异常）
  {
    const clock = makeClock()

    const outcome = await pollUntilReady({
      attempt: async () => {
        throw new ApiError({ code: 'BACKEND_UNREACHABLE', message: 'fetch failed' })
      },
      timeoutMs: POLL_TIMEOUT_MS,
      now: clock.now,
      sleep: clock.sleep,
    })

    check(
      'C 始终失败 → timeout（返回终态而不是抛异常）',
      outcome.kind === 'timeout' && outcome.lastError?.code === 'BACKEND_UNREACHABLE',
      `kind=${outcome.kind} lastError=${outcome.lastError?.code}`,
    )
    check(
      'C 有界：虚拟耗时恰好 30000ms，共 18 次尝试',
      clock.elapsed() === 30_000 && outcome.attempts === 18,
      `elapsed=${clock.elapsed()}ms attempts=${outcome.attempts}`,
    )
  }

  // D) 等待期间被中断（组件卸载）→ aborted，不写任何失败态
  {
    const controller = new AbortController()
    let virtual = 0

    const outcome = await pollUntilReady({
      attempt: async () => {
        throw new ApiError({ code: 'BACKEND_UNREACHABLE', message: 'fetch failed' })
      },
      timeoutMs: POLL_TIMEOUT_MS,
      signal: controller.signal,
      now: () => virtual,
      sleep: async (ms) => {
        virtual += ms
        controller.abort()
      },
    })

    check('D 等待期间中断 → aborted（组件卸载不误报失败）', outcome.kind === 'aborted', `kind=${outcome.kind}`)
  }

  // E) attempt 自己抛 ABORTED（请求被取消）→ 立刻收手，不再重试
  {
    const clock = makeClock()

    const outcome = await pollUntilReady({
      attempt: async () => {
        throw new ApiError({ code: 'ABORTED', message: '请求已被主动中断' })
      },
      timeoutMs: POLL_TIMEOUT_MS,
      now: clock.now,
      sleep: clock.sleep,
    })

    check(
      'E attempt 抛 ABORTED → 立即 aborted，不重试',
      outcome.kind === 'aborted' && outcome.attempts === 1,
      `kind=${outcome.kind} attempts=${outcome.attempts}`,
    )
  }
}

/**
 * 真实链路：用前端真实客户端轮询。
 * @param {string} baseUrl 目标 origin（Vite dev 或 sidecar）
 */
async function runLive(baseUrl) {
  const { apiRequest } = await import('../frontend/src/api/client/http.ts')
  const { setApiBaseUrlOverride } = await import('../frontend/src/api/base.ts')

  setApiBaseUrlOverride(baseUrl)
  console.log(`[live] 目标：${baseUrl}（前端真实客户端 apiRequest → /api/health）`)

  const startedAt = Date.now()
  const retries = []

  const outcome = await pollUntilReady({
    attempt: (signal) => apiRequest('get', '/api/health', { signal, timeoutMs: ATTEMPT_TIMEOUT_MS }),
    timeoutMs: POLL_TIMEOUT_MS,
    onRetry: (info) => {
      retries.push(info)
      console.log(
        `[live] 第 ${info.attempt} 次尝试失败：code=${info.error.code}（${info.error.message}）；` +
          `${info.nextDelayMs}ms 后重试，已等待 ${info.elapsedMs}ms → App 侧为 connecting 态，不显示错误`,
      )
    },
  })

  if (outcome.kind !== 'ready') {
    check(`live 轮询就绪（${baseUrl}）`, false, `kind=${outcome.kind}`)
    return
  }

  console.log(
    `[live] 收到契约响应：${JSON.stringify(outcome.value)}（第 ${outcome.attempts} 次尝试，` +
      `墙钟耗时 ${Date.now() - startedAt}ms，重试 ${retries.length} 次）`,
  )
  check(
    `live 首帧失败 ${retries.length} 次后自动转成功态（${baseUrl}）`,
    retries.length >= 1,
    `attempts=${outcome.attempts}`,
  )
}

const mode = process.argv[2] ?? 'unit'

try {
  if (mode === 'unit') {
    await runUnit()
  } else if (mode === 'live') {
    const baseUrl = process.argv[3]
    if (baseUrl === undefined) {
      throw new Error('live 模式需要 baseUrl，例如：node scripts/smoke-health-poll.mjs live http://localhost:5173')
    }
    await runLive(baseUrl)
  } else {
    throw new Error(`未知模式：${mode}（可用：unit | live）`)
  }
} catch (error) {
  console.error(`[smoke-health-poll] 异常：${error instanceof Error ? error.message : String(error)}`)
  process.exit(1)
}

const failed = checks.filter((ok) => !ok).length
console.log(
  `[smoke-health-poll] 模式=${mode} 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`,
)
process.exit(failed === 0 ? 0 : 1)
