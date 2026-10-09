#!/usr/bin/env node
/** D6R2 装配纯逻辑和接线冒烟，无网络无服务。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { API_ERROR_CODES, ApiError, mapBackendErrorCode } from '../src/api/client/errors.ts'
import { NPC_ZERO_ID, initialAssemblyTaskState, reduceAssemblyTaskEvent, assembledCharacterIds, assemblyDisabled } from '../src/stores/prepare-core.ts'

let count = 0
function check(name, condition) { assert.ok(condition, name); count += 1 }
for (const code of ['CHARACTER_NOT_FOUND', 'NPC_ZERO_RESERVED', 'NPC_ALREADY_ASSEMBLED']) {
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
check('0 号禁用', assemblyDisabled(NPC_ZERO_ID, assembled, false))
check('已装配禁用', assemblyDisabled('c', assembled, false))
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
check('0 号禁用接线', section.includes('assemblyDisabled(item.id') && section.includes('disabled={locked}') && section.includes('D6R4'))
check('0 号不重生', section.includes('!pinned ? <Button') && section.includes('generateMemoryPoints(memoryState.moduleName, item.id)'))
check('已装配徽标', section.includes('assembled.has(item.id)') && section.includes('已装配'))
check('复用预设 store', section.includes('usePresetStore') && !section.includes('/api/presets/'))
check('定稿只读', section.includes('定稿记忆点') && section.includes('point.sourceQuote'))
check('NPC 列表字段', library.includes('item.assembledAt') && library.includes('item.points.length') && library.includes('模组生成') && library.includes('预设代入'))
check('四动作仅说明', !library.includes('<Button') && library.includes('D6R3'))
console.log('[smoke-npc] ' + count + '/' + count + ' 断言通过')
