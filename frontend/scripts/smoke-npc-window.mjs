#!/usr/bin/env node
/** D7R1 窗口纯逻辑与注入式 API 回归；不访问真实 Tauri、网络或服务。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import {
  npcWindowLabel, npcWindowUrl, npcWindowOptions, parseNpcWindowQuery, createNpcWindowOpener,
} from '../src/lib/npc-window-core.ts'

let count = 0
function check(name, value) { assert.ok(value, name); count += 1 }
check('合法label保持', npcWindowLabel('Ab09_-', 'play') === 'npc-play-Ab09_-')
check('非法字符逐字符替换', npcWindowLabel('a中 /?b', 'play') === 'npc-play-a----b')
check('emoji按JS正则逐字符替换', npcWindowLabel('a😀b', 'play') === 'npc-play-a--b')
check('截断48', npcWindowLabel('a'.repeat(60), 'play') === 'npc-play-' + 'a'.repeat(48))
check('先净化后截断', npcWindowLabel('中'.repeat(49), 'play') === 'npc-play-' + '-'.repeat(48))
check('确定性', npcWindowLabel('Npc/测试', 'play') === npcWindowLabel('Npc/测试', 'play'))
check('不同uuid不同label', npcWindowLabel('a'.repeat(32), 'play') !== npcWindowLabel('b'.repeat(32), 'play'))
const url = npcWindowUrl('n&?#/ 中', '名 & + #?', 'prepare')
check('相对hash URL', url.startsWith('index.html#/npc-window?'))
check('query正确编码', url === 'index.html#/npc-window?npcId=' + encodeURIComponent('n&?#/ 中') + '&name=' + encodeURIComponent('名 & + #?') + '&scope=prepare')
check('query roundtrip', JSON.stringify(parseNpcWindowQuery(url.split('?')[1])) === JSON.stringify({ npcId: 'n&?#/ 中', name: '名 & + #?', scope: 'prepare' }))
check('缺npcId', parseNpcWindowQuery('?name=foo') === null)
check('空npcId', parseNpcWindowQuery('?npcId=') === null)
check('空白npcId', parseNpcWindowQuery('?npcId=%20%20') === null)
check('name可省略', parseNpcWindowQuery('?npcId=n').name === '')
check('原始id不trim', parseNpcWindowQuery('?npcId=%20n%20').npcId === ' n ')
check('加号编码', parseNpcWindowQuery('?npcId=a%2Bb&name=x+y').npcId === 'a+b')
const options = npcWindowOptions('n', '名字', 'play')
check('尺寸与title', options.title === '开团对话 · 名字' && options.width === 420 && options.height === 640 && options.minWidth === 360 && options.minHeight === 480 && options.resizable)
check('无置顶', !('alwaysOnTop' in options))
const calls = []
let existing = null
const runtime = {
  isTauri: () => true,
  getByLabel: async (label) => { calls.push(['get', label]); return existing },
  create: async (label, opts) => { calls.push(['create', label, opts]) },
  openBrowser: (address, label) => { calls.push(['browser', address, label]) },
}
const open = createNpcWindowOpener(runtime)
await open('n', '名', 'play')
check('先查询再创建', calls[0][0] === 'get' && calls[1][0] === 'create' && calls[1][1] === 'npc-play-n')
check('创建配置一致', JSON.stringify(calls[1][2]) === JSON.stringify(npcWindowOptions('n', '名', 'play')))
let focused = 0
existing = { setFocus: async () => { focused += 1 } }
calls.length = 0
await open('n', '重命名', 'play')
check('已有窗口只聚焦', focused === 1 && calls.length === 1 && calls[0][0] === 'get')
const browser = createNpcWindowOpener({ ...runtime, isTauri: () => false })
calls.length = 0
await browser('n', '名字', 'play')
check('浏览器不触Tauri', calls.length === 1 && calls[0][0] === 'browser')
check('浏览器同URL同label', calls[0][1] === npcWindowUrl('n', '名字', 'play') && calls[0][2] === 'npc-play-n')
let rejected = false
try { await createNpcWindowOpener({ ...runtime, isTauri: () => false, openBrowser: () => { throw new Error('blocked') } })('n', '', 'play') }
catch { rejected = true }
check('popup失败可见', rejected)
let created = 0
let release
let windowExists = false
const concurrent = createNpcWindowOpener({
  ...runtime,
  getByLabel: async () => windowExists ? existing : null,
  create: async () => {
    created += 1
    await new Promise((resolve) => { release = resolve })
    windowExists = true
  },
})
const first = concurrent('same', '名', 'play')
const second = concurrent('same', '名', 'play')
await Promise.resolve()
check('连点只创建一次', created === 1)
release()
await Promise.all([first, second])
check('连点完成聚焦', focused === 2)
let attempts = 0
const retry = createNpcWindowOpener({ ...runtime, getByLabel: async () => null, create: async () => { attempts += 1; if (attempts === 1) throw new Error('create failed') } })
try { await retry('n', '', 'play') } catch { /* 预期错误；验证锁释放。 */ }
await retry('n', '', 'play')
check('创建失败后锁释放', attempts === 2)
check('旧书签默认开团，无效入口拒绝', parseNpcWindowQuery('?npcId=n').scope === 'play' && parseNpcWindowQuery('?npcId=n&scope=invalid') === null)
existing = null
calls.length = 0
await Promise.all([open('same', '名', 'play'), open('same', '名', 'prepare')])
check('同一 NPC 的两个入口各开独立窗口', calls.filter(([method]) => method === 'create').map(([, label]) => label).sort().join(',') === 'npc-play-same,npc-prepare-same')
const read = (name) => fs.readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const routes = read('routes.tsx')
const page = read('pages/npc-window.tsx')
check('窗口路由存在', routes.includes('path="/npc-window"'))
const nav = routes.slice(routes.indexOf('export const NAV_ITEMS'), routes.indexOf('] as const'))
check('窗口不进导航', !nav.includes('/npc-window') && (nav.match(/path:/g) ?? []).length === 4)
check('独立HTTP引导', page.includes("'/api/system/profiles'") && page.includes("'/api/npc/roster'") && !page.includes('usePrepareStore') && !page.includes('useProfilesStore'))
check('缺失NPC错误UI', page.includes('NPC 不存在或档案已切换') && page.includes("role={error ? 'alert' : 'status'}"))
check('使用state.items实际契约', page.includes('roster.state?.items.find') && page.includes('row.npcId === query.npcId'))
check('不信首帧name', page.includes('displayName={result.displayName}') && page.includes('query.name'))
check('窗口显示层组合', page.includes('npcDisplayName(item, config.showOriginalModuleName)') && page.includes("'/api/system/config'"))
check('标题不吃roster原始名', !page.includes('对话 · ${item.name}') && !page.includes('displayName={result.item.name}'))
check('Dialog文件删除', !fs.existsSync(new URL('../src/components/npc/npc-chat-dialog.tsx', import.meta.url)))
const bridge = read('lib/npc-window.ts')
check('实际isTauri接线', bridge.includes("import { isTauri } from '@tauri-apps/api/core'") && bridge.includes('  isTauri,'))
check('创建异步错误传播', bridge.includes("once('tauri://created'") && bridge.includes("once('tauri://error'"))
console.log('[smoke-npc-window] ' + count + '/' + count + ' 断言通过')
process.exitCode = 0
setTimeout(() => process.exit(process.exitCode ?? 0), 500).unref()
