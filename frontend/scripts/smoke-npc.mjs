#!/usr/bin/env node
/** D6R2 装配纯逻辑和接线冒烟，无网络无服务。 */
import assert from 'node:assert/strict'
import { apiRequest } from '../src/api/client/http.ts'
import fs from 'node:fs'
import { API_ERROR_CODES, ApiError, mapBackendErrorCode, toApiError } from '../src/api/client/errors.ts'
import { NPC_ZERO_ID, NPC_ZERO_DISPLAY_NAME, initialAssemblyTaskState, reduceAssemblyTaskEvent, assembledCharacterIds, assemblyDisabled, npcDisplayName, npcDeleteDescription } from '../src/stores/prepare-core.ts'

let count = 0
function check(name, condition) { assert.ok(condition, name); count += 1 }
for (const code of ['CHARACTER_NOT_FOUND', 'NPC_ALREADY_ASSEMBLED', 'NPC_NOT_FOUND', 'PORTRAIT_INVALID_FORMAT']) {
  check(code + ' 码表', typeof API_ERROR_CODES[code] === 'string')
  check(code + ' 映射', mapBackendErrorCode(code) === code)
  check(code + ' 不可重试', !new ApiError({ code }).retryable)
}
const initial = initialAssemblyTaskState()
check('第四槽初始', initial.phase === 'idle' && initial.npcId === null && initial.pointCount === 0)
const progress = reduceAssemblyTaskEvent(initial, 'progress', '{"percent":60,"stage":"救济"}')
check('进度', progress.percent === 60 && progress.phase === 'running')
check('单调', reduceAssemblyTaskEvent(progress, 'progress', '{"percent":5}').percent === 60)
const done = reduceAssemblyTaskEvent(progress, 'done', '{"finishReason":"stop","result":{"npcId":"n","characterId":"c","name":"村长","origin":"generated","pointCount":2}}')
check('终局五字段', done.phase === 'done' && done.npcId === 'n' && done.characterId === 'c' && done.name === '村长' && done.origin === 'generated' && done.pointCount === 2)
check('完成进度', done.percent === 100)
check('取消', reduceAssemblyTaskEvent(progress, 'done', '{"finishReason":"aborted"}').phase === 'idle')
check('错误终局', reduceAssemblyTaskEvent(progress, 'error', '{"errorCode":"LLM_NETWORK_ERROR","message":"双阶段"}').errorMessage === '双阶段')
check('坏 JSON', reduceAssemblyTaskEvent(progress, 'done', 'bad') === progress)
check('未知事件', reduceAssemblyTaskEvent(progress, 'unknown', '{}') === progress)
const module = { moduleName: 'mod', moduleId: 'm' }
const roster = { ...module, items: [{ characterId: 'c' }] }
const assembled = assembledCharacterIds(roster, module)
check('徽标派生', assembled.has('c') && assembled.size === 1)
check('空库', assembledCharacterIds(null, module).size === 0)
check('跨模组名隔离', assembledCharacterIds(roster, { ...module, moduleName: 'other' }).size === 0)
check('跨模组 id 隔离', assembledCharacterIds(roster, { ...module, moduleId: 'other' }).size === 0)
check('0 号解禁', !assemblyDisabled(NPC_ZERO_ID, assembled, false))
check('保留码退役', !Object.hasOwn(API_ERROR_CODES, 'NPC_ZERO_RESERVED'))
check('保留映射退役', mapBackendErrorCode('NPC_ZERO_RESERVED') !== 'NPC_ZERO_RESERVED')
check('已装配可点', !assemblyDisabled('c', assembled, false))
check('进行中禁用', assemblyDisabled('other', assembled, true))
check('待装配可用', !assemblyDisabled('other', assembled, false))
const read = (path) => fs.readFileSync(new URL('../src/' + path, import.meta.url), 'utf8')
const store = read('stores/prepare.ts')
const section = read('pages/prepare/candidate-parse-section.tsx')
const library = read('pages/prepare/module-npc-section.tsx')
check('第四槽及连接', store.includes('assemblyTask: AssemblyTaskState') && store.includes('assemblyConnection'))
check('第四槽 scope 失效', store.includes('closeAssemblyConnection()') && store.includes('activeScope !== scope || get().profile !== profile'))
check('roster 读法', store.includes("'/api/npc/roster'") && store.includes('refreshNpcRoster()'))
check('两装配入口', store.includes("'/api/npc/assemble-preset'") && store.includes("'/api/npc/assemble-generate'"))
check('单角色请求', store.includes('...(characterId === undefined ? {} : { characterId })'))
check('解析完成态列表', section.includes('memoryState?.confirmed') && section.includes('已解析完毕的候选人格'))
check('0 号装配接线', section.includes('assemblyDisabled(item.id') && section.includes('disabled={locked}') && !section.includes('0 号装配将在'))
check('0 号不重生', section.includes('!pinned ? <Button') && section.includes('generateMemoryPoints(candidates.moduleName, item.id)'))
check('已装配徽标', section.includes('assembled.has(item.id)') && section.includes('已装配'))
check('复用预设 store', section.includes('usePresetStore') && !section.includes('/api/presets/'))
check('定稿只读', section.includes('定稿记忆点') && section.includes('point.sourceQuote'))
check('NPC 列表字段', library.includes('item.assembledAt') && library.includes('item.points.length') && library.includes('模组生成') && library.includes('预设代入'))
check('四动作接线', ['对话测试', '查看归档会话', '上传立绘', '删除人物'].every((text) => library.includes(text)) && !library.includes('编辑人物'))
check('独立窗口与归档入口', library.includes("openNpcWindow(item.npcId, displayName, 'prepare')") && library.includes('setArchiveOpen(true)') && !library.includes('归档功能实装后开放'))
check('显示名接线', library.includes('npcDisplayName(item, showOriginalModuleName)'))
check('删除轻量确认', library.includes('<ModalShell') && library.includes('npcDeleteDescription(displayName)') && !library.includes('请输入'))
check('立绘内容式复用', library.includes('splitDataUrl') && library.includes('buildPortraitRequest') && library.includes('readAsDataURL'))
check('立绘 blob + bust', library.includes("responseType: 'blob'") && library.includes('bust:'))
check('立绘 URL 释放', library.includes('URL.createObjectURL') && library.includes('URL.revokeObjectURL') && library.includes('controller.abort()'))
check('删除刷新派生', store.includes("apiRequest('delete', '/api/npc/{npcId}'") && store.includes('await get().refreshNpcRoster()'))
check('清空沿既有 PUT', store.includes('clearUnassembled: true') && section.includes('清空候选人格'))
check('开关可访问性', library.includes('aria-pressed={showOriginalModuleName}'))
const settings = read('stores/settings.ts')
check('开关默认 true', settings.includes('export const DEFAULT_SHOW_ORIGINAL_MODULE_NAME = true') && settings.includes('showOriginalModuleName: DEFAULT_SHOW_ORIGINAL_MODULE_NAME'))
check('开关回读与回滚', settings.includes('await readBackend()') && settings.includes('showOriginalModuleName: previous'))
check('开关乐观更新', settings.includes('showOriginalModuleName: value, moduleNameSettingSaving: true'))
const presetItem = { origin: 'preset', name: '村长', card: { name: '预设人物' } }
const generatedItem = { ...presetItem, origin: 'generated' }
check('预设开显示组合', npcDisplayName(presetItem, true) === '预设人物（村长）')
check('预设关仅预设名', npcDisplayName(presetItem, false) === '预设人物')
check('生成开恒模组名', npcDisplayName(generatedItem, true) === '村长')
check('生成关恒模组名', npcDisplayName(generatedItem, false) === '村长')
check('显示名不污染', presetItem.card.name === '预设人物' && presetItem.name === '村长')
const zeroPreset = { characterId: NPC_ZERO_ID, origin: 'preset', name: '0 号 · 全知人格', card: { name: '预设人物' } }
const zeroGenerated = { characterId: NPC_ZERO_ID, origin: 'generated', name: '0 号 · 全知人格', card: { name: '深层神明' } }
check('世界意志常量', NPC_ZERO_DISPLAY_NAME === '世界意志')
check('0号预设恒显预设名', npcDisplayName(zeroPreset, true) === '预设人物' && npcDisplayName(zeroPreset, false) === '预设人物')
check('0号生成恒显世界意志', npcDisplayName(zeroGenerated, true) === '世界意志' && npcDisplayName(zeroGenerated, false) === '世界意志')
check('0号缺卡名回退世界意志', npcDisplayName({ characterId: NPC_ZERO_ID, origin: 'preset', name: '0 号 · 全知人格', card: {} }, false) === '世界意志')
check('0号显示名不污染', zeroPreset.card.name === '预设人物' && zeroPreset.name === '0 号 · 全知人格')
check('删除确认文案含显示名与连带', npcDeleteDescription('预设人物（村长）').includes('预设人物（村长）') && npcDeleteDescription('预设人物（村长）').includes('立绘将一并删除'))
check('409 最终文案', API_ERROR_CODES.NPC_ALREADY_ASSEMBLED === '已存在同名 NPC')
check('409 覆盖旧后端说明', toApiError({ errorCode: 'NPC_ALREADY_ASSEMBLED', message: '旧说明' }, 'HTTP_ERROR').message === '已存在同名 NPC')

// 假 fetch 验证 blob 与 JSON 错误同走类型化 client；无真实网络。
const originalFetch = globalThis.fetch
try {
  let requestedUrl = ''
  globalThis.fetch = async (url) => {
    requestedUrl = String(url)
    return new Response(new Uint8Array([137, 80, 78, 71]), { headers: { 'Content-Type': 'image/png' } })
  }
  const blob = await apiRequest('get', '/api/npc/{npcId}/portrait', {
    pathParams: { npcId: 'npc test' }, query: { bust: '2' }, responseType: 'blob',
  })
  check('blob 字节未 JSON 解析', blob instanceof Blob && blob.size === 4)
  check('blob 路径编码与 bust', requestedUrl.includes('npc%20test/portrait?bust=2'))
  globalThis.fetch = async () => new Response(JSON.stringify({
    errorCode: 'NPC_NOT_FOUND', message: 'missing portrait',
  }), { status: 404 })
  let failure
  try {
    await apiRequest('get', '/api/npc/{npcId}/portrait', { pathParams: { npcId: 'n' }, responseType: 'blob' })
  } catch (error) { failure = error }
  check('blob 错误统一映射', failure instanceof ApiError && failure.code === 'NPC_NOT_FOUND' && failure.httpStatus === 404)
  globalThis.fetch = async () => new Response(JSON.stringify({
    errorCode: 'NPC_ALREADY_ASSEMBLED', message: '旧说明',
  }), { status: 409 })
  try {
    await apiRequest('post', '/api/npc/assemble-generate', { body: { characterId: 'c' } })
  } catch (error) { failure = error }
  check('真实 client 409 固定文案', failure instanceof ApiError && failure.message === '已存在同名 NPC')
  check('真实 client 409 不重试', !failure.retryable)
} finally {
  globalThis.fetch = originalFetch
}
console.log('[smoke-npc] ' + count + '/' + count + ' 断言通过')
