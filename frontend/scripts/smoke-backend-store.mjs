#!/usr/bin/env node
/**
 * R4 全局后端轮询 store 冒烟（验收标准 #4）——**纯计算**：零服务器、零真实网络。
 *
 * 直接加载 React 无关的纯逻辑核心 `frontend/src/stores/backend-core.ts`
 * （Node 24 原生 type stripping），注入**假时钟 + 假 attempt**（沿用 R3 poll.ts 的可注入范式）：
 *   路径① 后端先挂后起 → connecting 吸收 N 次失败 → ready（三态流转 + attempts 断言）
 *   路径② 始终不起     → 30s 有界 → timeout（attempts=18）
 *   路径③ 旧轮次守卫   → retry() 中断旧轮次，旧结果**不覆盖**新轮次
 *   路径④ 幂等守卫     → start() 重复调用（StrictMode 双挂载）不产生第二条轮询
 * 另加静态红线扫描：页面目录不得自行轮询；pollUntilReady / createBackendPoller / fetchHealth
 * 全仓各自只有一个轮询入口。
 *
 * 收尾：`process.exitCode` + 500ms 兜底退出（R3 实测：Windows 上立即 process.exit 会崩）。
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { ApiError } from '../src/api/client/errors.ts'
import {
  ATTEMPT_TIMEOUT_MS,
  BACKEND_PHASE_LABEL,
  POLL_TIMEOUT_MS,
  createBackendPoller,
  selectBackendPhase,
  selectHealth,
  selectLastError,
} from '../src/stores/backend-core.ts'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const SRC_ROOT = path.resolve(HERE, '..', 'src')

/** 后端就绪时的正常响应体（与 Pydantic HealthResponse 契约一致）。 */
const READY_BODY = { status: 'ok', service: 'curtain-backend', version: '1.0.1' }

/** 断言结果收集。 */
const checks = []

/**
 * 记录一条断言。
 * @param {string} name 断言描述
 * @param {boolean} ok 是否通过
 * @param {string} detail 证据（实际值）
 */
function check(name, ok, detail = '') {
  checks.push(ok)
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${name}${detail === '' ? '' : ` — ${detail}`}`)
}

/** 假时钟：虚拟时间只被 sleep 推进（不消耗真实时间）。 */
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

/** 让微任务/宏任务队列空转一轮（假时钟下轮询会在数个 tick 内收敛）。 */
async function flush() {
  for (let i = 0; i < 5; i += 1) {
    await new Promise((resolve) => setImmediate(resolve))
  }
}

/**
 * 等待轮询收敛（有界：最多 deadlineMs 真实毫秒）。
 * @param {{ inFlight: boolean }} poller 轮询句柄
 * @param {number} deadlineMs 死线（ms）
 */
async function waitForIdle(poller, deadlineMs = 2_000) {
  const startedAt = Date.now()
  while (poller.inFlight && Date.now() - startedAt < deadlineMs) {
    await new Promise((resolve) => setTimeout(resolve, 0))
  }
  await flush()
  if (poller.inFlight) {
    throw new Error(`轮询未在 ${deadlineMs}ms 内收敛（疑似挂起）`)
  }
}

/** 递归收集 src 下的 .ts/.tsx 源文件。 */
function listSourceFiles(dir) {
  const out = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      out.push(...listSourceFiles(full))
    } else if (/\.(ts|tsx)$/.test(entry.name)) {
      out.push(full)
    }
  }
  return out
}

/** 相对 src 的短路径（日志/断言用，统一正斜杠）。 */
function short(file) {
  return path.relative(SRC_ROOT, file).replaceAll('\\', '/')
}

/**
 * 剥掉注释后的源码。
 *
 * 静态红线断言关心的是「代码里几个轮询入口」，而文件头部的设计注释本来就会提到
 * `pollUntilReady` / `fetchHealth` 这些名字——不去注释会把说明文字误判成调用点。
 *
 * @param {string} source 源码
 * @returns {string} 去注释源码
 */
function stripComments(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^[ \t]*\/\/.*$/gm, '')
}

/** 路径①：后端先挂后起（sidecar 冷启动竞态）→ connecting 吸收 N 次失败 → ready。 */
async function pathUnreachableThenReady() {
  const clock = makeClock()
  const snapshots = []
  let calls = 0

  const poller = createBackendPoller({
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
    onSnapshot: (snapshot) => snapshots.push(snapshot),
  })

  poller.start()
  poller.start() // StrictMode 双挂载模拟：第二次必须被幂等/in-flight 守卫吞掉
  await waitForIdle(poller)

  const final = poller.getSnapshot()
  const connecting = snapshots.filter((snapshot) => snapshot.outcome === null)

  check(
    '① 首帧 = connecting（不闪错、不出现一次性失败态）',
    snapshots.length > 0 && snapshots[0].outcome === null && snapshots[0].attempts === 0,
    `首帧=${snapshots.length > 0 ? JSON.stringify(snapshots[0]) : '无快照'}`,
  )
  check(
    '① 3 次 ECONNREFUSED 全被 connecting 吸收（全程无 timeout 态）',
    snapshots.every((snapshot) => selectBackendPhase(snapshot) !== 'timeout'),
    `快照数=${snapshots.length}（connecting ${connecting.length} 条）`,
  )
  check(
    '① connecting 期间 attempts 递增 0→1→2→3',
    connecting.map((snapshot) => snapshot.attempts).join(',') === '0,1,2,3',
    `attempts=${connecting.map((snapshot) => snapshot.attempts).join(',')}`,
  )
  check(
    '① 终态 ready，attempts=4（第 4 次尝试拿到契约响应）',
    selectBackendPhase(final) === 'ready' && final.attempts === 4,
    `phase=${selectBackendPhase(final)} attempts=${final.attempts}`,
  )
  check(
    '① ready 快照带契约响应（status/service/version）',
    selectHealth(final)?.status === 'ok' && selectHealth(final)?.version === '1.0.1',
    JSON.stringify(selectHealth(final)),
  )
  check(
    '① 退避节奏：500 / 750 / 1125ms（虚拟耗时累计 2375ms）',
    clock.elapsed() === 2_375,
    `虚拟耗时=${clock.elapsed()}ms`,
  )
  check(
    '① start() 幂等：重复调用只跑一轮（attempt 共 4 次，非 8 次）',
    calls === 4,
    `attempt 调用=${calls} 次`,
  )

  poller.start() // 已 ready 后再调 start 也不得重新轮询
  await flush()
  check('① ready 之后 start() 不再触发轮询', calls === 4, `attempt 调用=${calls} 次`)

  poller.dispose()
}

/** 路径②：后端始终不起 → 30s 有界 timeout。 */
async function pathAlwaysDown() {
  const clock = makeClock()
  const snapshots = []

  const poller = createBackendPoller({
    attempt: async () => {
      throw new ApiError({ code: 'BACKEND_UNREACHABLE', message: 'fetch failed（ECONNREFUSED）' })
    },
    timeoutMs: POLL_TIMEOUT_MS,
    now: clock.now,
    sleep: clock.sleep,
    onSnapshot: (snapshot) => snapshots.push(snapshot),
  })

  poller.start()
  await waitForIdle(poller)

  const final = poller.getSnapshot()
  check(
    '② 始终不起 → timeout（返回终态而非抛异常）',
    selectBackendPhase(final) === 'timeout' && selectLastError(final)?.code === 'BACKEND_UNREACHABLE',
    `phase=${selectBackendPhase(final)} lastError=${selectLastError(final)?.code}`,
  )
  check(
    '② attempts=18（500ms×1.5 封顶 2s 在 30s 窗口内的穷尽次数）',
    final.attempts === 18,
    `attempts=${final.attempts}`,
  )
  check('② 有界：虚拟耗时恰好 30000ms', clock.elapsed() === 30_000, `虚拟耗时=${clock.elapsed()}ms`)
  check(
    '② 全程无 ready 态（后端未起来就是不显示成功）',
    snapshots.every((snapshot) => selectBackendPhase(snapshot) !== 'ready'),
    `快照数=${snapshots.length}`,
  )
  check(
    '② 三态文案与验收口径一致（connecting/ready/timeout）',
    BACKEND_PHASE_LABEL.connecting === '连接中…' &&
      BACKEND_PHASE_LABEL.ready === '后端就绪' &&
      BACKEND_PHASE_LABEL.timeout === '后端未响应',
    `${BACKEND_PHASE_LABEL.connecting} / ${BACKEND_PHASE_LABEL.ready} / ${BACKEND_PHASE_LABEL.timeout}`,
  )

  poller.dispose()
}

/** 路径③：retry() 中断旧轮次，旧轮次结果绝不覆盖新轮次。 */
async function pathRetryRoundGuard() {
  /** 旧轮次：一个永不 resolve 的 attempt（直到测试显式 reject）。 */
  let rejectOld
  const hanging = new Promise((_resolve, reject) => {
    rejectOld = reject
  })

  let mode = 'hang'
  const snapshots = []
  const poller = createBackendPoller({
    attempt: async () => {
      if (mode === 'hang') {
        return await hanging
      }
      return READY_BODY
    },
    timeoutMs: POLL_TIMEOUT_MS,
    onSnapshot: (snapshot) => snapshots.push(snapshot),
  })

  poller.start()
  await flush()
  check('③ 首轮在飞（in-flight 守卫可见）', poller.inFlight, `inFlight=${poller.inFlight}`)

  mode = 'ok'
  poller.retry()
  check(
    '③ retry() 立刻重置为 connecting 且 attempts 归零',
    selectBackendPhase(poller.getSnapshot()) === 'connecting' && poller.getSnapshot().attempts === 0,
    `phase=${selectBackendPhase(poller.getSnapshot())} attempts=${poller.getSnapshot().attempts}`,
  )
  await waitForIdle(poller)
  check(
    '③ 新轮次结果生效 → ready',
    selectBackendPhase(poller.getSnapshot()) === 'ready',
    `phase=${selectBackendPhase(poller.getSnapshot())}`,
  )

  const before = snapshots.length
  rejectOld(new ApiError({ code: 'ABORTED', message: '旧轮次已被 retry 中断' }))
  await flush()
  check(
    '③ 旧轮次结果被轮次号守卫丢弃（不覆盖新轮次快照）',
    snapshots.length === before && selectBackendPhase(poller.getSnapshot()) === 'ready',
    `快照数 ${before} → ${snapshots.length}`,
  )

  poller.dispose()
}

/** 路径④：静态红线扫描——轮询入口唯一，页面绝不自行轮询。 */
function pathStaticGuards() {
  /** 文件 → 去注释源码（所有断言共用，避免注释里的提及被误判成调用）。 */
  const sources = new Map(
    listSourceFiles(SRC_ROOT).map((file) => [short(file), stripComments(fs.readFileSync(file, 'utf8'))]),
  )
  const files = [...sources.keys()]
  const filesMatching = (pattern) => files.filter((file) => pattern.test(sources.get(file)))

  const pageFiles = files.filter((file) => file.startsWith('pages/'))
  const pageViolations = pageFiles.filter((file) => /pollUntilReady|setInterval|fetchHealth/.test(sources.get(file)))
  check(
    '④ 页面目录零轮询（页面只消费 store 三态）',
    pageViolations.length === 0,
    pageViolations.length === 0 ? `${pageFiles.length} 个页面文件全部干净` : pageViolations.join(', '),
  )

  const timedPolling = filesMatching(/setInterval/)
  check(
    '④ 全 src 无 setInterval（轮询只有 poll.ts 的退避实现）',
    timedPolling.length === 0,
    timedPolling.length === 0 ? '0 处' : timedPolling.join(', '),
  )

  const pollEntryFiles = filesMatching(/pollUntilReady/).sort()
  check(
    '④ pollUntilReady 入口唯一（定义/出口/全局轮询器各一处）',
    JSON.stringify(pollEntryFiles) ===
      JSON.stringify(['api/client/index.ts', 'api/client/poll.ts', 'stores/backend-core.ts']),
    pollEntryFiles.join(', '),
  )

  const pollerInstantiation = filesMatching(/createBackendPoller\(/).sort()
  check(
    '④ 全局仅一份轮询实例（createBackendPoller 只在 stores/backend.ts 实例化）',
    JSON.stringify(pollerInstantiation) ===
      JSON.stringify(['stores/backend-core.ts', 'stores/backend.ts']),
    pollerInstantiation.join(', '),
  )

  const healthCallers = filesMatching(/fetchHealth/).sort()
  check(
    '④ health 请求只有 store 一个调用点（组件不直连）',
    JSON.stringify(healthCallers) === JSON.stringify(['api/health.ts', 'stores/backend.ts']),
    healthCallers.join(', '),
  )

  const startCallers = filesMatching(/state\.start\)/).sort()
  check(
    '④ 轮询启动点唯一（AppShell 挂载时触发一次）',
    JSON.stringify(startCallers) === JSON.stringify(['components/layout/app-shell.tsx']),
    startCallers.join(', '),
  )

  const storeSource = sources.get('stores/backend.ts') ?? ''
  check(
    '④ store 复用 R3 参数（单次 3s / 总限 30s）',
    /timeoutMs: ATTEMPT_TIMEOUT_MS/.test(storeSource) &&
      /timeoutMs: POLL_TIMEOUT_MS/.test(storeSource) &&
      ATTEMPT_TIMEOUT_MS === 3_000 &&
      POLL_TIMEOUT_MS === 30_000,
    `ATTEMPT=${ATTEMPT_TIMEOUT_MS}ms POLL=${POLL_TIMEOUT_MS}ms`,
  )
}

try {
  console.log('[smoke-backend-store] 假时钟 + 假 attempt（不联网、不起服务）')
  await pathUnreachableThenReady()
  await pathAlwaysDown()
  await pathRetryRoundGuard()
  pathStaticGuards()
} catch (error) {
  console.error(
    `[smoke-backend-store] 异常：${error instanceof Error ? error.message : String(error)}`,
  )
  checks.push(false)
}

const failed = checks.filter((ok) => !ok).length
console.log(
  `[smoke-backend-store] 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`,
)
process.exitCode = failed === 0 ? 0 : 1
// Windows：断言后立即 process.exit() 会踩 libuv 断言崩溃，统一 500ms 兜底退出
setTimeout(() => {
  process.exit(process.exitCode ?? 0)
}, 500)
