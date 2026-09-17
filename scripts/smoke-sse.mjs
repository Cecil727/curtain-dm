#!/usr/bin/env node
/**
 * SSE 封装冒烟（一次性、有界闭环；验收标准 #4）。
 *
 * 做法：**直接加载前端真实封装** `frontend/src/api/client/sse.ts`
 * （Node 24 原生 type stripping，免编译；这也是该模块运行时 import 必须带 `.ts` 后缀的原因），
 * 连 `backend/scripts/mock_sse.py` 起的 8757 mock 服务：
 *
 *   阶段 1：订阅命名事件 → 收满「thinking* → token* → done」→ `close()` 主动关闭
 *           （验证订阅 + 顺序契约 + 关闭）
 *   阶段 2：再连一次 → `AbortSignal.abort()` 主动中断 → 回调必须为 `ABORTED`（验证中断）
 *
 * 顺序断言（R3 静态扩展，PRD v2.11 四事件契约）：
 *   ① 至少 :data:`REQUIRED_THINKING` 条 `thinking`；
 *   ② 全部 `thinking` 出现在首条 `token` **之前**（推理型模型典型流序 thinking* → token*）；
 *   ③ `done` 恰好一条且是最后一条（终局事件）；④ 事件 `id` 严格递增（SSE `id:` 续传游标）。
 *
 * 全程有界：脚本自带 10s 总死线，无论如何都会退出（不依赖外层 taskkill 才结束）。
 *
 * 用法：
 *   node --experimental-eventsource scripts/smoke-sse.mjs [url]
 *   # 默认 url = http://127.0.0.1:8757/mock/sse
 *
 * ⚠️ 本脚本需**常驻 mock 服务**才能实跑（`backend/scripts/mock_sse.py` @8757）；
 * 本轮（R3）codex 侧只做静态直载断言，实跑归监督方 L1。
 */

import { connectSse } from '../frontend/src/api/client/sse.ts'

// Node 的原生 EventSource 是 **flag-gated**（本机实测 Node 24.15.0 默认
// `typeof EventSource === 'undefined'`），缺 flag 时直接给出可照抄的命令而不是抛栈。
if (typeof EventSource === 'undefined') {
  console.error('[smoke-sse] 当前 Node 未暴露原生 EventSource，请加 flag 重跑：')
  console.error('[smoke-sse]   node --experimental-eventsource scripts/smoke-sse.mjs http://127.0.0.1:8757/mock/sse')
  process.exit(2)
}

/** mock SSE 服务地址（backend/scripts/mock_sse.py 固定 8757）。 */
const targetUrl = process.argv[2] ?? 'http://127.0.0.1:8757/mock/sse'

/** 验收口径：至少收到 2 条事件（R3 起含 thinking / token / done 三类）。 */
const REQUIRED_EVENTS = 2

/** 验收口径：至少 2 条思维链事件（mock 固定吐 2 条）。 */
const REQUIRED_THINKING = 2

/** 脚本总死线（ms）：无论如何都会退出。 */
const DEADLINE_MS = 10_000

/** 断言收集（收尾统一汇总成退出码）。 */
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

const deadline = setTimeout(() => {
  console.error(`[smoke-sse] FAIL：超过 ${DEADLINE_MS}ms 总死线仍未完成`)
  process.exit(1)
}, DEADLINE_MS)

/**
 * 阶段 1：连上、收满「thinking* → token* → done」、主动关闭。
 * @param {string} url SSE 地址
 * @returns {Promise<{ received: { event: string, data: string, id: string }[], closed: boolean }>}
 */
function connectAndCollect(url) {
  return new Promise((resolve, reject) => {
    /** @type {{ event: string, data: string, id: string }[]} */
    const received = []
    const connection = connectSse(
      url,
      {
        onOpen: () => console.log('[smoke-sse] onopen：连接已建立'),
        onEvent: (event) => {
          received.push({ event: event.event, data: event.data, id: event.lastEventId })
          console.log(
            `[smoke-sse] event=${event.event} id=${event.lastEventId || '-'} data=${event.data}`,
          )
          if (event.event === 'done') {
            connection.close()
            resolve({ received, closed: connection.closed })
          }
        },
        onError: (error) => reject(error),
      },
      { events: ['thinking', 'token', 'done'], connectTimeoutMs: 5_000 },
    )
  })
}

/**
 * 阶段 2：连上后立刻 abort，验证「主动中断」回调。
 * @param {string} url SSE 地址
 * @returns {Promise<{ code: string, closed: boolean }>}
 */
function connectThenAbort(url) {
  return new Promise((resolve, reject) => {
    const controller = new AbortController()
    const connection = connectSse(
      url,
      {
        onOpen: () => {
          console.log('[smoke-sse] 第二次连接 onopen → 立刻 abort()')
          controller.abort()
        },
        onError: (error) => {
          if (error.code === 'ABORTED') {
            resolve({ code: error.code, closed: connection.closed })
            return
          }
          reject(error)
        },
      },
      { signal: controller.signal, connectTimeoutMs: 5_000 },
    )
  })
}

try {
  console.log(`[smoke-sse] 目标：${targetUrl}`)

  const first = await connectAndCollect(targetUrl)
  const kinds = first.received.map((item) => item.event)
  const ids = first.received.map((item) => Number(item.id))
  const thinkingCount = kinds.filter((kind) => kind === 'thinking').length
  const doneCount = kinds.filter((kind) => kind === 'done').length
  const firstTokenIndex = kinds.indexOf('token')
  const lastThinkingIndex = kinds.lastIndexOf('thinking')

  check(
    `阶段 1 收到 ≥${REQUIRED_EVENTS} 条事件`,
    first.received.length >= REQUIRED_EVENTS,
    `收到 ${first.received.length} 条：${kinds.join(' → ')}`,
  )
  check(
    '阶段 1 close() 后连接已关闭',
    first.closed === true,
    `closed=${first.closed}`,
  )
  check(
    `阶段 1 thinking 条数 ≥${REQUIRED_THINKING}`,
    thinkingCount >= REQUIRED_THINKING,
    `thinking=${thinkingCount}`,
  )
  check(
    '阶段 1 全部 thinking 先于首条 token（thinking* → token*）',
    firstTokenIndex >= 0 && lastThinkingIndex >= 0 && lastThinkingIndex < firstTokenIndex,
    `lastThinking=${lastThinkingIndex} firstToken=${firstTokenIndex}`,
  )
  check(
    '阶段 1 done 恰好一条且在末尾（终局事件）',
    doneCount === 1 && kinds[kinds.length - 1] === 'done',
    `done=${doneCount} last=${kinds[kinds.length - 1]}`,
  )
  check(
    '阶段 1 事件 id 严格递增（SSE 续传游标）',
    ids.every((id, index) => Number.isInteger(id) && (index === 0 ? id >= 1 : id > ids[index - 1])),
    `ids=[${ids.join(', ')}]`,
  )

  const second = await connectThenAbort(targetUrl)
  check(
    '阶段 2 主动中断回调 code=ABORTED 且连接已关闭',
    second.code === 'ABORTED' && second.closed === true,
    `code=${second.code} closed=${second.closed}`,
  )

  clearTimeout(deadline)
  const failed = checks.filter((ok) => !ok).length
  console.log(`[smoke-sse] 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`)
  // ⚠️ Node 24 实验性 EventSource（undici）在 Windows 上立刻 process.exit 会踩 libuv 断言
  // （UV_HANDLE_CLOSING，退出码 0xC0000409）——纯退出拆除噪声，不影响断言结果。
  // 改为：设 exitCode 让事件循环自然排空；500ms 兑底强制退出（句柄已沉降，不再触发断言）。
  process.exitCode = failed === 0 ? 0 : 1
  setTimeout(() => process.exit(process.exitCode ?? 0), 500)
} catch (error) {
  clearTimeout(deadline)
  console.error(`[smoke-sse] FAIL：${error instanceof Error ? error.message : String(error)}`)
  process.exit(1)
}
