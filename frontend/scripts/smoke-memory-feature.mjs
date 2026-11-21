/** 真实设置/备团 store 回归，HTTP/SSE 替身避免修改用户档案或调用真实模型。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import ts from 'typescript'
import { create } from 'zustand'
import * as core from '../src/stores/prepare-core.ts'
import * as profileCore from '../src/stores/profiles-core.ts'
import { ApiError, toApiError } from '../src/api/client/errors.ts'

let checks = 0
const check = (name, condition) => { assert.ok(condition, name); checks++; console.log('[PASS]', name) }
const load = (name, apiRequest) => {
  const source = fs.readFileSync(new URL(`../src/stores/${name}.ts`, import.meta.url), 'utf8')
  const code = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
  } }).outputText
  const modules = {
    zustand: { create }, '@/api/client': { apiRequest, toApiError,
      connectSse: () => ({ close() {} }) }, '@/api/base': { apiUrl: x => x },
    './prepare-core.ts': core, './profiles-core.ts': profileCore,
    '@/lib/require-llm-api': { requireLlmApi: async () => undefined },
  }
  const module = { exports: {} }
  new Function('require', 'module', 'exports', code)(name => {
    if (!(name in modules)) throw new Error('Unexpected import: ' + name)
    return modules[name]
  }, module, module.exports)
  return module.exports
}

let backendConfig = { archivePolicy: 'never', showOriginalModuleName: true, npcPortraitStyle: 'official',
  memoryPointsEnabled: false, generation: { consoleMaxTokens: 12288, npcMaxTokens: 8192 } }
let settingCalls = []
let rejectSetting = false
const settings = load('settings', async (method, url, options) => {
  settingCalls.push({ method, url, body: options?.body })
  if (method === 'put') {
    if (rejectSetting) throw new ApiError({ code: 'HTTP_ERROR', message: '保存失败' })
    backendConfig = { ...backendConfig, ...options.body }
  }
  return backendConfig
}).useSettingsStore
check('新用户默认关闭记忆点手动处理、使用官方肖像且不归档',
  settings.getState().memoryPointsEnabled === false && settings.getState().npcPortraitStyle === 'official' &&
  settings.getState().archivePolicy === 'never')
check('总控台默认 12288，NPC 默认 8192',
  settings.getState().generation.consoleMaxTokens === 12288 && settings.getState().generation.npcMaxTokens === 8192)
await settings.getState().hydrateFromBackend()
await settings.getState().setMemoryPointsEnabled(true)
check('全局开关保存后回读', settings.getState().memoryPointsEnabled && settingCalls.at(-2).body.memoryPointsEnabled === true && settingCalls.at(-1).method === 'get')
rejectSetting = true
await settings.getState().setMemoryPointsEnabled(false)
check('保存失败保留旧设置并提示错误', settings.getState().memoryPointsEnabled && settings.getState().hydration === 'error' && settings.getState().errorMessage === '保存失败')
rejectSetting = false

let calls = []
let reply
let failGenerate = false
const prepare = load('prepare', async (method, url, options) => {
  calls.push({ method, url, body: options?.body })
  if (method === 'put') return reply
  if (url.endsWith('/generate')) {
    if (failGenerate) throw new ApiError({ code: 'HTTP_ERROR', message: '生成失败' })
    return { taskId: 'fake-task' }
  }
  throw new Error('Unexpected API ' + url)
}).usePrepareStore
const reset = (mode) => {
  prepare.getState().reset()
  calls = []
  reply = { moduleName: '模组', moduleId: 'module-id', generatedAt: '2026-01-01',
    memoryPointsEnabled: mode, items: [{ id: 'person', name: '村长' }],
    selectedIds: ['person'], confirmed: true, confirmedAt: '2026-01-02' }
  prepare.setState({ profile: '甲', candidates: reply, candidateSelectedIds: ['person'] })
}
reset(false)
await prepare.getState().confirmCandidates()
check('关闭模式确认人格后自动启动记忆点解析', calls.map(x => x.url).join(',') === '/api/modules/candidates,/api/modules/memory-points/generate' && prepare.getState().memoryPointTask.phase === 'running')
await prepare.getState().confirmCandidates()
check('自动解析期间不重复创建任务', calls.filter(x => x.url.endsWith('/generate')).length === 1)
reset(true)
await prepare.getState().confirmCandidates()
check('开启模式保留手动生成', calls.length === 1 && prepare.getState().memoryPointTask.phase === 'idle')
reset(undefined)
await prepare.getState().confirmCandidates()
check('旧候选批次保留原手动确认流程', calls.length === 1)
reset(false)
const memory = { moduleName: '模组', moduleId: 'module-id', generatedAt: '2026-01-03', confirmed: true,
  items: [{ characterId: 'person', points: [{ id: 'point', text: '地图' }] }] }
prepare.setState({ memoryPoints: memory })
await prepare.getState().confirmCandidates()
check('重复确认不重新生成当前有效记忆点', calls.length === 1 && prepare.getState().memoryPoints === memory)
await settings.getState().setMemoryPointsEnabled(false)
await settings.getState().setMemoryPointsEnabled(true)
check('修改全局设置不改当前候选和记忆点', prepare.getState().candidates.memoryPointsEnabled === false && prepare.getState().memoryPoints === memory && settingCalls.every(x => x.url === '/api/system/config'))
reset(false)
prepare.setState({ memoryPoints: { ...memory, generatedAt: '2025-01-01' } })
failGenerate = true
await prepare.getState().confirmCandidates()
check('自动任务创建失败有可重试错误，已有记忆点仍保留', prepare.getState().memoryPointTask.phase === 'error' && prepare.getState().memoryPoints.items[0].points[0].id === 'point')
failGenerate = false
prepare.getState().reset()
console.log(`[smoke-memory-feature] ${checks}/${checks} passed`)
