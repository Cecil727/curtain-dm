#!/usr/bin/env node
/**
 * D5R1 全局预设 NPC 库纯计算冒烟——零服务器、零网络、零真实上传。
 *
 * 直接加载：
 *   - stores/presets-core.ts：导入 / 立绘上传的前置校验、data URL 拆分、占位色块参数、两码文案
 *   - api/client/errors.ts：D5R1 两码接线与不可重试口径
 *
 * 另做静态红线扫描：预设 store ⛔ 不接档案 epoch、区块 ⛔ 不打包二进制占位图、
 * ⛔ 不直连 fetch（一律走类型化 client）、vault 页占位卡已替换。
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { API_ERROR_CODES, ApiError, mapBackendErrorCode } from '../src/api/client/errors.ts'
import {
  MAX_JSON_BYTES,
  MAX_PORTRAIT_BYTES,
  PORTRAIT_MIME_TYPES,
  PRESET_ERROR_TEXT,
  PRESET_GROUP_ORDER,
  buildImportRequest,
  buildPortraitRequest,
  groupCountLabel,
  portraitHue,
  portraitInitial,
  presetErrorText,
  visiblePresetGroups,
  splitDataUrl,
} from '../src/stores/presets-core.ts'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const SRC_ROOT = path.resolve(HERE, '..', 'src')
const checks = []

/** 剥掉注释后再做静态红线断言，避免设计注释中的词被误判。 */
function stripComments(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^[ \t]*\/\/.*$/gm, '')
}

function check(name, ok, detail = '') {
  checks.push(ok)
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${name}${detail === '' ? '' : ` — ${detail}`}`)
}

function readSource(relativePath) {
  return stripComments(fs.readFileSync(path.join(SRC_ROOT, relativePath), 'utf8'))
}

const VALID_CARD = JSON.stringify({
  spec: 'chara_card_v2',
  data: { name: '彩蛋人物', description: '描述' },
})

// A) 两码接线 / 不可重试
for (const code of ['PRESET_INVALID', 'PRESET_NOT_FOUND']) {
  check(
    `A ${code} 前端码表就位`,
    typeof API_ERROR_CODES[code] === 'string' && API_ERROR_CODES[code].length > 0,
  )
  check(`A ${code} 后端码映射`, mapBackendErrorCode(code) === code)
  check(`A ${code} 不进 RETRYABLE_CODES`, new ApiError({ code }).retryable === false)
}

// B) 常量与后端同口径
check('B 立绘 mime 白名单恰三项', PORTRAIT_MIME_TYPES.length === 3)
check('B 体积上限 1MB / 5MB', MAX_JSON_BYTES === 1024 * 1024 && MAX_PORTRAIT_BYTES === 5 * 1024 * 1024)
check(
  'B 分组顺序 = 社区 / 种族 / 自定义',
  PRESET_GROUP_ORDER.join(',') === 'community,races,custom',
)

// C) 立绘 URL / 占位色块参数
const presetGroups = PRESET_GROUP_ORDER.map((id) => ({ id }))
check(
  'C 两个可见分组按原顺序保留，经典种族组不显示',
  visiblePresetGroups(presetGroups).map((group) => group.id).join(',') === 'community,custom',
)
check('C 占位首字取首字符', portraitInitial('  薇拉·影歌 ') === '薇')
check('C 空名占位回落问号', portraitInitial('   ') === '?')
const hue = portraitHue('薇拉·影歌')
check('C 色相稳定且在 0..359', hue >= 0 && hue < 360 && hue === portraitHue('薇拉·影歌'))
check('C 组头计数文案', groupCountLabel(5) === '5 位人物')

// D) 导入前置校验
const okImport = buildImportRequest('card.json', VALID_CARD.length, VALID_CARD)
check('D 合法 v2 通过且原样透传', okImport.ok && okImport.body.contentJson === VALID_CARD)
check(
  'D 非 .json 文件拦截',
  !buildImportRequest('card.txt', VALID_CARD.length, VALID_CARD).ok,
)
check(
  'D 超 1MB 拦截',
  !buildImportRequest('card.json', MAX_JSON_BYTES + 1, VALID_CARD).ok,
)
check('D 空内容拦截', !buildImportRequest('card.json', 0, '   ').ok)
check('D 损坏 JSON 拦截', !buildImportRequest('card.json', 10, '{ oops').ok)
check(
  'D spec 不符拦截',
  !buildImportRequest('card.json', 10, JSON.stringify({ spec: 'chara_card_v2_old' })).ok,
)
check(
  'D 空 name 拦截',
  !buildImportRequest(
    'card.json',
    10,
    JSON.stringify({ spec: 'chara_card_v2', data: { name: '  ' } }),
  ).ok,
)

// E) data URL 拆分 / 立绘上传前置校验
const split = splitDataUrl('data:image/png;base64,QUJD')
check('E data URL 拆分', split !== null && split.mimeType === 'image/png' && split.imageBase64 === 'QUJD')
check('E 非 data URL 回落 null', splitDataUrl('QUJD') === null)
check('E 空 base64 回落 null', splitDataUrl('data:image/png;base64,') === null)
check(
  'E webp 上传通过',
  buildPortraitRequest(128, 'image/webp', 'QUJD').ok === true,
)
check('E gif 非白名单拦截', !buildPortraitRequest(128, 'image/gif', 'QUJD').ok)
check('E 超 5MB 拦截', !buildPortraitRequest(MAX_PORTRAIT_BYTES + 1, 'image/png', 'QUJD').ok)
check('E 空立绘内容拦截', !buildPortraitRequest(128, 'image/png', '  ').ok)

// F) 两码中文文案
check(
  'F PRESET_INVALID 中文文案',
  presetErrorText('PRESET_INVALID', null) === PRESET_ERROR_TEXT.PRESET_INVALID,
)
check(
  'F PRESET_NOT_FOUND 中文文案',
  presetErrorText('PRESET_NOT_FOUND', '后端说明') === PRESET_ERROR_TEXT.PRESET_NOT_FOUND,
)
check('F 未知码回落后端说明', presetErrorText('CUSTOM', '后端说明') === '后端说明')
check('F 无码无说明回落兜底', presetErrorText(null, null).includes('预设库操作失败'))

// G) 静态红线
const errorsSource = readSource('api/client/errors.ts')
for (const code of ['PRESET_INVALID', 'PRESET_NOT_FOUND']) {
  check(
    `G errors.ts 码表接线（${code}）`,
    new RegExp(`^\\s{2}${code}: '`, 'm').test(errorsSource),
  )
  check(
    `G errors.ts 后端码映射（${code}）`,
    errorsSource.includes(`${code}: '${code}'`),
  )
}
const presetsStore = readSource('stores/presets.ts')
const presetsCore = readSource('stores/presets-core.ts')
check('G 预设 store ⛔ 不接档案 epoch', !/epoch/.test(presetsStore))
check('G 预设 store/core 零 localStorage', !/localStorage|indexedDB|sessionStorage/i.test(presetsStore + presetsCore))
check('G presets-core 零 @/ 别名', !presetsCore.includes('@/'))
check('G 预设 store 仅走类型化 client', presetsStore.includes("from '@/api/client'") && !/fetch\(/.test(presetsStore))

const section = readSource('pages/vault/preset-npc-section.tsx')
check('G 区块有上传 JSON 入口', section.includes('导入预设') && section.includes('accept=".json"'))
check('G 区块有上传立绘入口', section.includes('上传立绘') && section.includes('image/png,image/jpeg,image/webp'))
check('G 区块有删除入口与二次确认', section.includes('删除') && section.includes('确认删除'))
const portraitComponent = readSource('components/npc/preset-portrait.tsx')
check('G 仓库管理使用共享预设立绘组件', section.includes('<PresetPortrait'))
check('G 共享组件通过类型化客户端请求立绘', portraitComponent.includes("apiRequest('get', '/api/presets/{characterId}/portrait'") && portraitComponent.includes("responseType: 'blob'"))
check('G 立绘按风格重取并在卸载后释放', portraitComponent.includes('query: { style }') && portraitComponent.includes('URL.revokeObjectURL(') && portraitComponent.includes('controller.abort()'))
check('G 区块 ⛔ 不直连 fetch', !/fetch\(/.test(section))

const vaultPage = readSource('pages/vault/index.tsx')
check('G vault 页已换实装区块', vaultPage.includes('PresetNpcSection') && !vaultPage.includes('Day 6 占位'))
const pageFiles = fs.readdirSync(path.join(SRC_ROOT, 'pages', 'vault'))
check(
  'G 预设区块 ⛔ 不打包二进制占位图',
  !pageFiles.some((name) => /\.(png|jpe?g|webp|gif|svg|bmp)$/i.test(name)),
)

const failed = checks.filter((ok) => !ok).length
console.log(`[smoke-presets] 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`)
process.exitCode = failed === 0 ? 0 : 1
setTimeout(() => {
  process.exit(process.exitCode ?? 0)
}, 500)
