/** 总控台交互回归：真实纯函数 + 真实 Zustand store，离线 HTTP/SSE 替身。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import ts from 'typescript'
import { create } from 'zustand'
import * as core from '../src/stores/console-core.ts'
import * as profileCore from '../src/stores/profiles-core.ts'
import { ApiError, toApiError } from '../src/api/client/errors.ts'

let checks = 0
function check(name, value) { assert.ok(value, name); checks++; console.log('[PASS]', name) }
const message = (role, content, timestamp = 't') => ({ role, content, timestamp,
  thinking: null, references: [], intent: null, placeholder: false, message: null,
  finishReason: 'stop', aborted: false })
const turn = (query, answer, timestamp) => [message('user', query, timestamp), message('assistant', answer, timestamp)]
const many = Array.from({ length: 101 }, (_, i) => turn('问题' + i, '回答' + i, String(i))).flat()
const kept = core.trimConsoleMessages(many)
check('保留 100 轮完整问答，删除最早一对', kept.length === 200 && kept[0].content === '问题1' && kept.at(-1).content === '回答100')
check('搜索不到已删除记录', core.searchConsoleMessages(kept, '问题0').length === 0)
const history = [...turn('火球术效果', '火焰爆发', 'a'), ...turn('安营扎寨', 'Long REST', 'b')]
check('提问命中时显示完整回答', core.searchConsoleMessages(history, '火球').length === 2)
check('回答搜索忽略大小写与首尾空格', core.searchConsoleMessages(history, '  rest  ')[0].message.content === '安营扎寨')
check('匹配保留真实索引，不给旧结果刷新按钮', core.searchConsoleMessages(history, '火球')[1].index === 1 && core.latestConsoleTurn(history).answerIndex === 3)
check('空白搜索恢复全部会话', core.searchConsoleMessages(history, '   ').length === 4)
check('没有完成回答时无刷新目标', core.latestConsoleTurn([message('user', '等待中')]) === null)

let saved = history
let callbacks
let posts = []
let deferred = null
let shouldReject = false
let hasApiKey = true
let deleteRequest
let finishDelete
const apiRequest = async (method, url, options) => {
  if (method === 'get') return deferred ? await deferred : saved
  if (method === 'delete') {
    deleteRequest = { url, ...options.query }
    return new Promise((resolve, reject) => {
      finishDelete = () => {
        if (shouldReject) { reject(new Error('拒绝删除')); return }
        saved = saved.slice(0, -2)
        resolve()
      }
    })
  }
  if (url.includes('/cancel')) return {}
  posts.push(options.body)
  if (shouldReject) throw new ApiError({ code: 'TASK_INVALID', message: '过期目标' })
  return { taskId: 'task-' + posts.length }
}
const source = fs.readFileSync(new URL('../src/stores/console.ts', import.meta.url), 'utf8')
const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022,
  module: ts.ModuleKind.CommonJS } }).outputText
const modules = {
  zustand: { create }, '@/api/client': { apiRequest, toApiError,
    connectSse: (_url, hooks) => { callbacks = hooks; return { close() {} } } },
  '@/api/base': { apiUrl: value => value }, './console-core.ts': core,
  '@/lib/require-llm-api': { requireLlmApi: async (page) => {
    assert.equal(page, 'play')
    if (!hasApiKey) throw new ApiError({ code: 'LLM_NOT_CONFIGURED', message: '尚未配置' })
  } },
  './profiles-core.ts': profileCore,
}
const module = { exports: {} }
new Function('require', 'module', 'exports', code)(name => {
  if (!(name in modules)) throw new Error('Unexpected import ' + name)
  return modules[name]
}, module, module.exports)
const store = module.exports.useConsoleStore
const settle = () => new Promise(resolve => setImmediate(resolve))
store.getState().ensureProfile('甲', 1)
await settle()
hasApiKey = false
check('缺少 Key 时不发送任务、不写入提问、不触发旧红色告警',
  !(await store.getState().send('未配置时应保留草稿')) && posts.length === 0 &&
  store.getState().messages.length === history.length && !store.getState().alertOpen)
hasApiKey = true
await store.getState().regenerate()
check('刷新复用最新提问并携带 canonical timestamp', posts.length === 1 && posts[0].query === '安营扎寨' && posts[0].retryOf === 'b')
check('刷新中不重复追加提问', store.getState().messages.length === 3 && store.getState().messages.at(-1).role === 'user')
await store.getState().regenerate()
await store.getState().send('不应并发')
check('请求及流式期间防重复点击', posts.length === 1)
callbacks.onEvent({ event: 'error', data: JSON.stringify({ errorCode: 'LLM_INVALID_KEY', message: '错误' }) })
check('刷新失败保留原回答和明确错误码', store.getState().messages.at(-1).content === 'Long REST' && store.getState().error.code === 'LLM_INVALID_KEY')
await store.getState().regenerate()
callbacks.onEvent({ event: 'done', data: JSON.stringify({ finishReason: 'aborted' }) })
await settle()
check('刷新取消后恢复原回答', store.getState().messages.length === 4 && store.getState().messages.at(-1).content === 'Long REST')
await store.getState().regenerate()
callbacks.onEvent({ event: 'token', data: JSON.stringify({ delta: '新答案' }) })
saved = [...history.slice(0, -1), message('assistant', '新答案', 'new-timestamp')]
callbacks.onEvent({ event: 'done', data: JSON.stringify({ finishReason: 'stop', result: { intent: 'fallback', references: [] } }) })
await settle()
check('刷新成功替换回答，回读 canonical 时间戳', store.getState().messages.length === 4 && store.getState().messages.at(-1).timestamp === 'new-timestamp')
shouldReject = true
await store.getState().regenerate()
check('创建任务失败也不丢原回答', store.getState().messages.at(-1).content === '新答案')
shouldReject = false
await store.getState().regenerate()
const oldCallbacks = callbacks
store.getState().ensureProfile('乙', 2)
saved = []
await settle()
oldCallbacks.onEvent({ event: 'error', data: JSON.stringify({ errorCode: 'LLM_INVALID_KEY', message: '旧档案错误' }) })
check('旧档案迟到的事件不污染新档案', store.getState().profile === '乙' && store.getState().error === null)
let release
deferred = new Promise(resolve => { release = resolve })
const oldRead = store.getState().refreshSession()
deferred = null
saved = []
store.getState().ensureProfile('乙', 3)
release(history)
await oldRead
await settle()
check('同档案换 epoch 后旧响应失效', store.getState().profile === '乙' && store.getState().messages.length === 0)
let publications = 0
const unsubscribe = store.subscribe((state, previous) => { if (state.stream !== previous.stream) publications++ })
await store.getState().send('流式压力回归')
const beforeBurst = publications
for (let i = 0; i < 200; i++) callbacks.onEvent({ event: 'thinking', data: JSON.stringify({ delta: '思' }) })
callbacks.onEvent({ event: 'token', data: JSON.stringify({ delta: '完整正文' }) })
check('高频增量不会逐条发布 UI 状态', publications === beforeBurst)
await new Promise(resolve => setTimeout(resolve, 110))
check('合并发布不丢思考或正文', store.getState().stream.thinking.length === 200 && store.getState().stream.content === '完整正文' && publications === beforeBurst + 1)
callbacks.onEvent({ event: 'token', data: JSON.stringify({ delta: '末尾' }) })
saved = [...turn('流式压力回归', '完整正文末尾', 'batch-done')]
callbacks.onEvent({ event: 'done', data: JSON.stringify({ finishReason: 'stop' }) })
check('终局立即包含尚未发布的末尾增量', store.getState().messages.at(-1).content === '完整正文末尾' && store.getState().taskId === null)
await settle()
await new Promise(resolve => setTimeout(resolve, 100))
check('done 后的定时器不会恢复流式状态', store.getState().stream.phase === 'idle')
await store.getState().send('终止待发布更新')
callbacks.onEvent({ event: 'token', data: JSON.stringify({ delta: '不得迟到' }) })
callbacks.onEvent({ event: 'error', data: JSON.stringify({ errorCode: 'LLM_UPSTREAM_ERROR', message: '无正文' }) })
await new Promise(resolve => setTimeout(resolve, 100))
check('error 即时恢复按钮且取消待发布更新', store.getState().taskId === null && store.getState().stream.phase === 'idle' && store.getState().error.code === 'LLM_UPSTREAM_ERROR')
await store.getState().send('切档前排队')
callbacks.onEvent({ event: 'thinking', data: JSON.stringify({ delta: '旧档案内容' }) })
saved = []
store.getState().ensureProfile('丙', 4)
await settle()
await new Promise(resolve => setTimeout(resolve, 100))
check('切档取消待发布定时器', store.getState().profile === '丙' && store.getState().stream.thinking === '' && store.getState().messages.length === 0)
saved = history
await store.getState().refreshSession()
await assert.rejects(store.getState().deleteLatest('a'))
check('旧回答不会发起删除', deleteRequest === undefined)
const deleting = store.getState().deleteLatest('b')
const beforeDeleteSend = posts.length
await store.getState().send('不应在删除中发送')
check('删除请求锁定当前档案与最新回答', deleteRequest.profile === '丙' &&
  deleteRequest.url === '/api/console/session/latest' && deleteRequest.timestamp === 'b' &&
  posts.length === beforeDeleteSend && store.getState().messages.length === 4)
shouldReject = true
finishDelete()
await assert.rejects(deleting)
check('服务端拒绝时保留问答', store.getState().messages.length === 4 && !store.getState().deleting)
shouldReject = false
const confirmed = store.getState().deleteLatest('b')
finishDelete()
await confirmed
check('服务端成功后成对删除，搜索同步更新', store.getState().messages.length === 2 &&
  core.searchConsoleMessages(store.getState().messages, '安营').length === 0)
unsubscribe()
store.getState().reset()
console.log(`[smoke-console-controls] ${checks}/${checks} passed`)
