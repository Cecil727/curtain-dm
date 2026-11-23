#!/usr/bin/env node
/** D7R3 offline archive policy, task lifecycle, timeout and UI wiring checks. */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { archiveAction, createArchiveBatch, waitArchiveTasks, withArchiveDeadline, ArchiveTimeoutError, EXIT_ARCHIVE_TIMEOUT_MS } from '../src/lib/npc-archive-core.ts'

let count = 0
function check(name, value) { assert.ok(value, name); count += 1 }
for (const policy of ['auto', 'ask', 'never']) {
  for (const tauri of [false, true]) {
    for (const profile of [false, true]) {
      for (const pending of [0, 1, 3]) {
        const expected = !tauri || !profile || pending === 0 || policy === 'never' ? 'skip' : policy === 'auto' ? 'archive' : 'ask'
        check(`policy ${policy}/${tauri}/${profile}/${pending}`, archiveAction(tauri, policy, profile, pending) === expected)
      }
    }
  }
}
check('exit timeout 120s', EXIT_ARCHIVE_TIMEOUT_MS === 120000)
const order = []
const tasks = await createArchiveBatch(['a', 'b'], async (id) => { order.push(id); return 'task-' + id })
check('create all before returning', JSON.stringify(order) === '["a","b"]')
check('created ids returned', JSON.stringify(tasks) === '["task-a","task-b"]')
let failed = false
const created = []
try {
  await createArchiveBatch(['a', 'b', 'c'], async (id) => {
    created.push(id)
    if (id === 'b') throw new Error('create failed')
    return id
  })
} catch { failed = true }
check('create error propagates', failed)
check('create stops on error', JSON.stringify(created) === '["a","b"]')
check('empty create no callback', (await createArchiveBatch([], async () => { throw new Error('unexpected') })).length === 0)
let polls = 0
let pauses = 0
const allOk = await waitArchiveTasks(['a', 'b'], async (id) => {
  polls += 1
  return id === 'a' || polls > 2 ? 'completed' : 'running'
}, async () => { pauses += 1 })
check('wait until all terminal', allOk && polls === 3 && pauses === 1)
for (const status of ['failed', 'cancelled']) {
  check('terminal failure ' + status, !await waitArchiveTasks(['a'], async () => status, async () => { throw new Error('terminal must not pause') }))
}
check('empty wait immediate', await waitArchiveTasks([], async () => { throw new Error('unexpected') }, async () => {}))
let observedSignal
const value = await withArchiveDeadline(async (signal) => { observedSignal = signal; return 7 }, 1000)
check('deadline returns work result', value === 7)
check('deadline cleans signal on success', observedSignal.aborted)
let timeoutError
try {
  await withArchiveDeadline((signal) => {
    observedSignal = signal
    return new Promise(() => {})
  }, 5)
} catch (error) { timeoutError = error }
check('deadline timeout typed', timeoutError instanceof ArchiveTimeoutError)
check('deadline aborts in-flight', observedSignal.aborted)
check('deadline visible timeout message', timeoutError.message === '归档未完成，仍将退出')
let failure
try { await withArchiveDeadline(async () => { throw new Error('HTTP failed') }) } catch (error) { failure = error }
check('deadline preserves HTTP failure', failure.message === 'HTTP failed')
const read = (name) => fs.readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const close = read('components/npc/archive-close-guard.tsx')
const page = read('pages/npc-window.tsx')
const app = read('App.tsx')
const profile = read('components/profile/profile-dialogs.tsx')
const panel = read('components/npc/npc-archive-panel.tsx')
const confirm = read('components/npc/archive-confirm.tsx')
const library = read('pages/prepare/module-npc-section.tsx')
const api = read('lib/npc-archive.ts')
check('npc guard carries locked identity and bootstrap policy', page.includes('npcId={result.item.npcId}') && page.includes('profile={result.profile}') && page.includes('policy={result.archivePolicy}') && page.includes('scope={parsed.scope}'))
check('main guard only outside npc route', app.includes("pathname === '/npc-window' ? (") && app.includes(': <AppShell><ArchiveCloseGuard />'))
check('close native-only', close.includes('if (!isTauri()) return'))
check('NPC close interception before async work', /window\.onCloseRequested\(\(event\) => \{\s*event\.preventDefault\(\)\s*requestClose\(\)/.test(close))
check('main listens for explicit exit requests', close.includes('window.listen(EXIT_REQUESTED_EVENT, requestClose)'))
check('close repeated request blocked', close.includes('if (busy.current) return'))
check('skip archive closes the NPC window or exits the whole app', close.includes("selected === 'never'") && close.includes("npcId ? getCurrentWindow().destroy() : invoke('exit_app')"))
check('close looks up pending work and scopes an NPC window to its own conversation', close.includes('await pendingArchives(scope ? [scope] : undefined, controller.signal)') && close.includes('npcId ? pending.filter((target) => target.npcId === npcId) : pending'))
check('close empty pending skips', close.includes("action === 'skip'"))
check('close policy ask shows prompt', close.includes("action === 'ask'") && close.includes('setPrompt({ targets, busy: false'))
check('npc closes after create without waiting', close.includes('if (npcId) {\n        await createPendingArchives(targets)\n      } else {'))
check('main waits creation and all terminal in total deadline', close.includes('withArchiveDeadline(async (signal)') && close.includes('createPendingArchives(targets, signal)') && close.includes('waitArchives(tasks, signal)'))
check('exit progress count', close.includes('正在归档 ${String(prompt.targets.length)} 个会话'))
check('exit timeout catches and exits', close.includes('error instanceof ArchiveTimeoutError') && close.includes('error: error.message'))
check('close prompt exact choices', ['归档并关闭', '直接关闭', '归档并退出', '直接退出'].every((label) => close.includes(label)))
check('close unregisters on unmount', close.includes('if (disposed) { stop(); return }') && close.includes('unlisten?.()'))
check('old npc window across profile switch exempt', close.includes('active !== profile'))
check('create browser exemption', profile.includes('if (isTauri())'))
check('create no active exemption', profile.includes('profiles.some((row) => row.isActive)'))
check('create policy three branches', profile.includes("policy !== 'never'") && profile.includes("action === 'ask'") && profile.includes("action === 'archive'"))
check('create tasks before profile creation', profile.indexOf('await createPendingArchives(targets)') < profile.indexOf('await createProfile(trimmed)'))
check('create confirm choices', profile.includes('归档并创建') && profile.includes('直接创建'))
check('confirm uses existing overlay convention', confirm.includes('fixed inset-0 z-50') && confirm.includes('role="dialog"') && confirm.includes('aria-modal="true"'))
check('confirm disabled while busy', confirm.includes('disabled={busy}') && confirm.includes('LoaderCircle'))
check('library menu opens archive', library.includes('onSelect={() => setArchiveOpen(true)}>查看归档会话') && !library.includes('归档功能实装后开放'))
check('library panel identity', library.includes('NpcArchivePanel npcId={item.npcId} name={displayName} scope="prepare"'))
check('panel empty and view state', panel.includes('暂无归档会话') && panel.includes('card?.content'))
check('panel read API', panel.includes("apiRequest('get', '/api/npc/{npcId}/archive'"))
check('panel manual edit PUT', panel.includes("apiRequest('put', '/api/npc/{npcId}/archive'") && panel.includes('body: { content: draft?.trim()'))
check('panel textarea trim and length', panel.includes('maxLength={4000}') && panel.includes('!draft.trim()'))
check('panel edit cancel save', ['>编辑<', '>取消<', '>保存<'].every((label) => panel.includes(label)))
check('panel regenerate waits then refresh', panel.indexOf('await createArchive(') < panel.indexOf('await waitArchives(') && panel.indexOf('await waitArchives(') < panel.indexOf('const result = await apiRequest'))
check('panel terminal failure visible', panel.includes('归档任务失败或已取消，请重试') && panel.includes('role="alert"'))
check('panel busy prevents reentry', panel.includes('locked.current || busy') && panel.includes('disabled={busy}') && panel.includes('animate-spin'))
check('panel timestamps', ['createdAt', 'updatedAt', 'editedAt'].every((key) => panel.includes(key)))
check('panel unmount aborts polling', panel.includes('request.abort()') && panel.includes('waitArchives([taskId], signal)'))
check('取消旧读取不会设置错误或清除新请求的加载状态',
  panel.includes(".catch((err: unknown) => { if (!signal.aborted) setError") &&
  panel.includes('.finally(() => { if (!signal.aborted) setBusy(false) })'))
check('policy hydrated store preferred', api.indexOf("settings.hydration === 'ready'") < api.indexOf("'/api/system/config'"))
check('pending and archive use product API', api.includes("'/api/npc/archive-pending'") && api.includes("'/api/npc/{npcId}/archive'"))
check('task poll uses existing status API', api.includes("'/api/tasks/{task_id}'") && api.includes('signal?.throwIfAborted()'))
console.log('[smoke-npc-archive] ' + count + '/' + count + ' 断言通过')
