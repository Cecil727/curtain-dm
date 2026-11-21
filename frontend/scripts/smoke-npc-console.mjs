#!/usr/bin/env node
/** 真实 TSX + 真实 prepare store 的离线交互 smoke；轻量 hook 宿主，零 DOM/服务/网络。 */
import fs from 'node:fs'
import ts from 'typescript'
import { create } from 'zustand'
import * as prepareCore from '../src/stores/prepare-core.ts'
import * as profileCore from '../src/stores/profiles-core.ts'
import { toApiError } from '../src/api/client/errors.ts'

const checks = []
function check(name, ok) {
  checks.push(Boolean(ok))
  console.log(`[${ok ? 'PASS' : 'FAIL'}] ${name}`)
}
const read = (name) => fs.readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const panelSource = read('components/npc/npc-console-panel.tsx')
const playSource = read('pages/play/index.tsx')
function load(source, modules) {
  const code = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText
  const module = { exports: {} }
  new Function('require', 'module', 'exports', code)((name) => {
    if (!(name in modules)) throw new Error('Unexpected runtime import: ' + name)
    return modules[name]
  }, module, module.exports)
  return module.exports
}
let host
const hooks = {
  useState(initial) {
    const owner = host
    const index = owner.cursor++
    if (!(index in owner.slots)) owner.slots[index] = typeof initial === 'function' ? initial() : initial
    return [owner.slots[index], (value) => {
      if (owner.closed) { owner.lateUpdates += 1; return }
      owner.slots[index] = typeof value === 'function' ? value(owner.slots[index]) : value
      owner.dirty = true
    }]
  },
  useRef(initial) {
    const index = host.cursor++
    return host.slots[index] ??= { current: initial }
  },
  useEffect(effect, deps) {
    const index = host.cursor++
    const previous = host.effects[index]
    if (!previous || !deps || deps.some((value, i) => !Object.is(value, previous.deps[i]))) {
      host.queue.push(() => {
        previous?.cleanup?.()
        host.effects[index] = { deps, cleanup: effect() }
      })
    }
  },
}
function mount(Component, props = {}) {
  const owner = { slots: [], effects: [], queue: [], props, cursor: 0, closed: false, lateUpdates: 0 }
  owner.render = (next = owner.props) => {
    owner.props = next
    let rounds = 0
    do {
      if (++rounds > 20) throw new Error('Render loop')
      host = owner
      owner.cursor = 0
      owner.dirty = false
      owner.tree = Component(owner.props)
      for (const effect of owner.queue.splice(0)) effect()
    } while (owner.dirty)
    return owner.tree
  }
  owner.unmount = () => {
    for (const effect of owner.effects) effect?.cleanup?.()
    owner.closed = true
  }
  owner.replayEffects = () => { // StrictMode cleanup / setup：保留 ref 与 state。
    for (const effect of owner.effects) effect?.cleanup?.()
    owner.effects = []
    owner.render()
  }
  owner.render()
  return owner
}
const jsx = (type, props, key) => ({ type, props: props ?? {}, key })
const ui = Object.fromEntries(['Card', 'CardContent', 'CardDescription', 'CardHeader', 'CardTitle'].map((key) => [key, key]))
const base = { react: hooks, 'react/jsx-runtime': { jsx, jsxs: jsx }, '@/components/ui/card': ui }
function nodes(node) {
  if (Array.isArray(node)) return node.flatMap(nodes)
  if (!node || typeof node !== 'object') return []
  return [node, ...nodes(node.props?.children)]
}
const byId = (view, id) => nodes(view.tree).find((node) => node.props['data-testid'] === id)
function textOf(node) {
  if (Array.isArray(node)) return node.map(textOf).join('')
  if (node && typeof node === 'object') return textOf(node.props?.children)
  return node == null || typeof node === 'boolean' ? '' : String(node)
}
const select = (view, group) => byId(view, 'npc-console-' + group + '-select')
const button = (view, group) => byId(view, 'npc-console-' + group + '-open')
const options = (view, group) => nodes(select(view, group)).filter((node) => node.type === 'option' && node.props.value !== '')
const change = (view, group, value) => { select(view, group).props.onChange({ target: { value } }); view.render() }
const settle = async () => { for (let i = 0; i < 8; i += 1) await Promise.resolve() }
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b }); return { promise, resolve, reject } }
const generated = { npcId: 'roster-g', characterId: 'char-g', origin: 'generated', name: '酒馆老板', card: {}, points: [] }
const preset = { npcId: 'roster-p', characterId: 'char-p', presetCharacterId: 'global-preset-id', origin: 'preset', name: '守卫', card: { name: '爱丽丝' }, points: [] }
const zero = { ...generated, npcId: 'roster-zero', characterId: 'npc-zero', name: '0 号' }
const roster = { items: [generated, preset, zero] }
const state = { npcRoster: roster, npcRosterPhase: 'ready', npcRosterError: null }
let settingsReads = 0
const settings = { showOriginalModuleName: true, hydration: 'idle', hydrateFromBackend: async () => {
  settingsReads += 1
  settings.hydration = 'ready'
} }
const opened = []
let openImpl = async () => {}
const { NpcConsolePanel } = load(panelSource, {
  ...base, '@/api/client': { toApiError }, '@/components/ui/button': { Button: 'button' },
  '@/components/ui/empty-state': { EmptyState: 'EmptyState' },
  '@/lib/npc-window': { openNpcWindow: (...args) => { opened.push(args); return openImpl(...args) } },
  '@/stores/prepare': { usePrepareStore: (selector) => selector(state) },
  '@/stores/prepare-core': prepareCore, '@/stores/settings': { useSettingsStore: (selector) => selector(settings) },
})
let view
try {
  view = mount(NpcConsolePanel, { disabled: true, profileMissing: false })
  check('后端未就绪不读取显示名设置', settingsReads === 0)
  view.render({ disabled: false, profileMissing: true })
  check('无档案不读取显示名设置', settingsReads === 0)
  view.render({ disabled: false, profileMissing: false })
  check('冷进开团回读既有显示名设置一次', settingsReads === 1)
  view.render()
  check('设置就绪后重渲染不重复回读', settingsReads === 1)
  check('NPC 控制台语义入口', byId(view, 'npc-console-panel')?.props['aria-label'] === 'NPC 控制台')
  check('恰两个下拉', nodes(view.tree).filter((node) => node.type === 'select').length === 2)
  check('模组侧 aria 标签', select(view, 'module').props['aria-label'] === '模组 NPC')
  check('预设侧 aria 标签', select(view, 'preset').props['aria-label'] === '预设 NPC')
  check('generated 仅进入模组侧', options(view, 'module').map((node) => node.props.value).join('|') === 'roster-g|roster-zero')
  check('preset 仅进入预设侧', options(view, 'preset').map((node) => node.props.value).join('|') === 'roster-p')
  check('预设选项值为 roster npcId', !options(view, 'preset').some((node) => node.props.value === preset.presetCharacterId))
  check('生成 NPC 原名', textOf(options(view, 'module')[0]) === '酒馆老板')
  check('0 号显示世界意志', textOf(options(view, 'module')[1]) === '世界意志')
  check('预设默认组合显示名', textOf(options(view, 'preset')[0]) === '爱丽丝（守卫）')
  check('两侧初始受控空值', select(view, 'module').props.value === '' && select(view, 'preset').props.value === '')
  check('未选中时两个按钮 disabled', button(view, 'module').props.disabled && button(view, 'preset').props.disabled)
  change(view, 'module', generated.npcId)
  check('选择模组不改变预设选择', select(view, 'module').props.value === generated.npcId && select(view, 'preset').props.value === '')
  check('仅选中侧可唤起', !button(view, 'module').props.disabled && button(view, 'preset').props.disabled)
  const pending = deferred()
  openImpl = () => pending.promise
  button(view, 'module').props.onClick()
  button(view, 'module').props.onClick()
  view.render()
  check('真实按钮回调传 roster npcId 和显示名', JSON.stringify(opened) === JSON.stringify([[generated.npcId, generated.name, 'play']]))
  check('在飞双击仅开一次', opened.length === 1)
  check('开窗在飞禁用双侧', button(view, 'module').props.disabled && button(view, 'preset').props.disabled && select(view, 'module').props.disabled && select(view, 'preset').props.disabled)
  pending.resolve()
  await settle()
  view.render()
  check('完成后恢复按钮', !button(view, 'module').props.disabled)
  openImpl = async () => {}
  change(view, 'preset', preset.npcId)
  button(view, 'preset').props.onClick()
  await settle()
  view.render()
  check('预设唤起也传 roster npcId', opened.at(-1)[0] === preset.npcId && opened.at(-1)[0] !== preset.presetCharacterId)
  check('预设窗口标题使用组合名', opened.at(-1)[1] === '爱丽丝（守卫）')
  settings.showOriginalModuleName = false
  view.render()
  check('关闭原模组名即时更新选项', textOf(options(view, 'preset')[0]) === '爱丽丝')
  button(view, 'preset').props.onClick()
  await settle()
  view.render()
  check('关闭原模组名同步窗口名', opened.at(-1)[1] === '爱丽丝')
  openImpl = async () => { throw new Error('窗口被浏览器拦截') }
  button(view, 'preset').props.onClick()
  await settle()
  view.render()
  check('开窗失败 role alert', byId(view, 'npc-console-window-error')?.props.role === 'alert')
  check('开窗失败使用 toApiError 文案', textOf(byId(view, 'npc-console-window-error')) === toApiError(new Error('窗口被浏览器拦截'), 'HTTP_ERROR').message)
  check('开窗失败后可重试', !button(view, 'preset').props.disabled)
  change(view, 'preset', '')
  check('重新选择清除开窗错误', !byId(view, 'npc-console-window-error'))
  state.npcRoster = { items: [generated, preset, { ...generated, npcId: preset.npcId }] }
  view.render()
  const ids = [...options(view, 'module'), ...options(view, 'preset')].map((node) => node.props.value)
  check('异常重复 npcId 跨两侧仍唯一', ids.length === new Set(ids).size)
  state.npcRoster = { items: [generated] }
  view.render()
  check('预设侧空提示明确装配路径', textOf(view.tree).includes('备团页 → 模组 NPC 库 → 代入预设装配'))
  check('预设侧空不禁用已有模组侧', !select(view, 'module').props.disabled && select(view, 'preset').props.disabled)
  state.npcRoster = { items: [preset] }
  view.render()
  check('模组侧空不禁用已有预设侧', select(view, 'module').props.disabled && !select(view, 'preset').props.disabled)
  check('移除已选项回落受控空值且禁用唤起', select(view, 'module').props.value === '' && button(view, 'module').props.disabled)
  for (const emptyRoster of [null, { items: [] }]) {
    state.npcRoster = emptyRoster
    view.render()
    check('roster 空态共用 EmptyState ' + String(emptyRoster === null), nodes(view.tree).some((node) => node.type === 'EmptyState') && textOf(view.tree).includes('备团页 → 模组 NPC 库'))
  }
  state.npcRoster = roster
  for (const phase of ['idle', 'loading']) {
    state.npcRosterPhase = phase
    view.render()
    check(phase + ' 显示加载状态', byId(view, 'npc-console-loading')?.props.role === 'status' && byId(view, 'npc-console-panel').props['aria-busy'])
    check(phase + ' 不暴露旧选项', options(view, 'module').length === 0 && options(view, 'preset').length === 0)
    check(phase + ' 双侧禁用', select(view, 'module').props.disabled && button(view, 'preset').props.disabled)
  }
  state.npcRosterPhase = 'error'
  state.npcRosterError = '名册读取失败'
  view.render()
  check('名册错误 role alert 与文案', byId(view, 'npc-console-roster-error')?.props.role === 'alert' && textOf(byId(view, 'npc-console-roster-error')) === '名册读取失败')
  check('名册错误不显示旧名单', options(view, 'module').length === 0 && button(view, 'module').props.disabled)
  state.npcRosterError = null
  view.render()
  check('名册错误兜底消息', textOf(byId(view, 'npc-console-roster-error')).includes('NPC 名册读取失败'))
  state.npcRosterPhase = 'ready'
  view.render({ disabled: true, profileMissing: false })
  check('后端未就绪双下拉禁用', select(view, 'module').props.disabled && select(view, 'preset').props.disabled)
  check('后端未就绪双按钮禁用', button(view, 'module').props.disabled && button(view, 'preset').props.disabled)
  check('后端未就绪提示与无旧名单', textOf(view.tree).includes('后端未就绪') && options(view, 'module').length === 0)
  view.render({ disabled: false, profileMissing: true })
  check('无档案引导', textOf(view.tree).includes('选择或创建模组档案'))
  check('无档案双侧禁用且无旧名单', select(view, 'module').props.disabled && select(view, 'preset').props.disabled && options(view, 'preset').length === 0)
  view.unmount()
  view = mount(NpcConsolePanel, { disabled: false, profileMissing: false })
  check('作用域重挂载不保留旧选择', select(view, 'module').props.value === '' && select(view, 'preset').props.value === '')
  change(view, 'module', generated.npcId)
  const late = deferred()
  openImpl = () => late.promise
  button(view, 'module').props.onClick()
  view.unmount()
  late.reject(new Error('迟到开窗失败'))
  await settle()
  check('卸载后迟到失败不写 state', view.lateUpdates === 0)

  // 真实 store：ensureProfile 的作用域与异步失效守卫也在本 smoke 中执行。
  const requests = []
  const rosterReplies = []
  const apiRequest = async (method, url) => {
    requests.push({ method, url })
    if (url === '/api/npc/roster') {
      const reply = deferred()
      rosterReplies.push(reply)
      return reply.promise
    }
    if (url === '/api/modules/files') return { files: [] }
    if (url === '/api/modules/candidates' || url === '/api/modules/memory-points') return { state: null }
    throw new Error('Unexpected API: ' + url)
  }
  const { usePrepareStore: actualStore } = load(read('stores/prepare.ts'), {
    zustand: { create }, '@/api/base': { apiUrl: (url) => url },
    '@/api/client': { apiRequest, toApiError, connectSse: () => { throw new Error('Unexpected SSE') } },
    './profiles-core.ts': profileCore, './prepare-core.ts': prepareCore, '@/lib/require-llm-api': { requireLlmApi: async () => undefined },
  })
  const usePrepareStore = Object.assign((selector) => selector(actualStore.getState()), { getState: actualStore.getState })
  const profiles = { activeProfile: '档案 A', epoch: 1 }
  const backend = { snapshot: { phase: 'starting' } }
  const { default: PlayPage } = load(playSource, {
    ...base, 'lucide-react': { Monitor: 'Monitor' },
    '@/components/ui/curtain-icon': { CurtainIcon: 'CurtainIcon' },
    '@/components/audio/audio-panel': { AudioPanel: 'AudioPanel' },
    '@/components/console/console-panel': { ConsolePanel: 'ConsolePanel' },
    '@/components/npc/npc-console-panel': { NpcConsolePanel: 'NpcConsolePanel' },
    '@/stores/backend': { useBackendStore: (selector) => selector(backend) },
    '@/stores/backend-core': { selectBackendPhase: (snapshot) => snapshot.phase, BACKEND_PHASE_LABEL: { starting: '启动中' } },
    '@/stores/console': { useConsoleStore: (selector) => selector({ ensureProfile: stableEnsureConsole }) },
    '@/stores/profiles': { useProfilesStore: (selector) => selector(profiles) },
    '@/stores/prepare': { usePrepareStore },
  })
  function stableEnsureConsole() {}
  const page = mount(PlayPage)
  const rosterRequests = () => requests.filter((row) => row.url === '/api/npc/roster').length
  check('后端未 ready 页面零请求', requests.length === 0)
  check('页面传递后端 disabled', nodes(page.tree).find((node) => node.type === 'NpcConsolePanel').props.disabled)
  backend.snapshot.phase = 'ready'
  page.render()
  check('首次开团直接进入也建立 prepare 作用域', actualStore.getState().profile === '档案 A')
  check('首次 ready 恰一次 roster GET', rosterRequests() === 1 && requests.filter((row) => row.url === '/api/npc/roster').every((row) => row.method === 'get'))
  page.replayEffects()
  check('StrictMode 重放不重复在飞请求', rosterRequests() === 1)
  rosterReplies[0].resolve({ state: roster })
  await settle()
  page.render()
  check('名册就绪的普通重渲染不重取', rosterRequests() === 1)
  const oldKey = nodes(page.tree).find((node) => node.type === 'NpcConsolePanel').key
  profiles.epoch += 1
  page.render()
  check('同档案 epoch 变化恰重取一次', rosterRequests() === 2 && actualStore.getState().npcRoster === null)
  check('epoch 变化重挂载面板清选择', nodes(page.tree).find((node) => node.type === 'NpcConsolePanel').key !== oldKey)
  profiles.activeProfile = '档案 B'
  profiles.epoch += 1
  page.render()
  check('跨档案重取并立即清旧 roster', rosterRequests() === 3 && actualStore.getState().profile === '档案 B' && actualStore.getState().npcRoster === null)
  rosterReplies[1].resolve({ state: roster })
  await settle()
  check('旧 scope 的迟到响应被真实 store 丢弃', actualStore.getState().npcRoster === null && actualStore.getState().npcRosterPhase === 'loading')
  rosterReplies[2].resolve({ state: { items: [preset] } })
  await settle()
  check('新 scope 的响应正确落库', actualStore.getState().npcRoster?.items[0].npcId === preset.npcId)
  page.unmount()
  const revisited = mount(PlayPage)
  check('同 scope 重进开团页刷新一次', rosterRequests() === 4)
  rosterReplies[3].resolve({ state: roster })
  await settle()
  profiles.activeProfile = null
  profiles.epoch += 1
  revisited.render()
  check('无档案不请求并清空 roster', rosterRequests() === 4 && actualStore.getState().npcRoster === null)
  check('页面传递 profileMissing', nodes(revisited.tree).find((node) => node.type === 'NpcConsolePanel').props.profileMissing)
  backend.snapshot.phase = 'starting'
  profiles.activeProfile = '档案 C'
  profiles.epoch += 1
  revisited.render()
  check('后端未 ready 时切档案也不请求', rosterRequests() === 4)
  backend.snapshot.phase = 'ready'
  revisited.render()
  check('后端恢复后当前 scope 读取一次', rosterRequests() === 5 && actualStore.getState().profile === '档案 C')
  rosterReplies[4].resolve({ state: null })
  await settle()
  const aside = byId(revisited, 'play-module-panels')
  check('aside 语义保留', aside?.type === 'aside' && aside.props['aria-label'] === '模块面板扩展位')
  check('aside 保留音频 NPC 战斗三块', nodes(aside).filter((node) => ['AudioPanel', 'NpcConsolePanel'].includes(node.type) || node.props['data-testid'] === 'play-combat-panel').length === 3)
  check('战斗卡位提示待开放', textOf(byId(revisited, 'play-combat-panel')).includes('待开放'))
  revisited.unmount()
  check('面板零直连网络与新开窗逻辑', !/apiRequest|\bfetch\(|WebviewWindow|@tauri-apps/.test(panelSource))
  check('面板不消费全局预设库', !/usePresetsStore|presets\/library|presetCharacterId/.test(panelSource))
  check('页面与面板无轮询', !/setInterval|setTimeout/.test(panelSource + playSource))
} catch (error) {
  check('smoke 完整执行', false)
  console.error(error)
} finally {
  view?.unmount()
}
const passed = checks.filter(Boolean).length
console.log(`[smoke-npc-console] 断言 ${checks.length} 条，通过 ${passed} 条，失败 ${checks.length - passed} 条`)
process.exitCode = passed === checks.length ? 0 : 1
