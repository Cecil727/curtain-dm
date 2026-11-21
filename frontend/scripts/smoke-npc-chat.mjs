#!/usr/bin/env node
/** D7R1 NPC 窗口对话纯计算与假 fetch 冒烟，无网络无服务。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import ts from 'typescript'
import {
  NPC_CHAT_MODES, initialNpcChatState, setNpcChatMode, npcQueryValid,
  startNpcChat, failNpcChat, reduceNpcChatEvent, latestNpcAnswer,
} from '../src/stores/npc-chat-core.ts'
import { assemblyDisabled, NPC_ZERO_ID } from '../src/stores/prepare-core.ts'
import { apiRequest } from '../src/api/client/http.ts'
import { ApiError } from '../src/api/client/errors.ts'

let count = 0
function check(name, value) { assert.ok(value, name); count += 1 }
const read = (path) => fs.readFileSync(new URL('../src/' + path, import.meta.url), 'utf8')
const initial = initialNpcChatState()
check('初始内存态', initial.mode === 'normal' && initial.messages.length === 0 && !initial.busy)
check('三模式标签', NPC_CHAT_MODES.map((row) => row.label).join('/') === '常态/预言/通神')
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
const persistedTurn = reduceNpcChatEvent(startNpcChat(initial, '新问'), 'done', '{"finishReason":"stop"}', 'new-task')
check('成功终局为问答绑定同一个持久任务标识', persistedTurn.messages.every((message) => message.taskId === 'new-task'))
check('只有最新持久回答可删除', latestNpcAnswer(persistedTurn.messages)?.taskId === 'new-task' &&
  latestNpcAnswer([...persistedTurn.messages, ...aborted.messages.slice(-2)]) === null)
const refreshing = startNpcChat(persistedTurn, '新问', 'new-task')
check('刷新进行中保留原问答', refreshing.busy && refreshing.messages === persistedTurn.messages)
const refreshedToken = reduceNpcChatEvent(refreshing, 'token', '{"delta":"新回答"}')
const refreshed = reduceNpcChatEvent(refreshedToken, 'done', '{"finishReason":"stop"}', 'retry-task')
check('刷新后原位替换回答并更新任务标识', refreshed.messages.length === 2 &&
  refreshed.messages[0].content === '新问' && refreshed.messages[1].content === '新回答' &&
  refreshed.messages.every((message) => message.taskId === 'retry-task'))
check('刷新目标保持为最新已完成回答', latestNpcAnswer([...refreshed.messages, ...aborted.messages.slice(-2)], true)?.taskId === 'retry-task')
check('刷新取消保留原问答', reduceNpcChatEvent(refreshedToken, 'done', '{"finishReason":"aborted"}').messages === persistedTurn.messages)
check('刷新失败保留原问答', reduceNpcChatEvent(refreshedToken, 'error', '{"message":"失败"}').messages === persistedTurn.messages)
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
check('已装配NPC按npcId唤起', library.includes("openNpcWindow(item.npcId, displayName, 'prepare')"))
check('Dialog宿主退役', !library.includes('NpcChatDialog') && !library.includes('chatOpen'))
check('所有roster行可唤起', !library.includes('开团后实装（D7）') && library.includes('}>对话测试</Button>'))
check('三段式窗口语义容器', dialog.includes('<main') && dialog.includes('aria-label="NPC 身份与立绘"') && dialog.includes('aria-label="向 NPC 提问"'))
check('气泡复用', dialog.includes('<MessageBubble') && dialog.includes('streamStateToMessage'))
check('只在最新已完成回答下绑定刷新动作', dialog.includes('onRegenerate={index === retry?.answerIndex'))
check('四事件', dialog.includes("events: ['thinking', 'token', 'done', 'error']"))
check('便捷门面', dialog.includes("'/api/npc/chat'"))
check('服务端注入请求无history', !dialog.includes('history:') && !dialog.includes('boundedHistory'))
check('模式局部态', dialog.includes('useState(() => initialNpcChatState(savedMessages))') && !dialog.includes('localStorage'))
check('窗口无主窗epoch/store依赖', !dialog.includes('useProfilesStore') && !dialog.includes('usePrepareStore') && !dialog.includes('openedEpoch'))
check('立绘blob与释放', dialog.includes("responseType: 'blob'") && dialog.includes('URL.revokeObjectURL'))
check('卸载关闭SSE取消任务', dialog.includes('alive.current = false') && dialog.includes("'/api/tasks/{task_id}/cancel'"))
check('创建竞态取消', dialog.includes('if (!alive.current)') && dialog.includes('task_id: created.taskId'))
check('立绘与对话消息语义入口', dialog.includes('aria-label="立绘占位"') && dialog.includes('role="log" aria-label="NPC 对话消息"'))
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
    npcId: 'n', mode: 'soup', scope: 'prepare', query: '是否属实？',
  } })
  check('类型化client创建', created.kind === 'npc_chat' && created.taskId === 'fake')
  check('client发送入口且不附带历史', request.mode === 'soup' && request.scope === 'prepare' && Object.keys(request).sort().join('/') === 'mode/npcId/query/scope')
  for (const [status, code] of [[409, 'PROFILE_REQUIRED'], [404, 'NPC_NOT_FOUND'], [422, 'TASK_INVALID'], [404, 'POINT_NOT_FOUND'], [409, 'NPC_POINTS_READ_ONLY']]) {
    globalThis.fetch = async () => new Response(JSON.stringify({ errorCode: code, message: 'fake' }), { status })
    let error
    try { await apiRequest('post', '/api/npc/chat', { body: { npcId: 'n', mode: 'normal', query: 'q' } }) }
    catch (caught) { error = caught }
    check('client错误矩阵 ' + code, error instanceof ApiError && error.code === code && error.httpStatus === status && !error.retryable)
  }
  globalThis.fetch = async () => new Response(JSON.stringify({exists: true, items: [
    {role: 'user', content: '问题', mode: 'normal', createdAt: '2026-10-16T00:00:00Z', taskId: 'fake'},
    {role: 'assistant', content: '回答', mode: 'normal', createdAt: '2026-10-16T00:00:01Z', taskId: 'fake'},
  ]}))
  const session = await apiRequest('get', '/api/npc/{npcId}/session', {pathParams: {npcId: 'n'}})
  check('session全量camelCase', session.exists && session.items.length === 2 && session.items[0].taskId === 'fake')
  const restored = initialNpcChatState(Array.from({ length: 31 }, () => session.items).flat())
  check('完整恢复历史，不裁到模型的轮数上限', restored.messages.length === 62 &&
    restored.messages.every((message, index) => {
      const saved = session.items[index % 2]
      return message.role === saved.role && message.content === saved.content && message.timestamp === saved.createdAt
    }))
  const continued = startNpcChat(restored, '接着问')
  check('发送新消息追加到完整历史末尾', continued.messages.length === 63 &&
    continued.messages.every((message, index) => message === restored.messages[index] || index === 62 && message.content === '接着问'))
  const windowPage = read('pages/npc-window.tsx')
  check('独立窗口读取并展示已保存会话', windowPage.includes("apiRequest('get', '/api/npc/{npcId}/session'") &&
    windowPage.includes('savedMessages: session.items') && windowPage.includes('savedMessages={result.savedMessages}'))
  check('仅备团测试的普通NPC显示记忆点', dialog.includes("scope === 'prepare' && item.characterId !== 'npc-zero'") && dialog.includes('{canEditPoints ?'))
  check('记忆点初值来自bootstrap', dialog.includes('useState(item.points)'))
  check('折叠无新依赖', dialog.includes('aria-expanded={pointsOpen}') && dialog.includes('setPointsOpen((open) => !open)'))
  check('全量替换points', dialog.includes('setPoints(result.points)'))
  check('Unicode400字与strip', dialog.includes('Array.from(pointText.trim()).length <= 400'))
  check('增删防重入', dialog.includes('pointsPending.current') && dialog.includes('disabled={pointsBusy}'))
  check('移除旧的历史说明', !dialog.includes('本窗口不显示历史消息'))
  check('增删错误态', dialog.includes('setPointsError(toApiError'))
  globalThis.fetch = async (_url, options) => {
    request = { method: options.method, body: options.body ? JSON.parse(options.body) : null }
    return new Response(JSON.stringify({points: [{id: 'p', text: '新点', sourceQuote: '（主持人现场添加）'}]}))
  }
  const added = await apiRequest('post', '/api/npc/{npcId}/points', {pathParams: {npcId: 'n'}, body: {text: '新点'}})
  check('points添加假fetch', added.points.length === 1 && request.method === 'POST' && request.body.text === '新点')
  const deleted = await apiRequest('delete', '/api/npc/{npcId}/points/{pointId}', {pathParams: {npcId: 'n', pointId: 'p'}})
  check('points删除假fetch', deleted.points.length === 1 && request.method === 'DELETE' && request.body === null)
  const schema = read('api/schema.d.ts')
  check('session生成契约', schema.includes('/api/npc/{npcId}/session') && schema.includes('NpcSessionResponse'))
} finally { globalThis.fetch = originalFetch }
check('语音共享 hook 与 NPC 目标', dialog.includes("from '@/hooks/use-voice-input'") && dialog.includes("target: { kind: 'npc', npcId: item.npcId, scope }"))
check('显式 sendText 参数', dialog.includes('async (input: string, retryOf?: string)') && dialog.includes('retryOf === undefined ? input.trim() : input'))
check('打字薄壳显式传 query', dialog.includes('const send = (): Promise<void> => sendText(query.trim())'))
check('语音直发显式文本', dialog.includes('await sendText(text)') && !dialog.includes('setQuery(text)'))
check('显式文本空白与长度守卫', dialog.includes('deletePending.current || !npcQueryValid(text)'))
check('NPC 麦克风 aria 锚点', dialog.includes('data-testid="npc-mic"') && dialog.includes("aria-pressed={voice.phase === 'recording'}"))
check('NPC 收音状态 aria 锚点', dialog.includes('data-testid="npc-voice-status"') && dialog.includes('aria-live="polite"'))
check('NPC 语音 busy 与取消锚点', dialog.includes('disabled={state.busy || deleting || voice.busy || !npcQueryValid(query)}') && dialog.includes('data-testid="npc-voice-cancel"'))
check('NPC 输入框稳定锚点', dialog.includes('data-testid="npc-query"') && dialog.includes('aria-label="向 NPC 提问"'))
const sendSource = dialog.slice(dialog.indexOf('  const sendText ='), dialog.indexOf('  const send ='))
check('sendText 零 query 闭包读值', !sendSource.includes('query.trim()') && !sendSource.includes('npcQueryValid(query)'))

// 执行面板真实 sendText 函数；未注入 query，任何闭包旧值读取会直接失败。
const explicitSendJs = ts.transpileModule(sendSource, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
const sent = [], drafts = [], directState = { current: initialNpcChatState() }
let hasApiKey = false
const env = { stateRef: directState, deletePending: {current: false}, checkingApi: {current: false}, npcQueryValid, item: {npcId: 'voice-npc'},
  useCallback: (callback) => callback, latestNpcAnswer,
  requireLlmApi: async (page) => { assert.equal(page, 'npc'); if (!hasApiKey) throw new Error('尚未配置') },
  followLatest: {current: false}, scope: 'prepare',
  update: (next) => { directState.current = next }, startNpcChat,
  setQuery: (text) => drafts.push(text), apiRequest: async (_m, _p, options) => { sent.push(options.body); return {taskId: 'voice-task'} },
  alive: {current: true}, taskId: {current: null}, setTaskReady() {}, connection: {current: null},
  connectSse: () => ({close() {}}), apiUrl: (url) => url, reduceNpcChatEvent, failNpcChat, toApiError: (e) => e }
const directSend = new Function('env', 'const {' + Object.keys(env).join(',') + '} = env;\n' + explicitSendJs + '\nreturn sendText')(env)
await directSend('保留草稿')
check('缺少 NPC API Key 时保留草稿、不创建对话任务', sent.length === 0 && drafts.length === 0 && directState.current.messages.length === 0)
hasApiKey = true
await directSend('  语音新文本  ')
check('真实 sendText 用显式转写文本创建请求', sent.length === 1 && sent[0].query === '语音新文本' && sent[0].npcId === 'voice-npc' && sent[0].scope === 'prepare')
check('真实 sendText 追加用户消息', directState.current.messages[0].content === '语音新文本' && drafts[0] === '')
directState.current = initialNpcChatState(); await directSend('  ')
check('真实 sendText 空白不创建请求', sent.length === 1)
directState.current = persistedTurn
await directSend('新问', 'new-task')
check('真实 sendText 刷新使用原问题和同一会话范围，保留草稿', sent.length === 2 &&
  sent[1].query === '新问' && sent[1].scope === 'prepare' && sent[1].retryOf === 'new-task' && drafts.length === 1)
directState.current = refreshed
await directSend('新问', 'new-task')
check('真实 sendText 拒绝过期刷新目标', sent.length === 2)

console.log('[smoke-npc-chat] ' + count + '/' + count + ' 断言通过')
process.exitCode = 0
setTimeout(() => process.exit(process.exitCode ?? 0), 500).unref()
