#!/usr/bin/env node
/** D7R1 NPC 窗口对话纯计算与假 fetch 冒烟，无网络无服务。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import {
  NPC_CHAT_MODES, initialNpcChatState, setNpcChatMode, npcQueryValid,
  boundedHistory, startNpcChat, failNpcChat, reduceNpcChatEvent,
} from '../src/stores/npc-chat-core.ts'
import { assemblyDisabled, NPC_ZERO_ID } from '../src/stores/prepare-core.ts'
import { streamStateToMessage, initialStreamState } from '../src/stores/console-core.ts'
import { apiRequest } from '../src/api/client/http.ts'
import { ApiError } from '../src/api/client/errors.ts'

let count = 0
function check(name, value) { assert.ok(value, name); count += 1 }
const read = (path) => fs.readFileSync(new URL('../src/' + path, import.meta.url), 'utf8')
const initial = initialNpcChatState()
check('初始内存态', initial.mode === 'normal' && initial.messages.length === 0 && !initial.busy)
check('三模式标签', NPC_CHAT_MODES.map((row) => row.label).join('/') === '常态/预言/海龟汤')
check('空问题', !npcQueryValid('') && !npcQueryValid('  '))
check('4000 字边界', npcQueryValid('字'.repeat(4000)) && !npcQueryValid('字'.repeat(4001)))
check('Unicode 计数', npcQueryValid('😀'.repeat(4000)) && !npcQueryValid('😀'.repeat(4001)))
let state = startNpcChat(initial, '是谁？')
check('发送追加用户', state.busy && state.messages[0].role === 'user' && state.messages[0].content === '是谁？')
check('发送重入拒绝', startNpcChat(state, 'second') === state)
check('无效问题拒绝', startNpcChat(initial, '') === initial)
check('坏事件无变化', reduceNpcChatEvent(state, 'token', 'bad') === state)
check('未知事件无变化', reduceNpcChatEvent(state, 'unknown', '{}') === state)
state = reduceNpcChatEvent(state, 'thinking', '{"delta":"思考"}')
state = reduceNpcChatEvent(state, 'thinking', '{"delta":"依据"}')
check('思维链累积', state.stream.thinking === '思考依据')
state = reduceNpcChatEvent(state, 'token', '{"delta":"是"}')
state = reduceNpcChatEvent(state, 'token', '{"delta":"。"}')
check('正文累积', state.stream.content === '是。')
state = setNpcChatMode(state, 'prophecy')
check('流中切模式保留正文历史', state.mode === 'prophecy' && state.busy && state.stream.content === '是。' && state.messages.length === 1)
state = reduceNpcChatEvent(state, 'done', JSON.stringify({
  finishReason: 'length', result: { mode: 'normal', references: [
    { docId: 'g', titlePath: '规则', score: 0.01, scope: 'global' },
    { docId: 'm', titlePath: '模组', score: 0.02, scope: 'module' },
  ] },
}))
check('done 收尾', !state.busy && state.messages.length === 2 && state.stream.phase === 'idle')
check('length 合法终局', state.messages[1].finishReason === 'length')
check('依据保留', state.messages[1].references.length === 2)
check('思维链历史保留', state.messages[1].thinking === '思考依据')
check('done 不覆盖下一条模式', state.mode === 'prophecy')
check('终局后迟到事件忽略', reduceNpcChatEvent(state, 'token', '{"delta":"late"}') === state)
const aborted = reduceNpcChatEvent(startNpcChat(state, '停止'), 'done', '{"finishReason":"aborted"}')
check('取消保留历史', !aborted.busy && aborted.messages.at(-1).aborted)
const failed = reduceNpcChatEvent(startNpcChat(state, '错误'), 'error', '{"errorCode":"LLM_INVALID_KEY","message":"Key 无效"}')
check('error 单终局', !failed.busy && failed.error === 'Key 无效' && failed.stream.phase === 'idle')
check('错误不伪装 assistant 成功', failed.messages.at(-1).role === 'user')
check('创建失败收尾', !failNpcChat(startNpcChat(initial, 'a'), '失败').busy)
const message = (content, role = 'assistant') => ({ ...streamStateToMessage(initialStreamState()), content, role })
const history = boundedHistory(Array.from({ length: 30 }, (_, index) => message(String(index))))
check('history 最多20条', history.length === 20 && history[0].content === '10')
const large = boundedHistory([message('旧'), message('字'.repeat(9000))])
check('history 字数上限', large.length === 1 && Array.from(large[0].content).length === 8000)
const unicode = boundedHistory([message('😀'.repeat(9000))])
check('history 不切代理对', Array.from(unicode[0].content).length === 8000 && unicode[0].content.startsWith('😀'))
check('history 只含 role/content', history.every((row) => Object.keys(row).sort().join('/') === 'content/role'))
check('history 不携带推理依据', !JSON.stringify(history).includes('references') && !JSON.stringify(history).includes('thinking'))
check('history 排序', boundedHistory(state.messages)[0].content === '是谁？')
check('history 输入不变', state.messages.length === 2 && state.messages[1].references.length === 2)
check('0号 assemblyDisabled 返回false', assemblyDisabled(NPC_ZERO_ID, new Set(), false) === false)
check('0号忙时禁用', assemblyDisabled(NPC_ZERO_ID, new Set(), true))
const section = read('pages/prepare/candidate-parse-section.tsx')
const store = read('stores/prepare.ts')
const dialog = read('components/npc/npc-chat-panel.tsx')
const library = read('pages/prepare/module-npc-section.tsx')
check('装配列表0号旁路', section.includes('candidates && parsedItems.length > 0') &&
  section.includes('item.id === NPC_ZERO_ID || (memoryState?.confirmed && candidates?.selectedIds.includes(item.id))'))
check('删除过期占位', !section.includes('0 号装配将在 D6R4'))
check('勾选删除保护仍在', (store.match(/if \(id === NPC_ZERO_ID\) return/g) ?? []).length === 2)
check('已装配NPC按npcId唤起', library.includes('openNpcWindow(item.npcId, displayName)'))
check('Dialog宿主退役', !library.includes('NpcChatDialog') && !library.includes('chatOpen'))
check('所有roster行可唤起', !library.includes('开团后实装（D7）') && library.includes('}>对话测试</Button>'))
check('三段式窗口容器', dialog.includes('h-dvh') && dialog.includes('<header') && dialog.includes('<form'))
check('气泡复用', dialog.includes('<MessageBubble') && dialog.includes('streamStateToMessage'))
check('四事件', dialog.includes("events: ['thinking', 'token', 'done', 'error']"))
check('便捷门面', dialog.includes("'/api/npc/chat'"))
check('历史裁剪发送', dialog.includes('history: boundedHistory(previous.messages)'))
check('模式局部态', dialog.includes('useState(initialNpcChatState)') && !dialog.includes('localStorage'))
check('窗口无主窗epoch/store依赖', !dialog.includes('useProfilesStore') && !dialog.includes('usePrepareStore') && !dialog.includes('openedEpoch'))
check('立绘blob与释放', dialog.includes("responseType: 'blob'") && dialog.includes('URL.revokeObjectURL'))
check('卸载关闭SSE取消任务', dialog.includes('alive.current = false') && dialog.includes("'/api/tasks/{task_id}/cancel'"))
check('创建竞态取消', dialog.includes('if (!alive.current)') && dialog.includes('task_id: created.taskId'))
check('固定立绘可滚动消息', dialog.includes('h-32 shrink-0') && dialog.includes('min-h-0 flex-1 space-y-3 overflow-y-auto'))
const vault = read('pages/vault/api-management-section.tsx')
check('NPC端点可配置', vault.includes('<EndpointForm target="npc"'))
const originalFetch = globalThis.fetch
try {
  let request
  globalThis.fetch = async (_url, options) => {
    request = JSON.parse(options.body)
    return new Response(JSON.stringify({ taskId: 'fake', kind: 'npc_chat', status: 'pending' }))
  }
  const created = await apiRequest('post', '/api/npc/chat', { body: {
    npcId: 'n', mode: 'soup', query: '是否属实？', history: boundedHistory(state.messages),
  } })
  check('类型化client创建', created.kind === 'npc_chat' && created.taskId === 'fake')
  check('client请求模式历史', request.mode === 'soup' && request.history.length === 2)
  for (const [status, code] of [[409, 'PROFILE_REQUIRED'], [404, 'NPC_NOT_FOUND'], [422, 'TASK_INVALID']]) {
    globalThis.fetch = async () => new Response(JSON.stringify({ errorCode: code, message: 'fake' }), { status })
    let error
    try { await apiRequest('post', '/api/npc/chat', { body: { npcId: 'n', mode: 'normal', query: 'q' } }) }
    catch (caught) { error = caught }
    check('client错误矩阵 ' + code, error instanceof ApiError && error.code === code && error.httpStatus === status)
  }
  globalThis.fetch = async () => new Response(JSON.stringify({exists: true, items: [
    {role: 'user', content: '问题', mode: 'normal', createdAt: '2026-10-16T00:00:00Z', taskId: 'fake'},
    {role: 'assistant', content: '回答', mode: 'normal', createdAt: '2026-10-16T00:00:01Z', taskId: 'fake'},
  ]}))
  const session = await apiRequest('get', '/api/npc/{npcId}/session', {pathParams: {npcId: 'n'}})
  check('session全量camelCase', session.exists && session.items.length === 2 && session.items[0].taskId === 'fake')
  const schema = read('api/schema.d.ts')
  check('session生成契约', schema.includes('/api/npc/{npcId}/session') && schema.includes('NpcSessionResponse'))
} finally { globalThis.fetch = originalFetch }
console.log('[smoke-npc-chat] ' + count + '/' + count + ' 断言通过')
process.exitCode = 0
setTimeout(() => process.exit(process.exitCode ?? 0), 500).unref()
