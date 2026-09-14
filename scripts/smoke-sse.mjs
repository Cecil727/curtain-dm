#!/usr/bin/env node
/**
 * R3 SSE 封装冒烟（一次性、有界闭环；验收标准 #4）。
 *
 * 做法：**直接加载前端真实封装** `frontend/src/api/client/sse.ts`
 * （Node 24 原生 type stripping，免编译；这也是该模块运行时 import 必须带 `.ts` 后缀的原因），
 * 连 `backend/scripts/mock_sse.py` 起的 8757 mock 服务：
 *
 *   阶段 1：订阅命名事件 → 收到 ≥2 条 → `close()` 主动关闭（验证订阅 + 关闭）
 *   阶段 2：再连一次 → `AbortSignal.abort()` 主动中断 → 回调必须为 `ABORTED`（验证中断）
 *
 * 全程有界：脚本自带 10s 总死线，无论如何都会退出（不依赖外层 taskkill 才结束）。
 *
 * 用法：
 *   node scripts/smoke-sse.mjs [url]
 *   # 默认 url = http://127.0.0.1:8757/mock/sse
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

/** 验收口径：至少收到 2 条事件。 */
const REQUIRED_EVENTS = 2

/** 脚本总死线（ms）：无论如何都会退出。 */
const DEADLINE_MS = 10_000

const deadline = setTimeout(() => {
  console.error(`[smoke-sse] FAIL：超过 ${DEADLINE_MS}ms 总死线仍未完成`)
  process.exit(1)
}, DEADLINE_MS)

/**
 * 阶段 1：连上、收事件、主动关闭。
 * @param {string} url SSE 地址
 * @returns {Promise<{ received: { event: string, data: string }[], closed: boolean }>}
 */
function connectAndCollect(url) {
  return new Promise((resolve, reject) => {
    /** @type {{ event: string, data: string }[]} */
    const received = []
    const connection = connectSse(
      url,
      {
        onOpen: () => console.log('[smoke-sse] onopen：连接已建立'),
        onEvent: (event) => {
          received.push({ event: event.event, data: event.data })
          console.log(`[smoke-sse] event=${event.event} id=${event.lastEventId || '-'} data=${event.data}`)
          if (received.length >= REQUIRED_EVENTS) {
            connection.close()
            resolve({ received, closed: connection.closed })
          }
        },
        onError: (error) => reject(error),
      },
      { events: ['tick', 'done'], connectTimeoutMs: 5_000 },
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
  console.log(
    `[smoke-sse] PASS 阶段 1：收到 ${first.received.length} 条事件（要求 ≥${REQUIRED_EVENTS}），close() 后 closed=${first.closed}`,
  )

  const second = await connectThenAbort(targetUrl)
  console.log(`[smoke-sse] PASS 阶段 2：主动中断回调 code=${second.code}，closed=${second.closed}`)

  clearTimeout(deadline)
  console.log('[smoke-sse] 全部通过')
  // ⚠️ Node 24 实验性 EventSource（undici）在 Windows 上立刻 process.exit 会踩 libuv 断言
  // （UV_HANDLE_CLOSING，退出码 0xC0000409）——纯退出拆除噪声，不影响断言结果。
  // 改为：设 exitCode 让事件循环自然排空；500ms 兑底强制退出（句柄已沉降，不再触发断言）。
  process.exitCode = 0
  setTimeout(() => process.exit(0), 500)
} catch (error) {
  clearTimeout(deadline)
  console.error(`[smoke-sse] FAIL：${error instanceof Error ? error.message : String(error)}`)
  process.exit(1)
}
