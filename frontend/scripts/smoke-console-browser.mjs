/** 浏览器压力回归。需启动前端；Playwright 可由 CURTAIN_PLAYWRIGHT_MODULE 指定。
 * 所有生成/取消/会话请求均被拦截为合成数据，绝不写真实会话或请求模型。
 */
import assert from 'node:assert/strict'
const { chromium } = await import(process.env.CURTAIN_PLAYWRIGHT_MODULE || 'playwright')
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 832 } })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  let canonical = []
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/system/config') {
      return route.fulfill({ json: {
        llm: { mode: 'global', global: { baseUrl: 'https://example.invalid', model: 'synthetic', hasApiKey: true }, pages: {} },
        generation: { consoleMaxTokens: 8192, npcMaxTokens: 8192 },
        archivePolicy: 'ask', activeProfile: null, showOriginalModuleName: true, memoryPointsEnabled: false,
        npcPortraitStyle: 'official',
      } })
    }
    if (url.pathname === '/api/console/session') {
      return route.fulfill({ json: canonical })
    }
    if (url.pathname === '/api/console/chat') return route.fulfill({ json: { taskId: 'synthetic-browser' } })
    if (url.pathname.endsWith('/cancel')) return route.fulfill({ json: {} })
    if (route.request().method() !== 'GET') throw new Error('Unexpected mutation blocked: ' + url.pathname)
    return route.continue()
  })
  await page.goto((process.env.CURTAIN_FRONTEND_URL || 'http://localhost:5173') + '/#/play')
  await page.getByRole('region', { name: '总控台对话记录' }).waitFor()
  await page.waitForTimeout(800)
  const history = await page.evaluate(async () => {
    window.__consoleStoreUrl ??= performance.getEntriesByType('resource').find(item => new URL(item.name).pathname === '/src/stores/console.ts').name
    const { useConsoleStore: store } = await import(window.__consoleStoreUrl)
    const base = { thinking: null, references: [], intent: 'fallback', placeholder: false,
      message: null, finishReason: 'stop', aborted: false, timestamp: 'synthetic' }
    const history = Array.from({ length: 99 }, (_, i) => [
      { ...base, role: 'user', content: '人工问题' + i },
      { ...base, role: 'assistant', thinking: '此前合成思考。'.repeat(400),
        content: '**结论**：注意站位。\n\n| 条件 | 风险 |\n| --- | --- |\n| 分散 | 较低 |\n\n- 掩体\n- 治疗' },
    ]).flat()
    // 用真实 connectSse 包装器消费人工 EventSource，不触达后端任务。
    window.__sources = []
    window.EventSource = class extends EventTarget {
      readyState = 1
      constructor() { super(); window.__sources.push(this); queueMicrotask(() => this.onopen?.()) }
      close() { this.readyState = 2 }
    }
    store.setState({ profile: '合成档案', messages: history, hydration: 'ready', profileRequired: false })
    await store.getState().send('浏览器合成问题')
    return history
  })
  await page.getByRole('button', { name: '停止生成', exact: true }).waitFor({ timeout: 3000 })
  assert.equal(await page.getByRole('region', { name: '总控台对话记录' }).getByText(/此前合成思考/).count(), 0)
  const result = await page.evaluate(async () => {
    window.__consoleStoreUrl ??= performance.getEntriesByType('resource').find(item => new URL(item.name).pathname === '/src/stores/console.ts').name
    const { useConsoleStore: store } = await import(window.__consoleStoreUrl)
    const source = window.__sources.at(-1)
    const gaps = []
    let previous = performance.now(), updates = 0, count = 0
    const unsubscribe = store.subscribe((state, old) => { if (state.stream !== old.stream) updates++ })
    const heartbeat = setInterval(() => { const now = performance.now(); gaps.push(now - previous); previous = now }, 16)
    const start = performance.now()
    await new Promise(resolve => {
      const feed = setInterval(() => {
        for (let i = 0; i < 20; i++) {
          source.dispatchEvent(new MessageEvent(count < 1200 ? 'thinking' : 'token',
            { data: JSON.stringify({ delta: count < 1200 ? '合成思考。' : '人工正文。' }) }))
          count++
        }
        if (count === 2400) { clearInterval(feed); resolve() }
      }, 4)
    })
    await new Promise(resolve => setTimeout(resolve, 100))
    clearInterval(heartbeat); unsubscribe()
    return { events: count, updates, thinking: store.getState().stream.thinking.length,
      content: store.getState().stream.content.length, maxHeartbeatGap: Math.max(...gaps),
      seconds: (performance.now() - start) / 1000 }
  })
  assert.equal(result.thinking, 6000)
  assert.equal(result.content, 6000)
  assert.ok(result.updates < 50, JSON.stringify(result))
  assert.ok(result.maxHeartbeatGap < 1000, JSON.stringify(result))
  // 未发布的最后 token 必须随 done 立即进入最终气泡，停止按钮随之消失。
  canonical = [...history, { ...history[0], content: '浏览器合成问题' },
    { ...history[1], content: '人工正文。'.repeat(1200) + '末尾', thinking: '合成思考。'.repeat(1200) }]
  await page.evaluate(() => {
    const source = window.__sources.at(-1)
    source.dispatchEvent(new MessageEvent('token', { data: JSON.stringify({ delta: '末尾' }) }))
    source.dispatchEvent(new MessageEvent('done', { data: JSON.stringify({ finishReason: 'stop', result: { intent: 'fallback' } }) }))
  })
  await page.waitForTimeout(150)
  assert.equal(await page.getByRole('button', { name: '停止生成', exact: true }).count(), 0)
  assert.equal(await page.getByRole('button', { name: '发送', exact: true }).count(), 1)
  const terminal = await page.evaluate(async () => {
    window.__consoleStoreUrl ??= performance.getEntriesByType('resource').find(item => new URL(item.name).pathname === '/src/stores/console.ts').name
    const { useConsoleStore: store } = await import(window.__consoleStoreUrl)
    return { content: store.getState().messages.at(-1).content, phase: store.getState().stream.phase }
  })
  assert.ok(terminal.content.endsWith('末尾'))
  assert.equal(terminal.phase, 'idle')
  await page.getByRole('textbox', { name: '总控台输入' }).fill('交互仍然可用')
  assert.equal(await page.getByRole('textbox', { name: '总控台输入' }).inputValue(), '交互仍然可用')
  assert.deepEqual(errors, [])
  console.log(JSON.stringify({ ...result, errors, checks: '100轮容量、历史折叠、真实SSE消费、末尾不丢失、终局按钮、输入响应' }))
} finally { await browser.close() }
