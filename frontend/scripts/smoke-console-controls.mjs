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
const apiRequest = async (method, url, options) => {
  if (method === 'get') return deferred ? await deferred : saved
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
store.getState().reset()
console.log(`[smoke-console-controls] ${checks}/${checks} passed`)
