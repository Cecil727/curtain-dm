#!/usr/bin/env node
/** 音频纯逻辑与静态接线 smoke；零服务、零网络。 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { audioErrorText, buildAudioRequest, tagsFor } from '../src/stores/audio-core.ts'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const checks = []
function check(name, ok) {
  checks.push(Boolean(ok))
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${name}`)
}
const read = (name) => fs.readFileSync(path.join(root, name), 'utf8')
const store = read('frontend/src/stores/audio.ts')
const panel = read('frontend/src/components/audio/audio-panel.tsx')
const play = read('frontend/src/pages/play/index.tsx')
const core = read('frontend/src/stores/audio-core.ts')
const schema = read('frontend/src/api/schema.d.ts')
const library = { presets: [{category: '动态类别', tags: [' 原文 标签 ', '第二项']}], library: {} }
check('类别和标签来自响应', tagsFor(library, '动态类别').join('|') === ' 原文 标签 |第二项')
check('未知类别为空', tagsFor(library, '不存在').length === 0)
check('未加载预设为空', tagsFor(null, '').length === 0)
check('纯预设省略freeText', !('freeText' in buildAudioRequest('动态类别', 'Boss战', ' ')))
check('空标签省略tagL2', !('tagL2' in buildAudioRequest('动态类别', null, '')))
check('自由描述trim', buildAudioRequest('动态类别', null, ' 女声 ').freeText === '女声')
check('标签逐字保留', buildAudioRequest('动态类别', ' 原文 标签 ', '').tagL2 === ' 原文 标签 ')
check('按页面提交仅检索本地，默认topK为5', buildAudioRequest('动态类别', null, '').topK === 5 && buildAudioRequest('动态类别', null, '女声').localOnly === true)
check('缺库错误detail映射', audioErrorText('HTTP_ERROR', 'AUDIO_LIBRARY_NOT_FOUND', 'x') === '曲库未就绪，请重装应用。')
check('缺库错误code映射', audioErrorText('AUDIO_LIBRARY_NOT_FOUND', undefined, 'x').includes('重装'))
check('非法请求映射', audioErrorText('HTTP_ERROR', 'AUDIO_INVALID', 'x').includes('200'))
check('其他错误保留消息', audioErrorText('LLM_UPSTREAM_ERROR', undefined, '上游错误') === '上游错误')
check('纯逻辑仅类型依赖', !/^import (?!type)/m.test(core))
check('类型来自生成schema', core.includes("components['schemas']['AudioSearchRequest']"))
check('store使用client', store.includes("from '@/api/client'"))
check('GET预设接线', store.includes("apiRequest('get', '/api/audio/presets')"))
check('POST检索接线', store.includes("apiRequest('post', '/api/audio/search'"))
check('本地检索无需先验证云端 API', !store.includes('requireLlmApi') && !store.includes('timeoutMs: 135_000'))
check('store无直连fetch', !/\bfetch\(/.test(store))
check('全局曲库不接档案', !/profilesStore|activeProfile|epoch/.test(store))
check('并发请求守卫', store.includes('state.searching || state.loading'))
check('类别选择自动检索', /selectCategory:[\s\S]*?await get\(\)\.search\(\)/.test(store))
check('标签选择自动检索', /selectTag:[\s\S]*?await get\(\)\.search\(\)/.test(store))
check('动态大类页签', panel.includes('audio.presets?.presets.map'))
check('标签动态派生', panel.includes('tagsFor(audio.presets, audio.category)'))
check('动态标签按钮流', panel.includes('tags.map'))
check('输入示例和长度', panel.includes('更阴暗一点带女声吟唱') && panel.includes('maxLength={200}'))
check('表单和按钮检索', panel.includes('audio.search()') && panel.includes('检索配乐'))
check('直接链接零改写', panel.includes('href={track.url}'))
check('链接新页与noreferrer', (panel.match(/target="_blank" rel="noreferrer"/g) ?? []).length === 2)
check('作者时长特点', ['track.author', 'track.duration', 'track.features'].every((key) => panel.includes(key)))
check('强匹配仍可主动打开补搜链接', panel.includes('audio.result.fallback.items.length > 0') && panel.includes('audio.result.fallback.triggered && audio.result.tracks.length > 0'))
check('补搜明确说明在系统浏览器搜索', panel.includes('在系统浏览器搜索'))
check('兜底searchUrl原样', panel.includes('href={item.searchUrl}'))
check('错误态和空态', panel.includes('role="alert"') && panel.includes('库内暂无匹配曲目'))
check('重试加载', panel.includes('重试加载'))
check('改写特征显示', panel.includes('rewrite.featureWords.join'))
check('AudioPanel进入play', play.includes('<AudioPanel disabled={!backendReady} />'))
check('NPC控制台与战斗卡位保留', play.includes('<NpcConsolePanel') && play.includes('>战斗辅助</CardTitle>') &&
  play.includes('data-testid="play-combat-panel"') && play.includes('待开放'))
check('模块面板语义入口保留', play.includes('data-testid="play-module-panels"') && play.includes('aria-label="模块面板扩展位"'))
check('schema预设路由', schema.includes('"/api/audio/presets"'))
check('schema检索路由', schema.includes('"/api/audio/search"'))
check('零硬编码大类清单', !/\['战斗'|\['氛围'/.test(core + store + panel))
check('无Tauri接线', !/@tauri-apps|invoke\(/.test(core + store + panel))
const passed = checks.filter(Boolean).length
console.log(`[smoke-audio] ${passed}/${checks.length} 断言通过`)
process.exitCode = passed === checks.length ? 0 : 1
