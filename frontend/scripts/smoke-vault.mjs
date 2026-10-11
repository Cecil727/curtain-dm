#!/usr/bin/env node
/**
 * D4R4 仓库管理纯计算冒烟——零服务器、零网络、零真实 Key。
 *
 * 直接加载：
 *   - stores/vault-core.ts：probe 五码映射 / corpus-meta 展示映射 / 双模式 patch / scope 分支
 *   - api/client/errors.ts：D4R1 四码接线与不可重试口径
 *
 * 另做静态红线扫描：Key 不进前端存储、只读页无上传/替换/删除入口、settings 不再保留 llmKeyDraft。
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { API_ERROR_CODES, ApiError, mapBackendErrorCode } from '../src/api/client/errors.ts'
import {
  PROBE_ERROR_TEXT,
  buildClearKeyPatch,
  buildEndpointPatch,
  buildModePatch,
  buildRetrievalRequest,
  corpusMetaToView,
  decideRetrievalScope,
  emptyHitsText,
  endpointDirty,
  formatBuiltAt,
  formatInteger,
  probeResultToState,
  retrievalErrorText,
  validateEndpointDraft,
} from '../src/stores/vault-core.ts'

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

// A) probe 五码 → 中文文案完备性 / 成功绿勾语义
const PROBE_CODES = [
  'LLM_NOT_CONFIGURED',
  'LLM_INVALID_KEY',
  'LLM_INSUFFICIENT_BALANCE',
  'LLM_NETWORK_ERROR',
  'LLM_UPSTREAM_ERROR',
]
check('A probe 文案表恰五码', Object.keys(PROBE_ERROR_TEXT).length === 5)
for (const code of PROBE_CODES) {
  const state = probeResultToState({ ok: false, errorCode: code, message: 'backend message', latencyMs: 9 })
  check(`A ${code} → 明确中文原因`, state.phase === 'error' && state.message === PROBE_ERROR_TEXT[code])
}
const success = probeResultToState({ ok: true, errorCode: null, message: null, latencyMs: 123 })
check(
  'A probe 成功 → success + latencyMs',
  success.phase === 'success' && success.message.includes('123') && success.latencyMs === 123,
)
const unknown = probeResultToState({ ok: false, errorCode: 'CUSTOM', message: '后端说明', latencyMs: 1 })
check('A 未知 probe 码回落后端说明', unknown.phase === 'error' && unknown.message === '后端说明')

// D6R1.5 reasoning projection and read-only display.
for (const reasoningModel of [true, false, null]) {
  check(
    `A reasoningModel=${String(reasoningModel)} projection`,
    probeResultToState({ ok: true, latencyMs: 1, reasoningModel }).reasoningModel === reasoningModel,
  )
}
check('A failed probe hides reasoning hint',
  probeResultToState({ ok: false, latencyMs: 1, reasoningModel: true }).reasoningModel === null)
const apiManagement = fs.readFileSync(path.join(SRC_ROOT, 'pages/vault/api-management-section.tsx'), 'utf8')
check('A read-only hint gated by true',
  apiManagement.includes('state.reasoningModel === true') &&
  apiManagement.includes('检测到思维链模型，将自动分配思考预算（总输出上限的一半）'))

// B) corpus-meta → 只读展示映射
const view = corpusMetaToView({
  corpusVersion: 'dnd5e-chm-2026.08.06+41305804b4',
  docCount: 7016,
  chunkCount: 41356,
  builtAt: '2026-09-22T17:40:47.111742+00:00',
  sourceStatement: '规则知识库来源：开源项目《5E不全书》。',
  navPageCount: 10,
  aliasCount: 5002,
  spellMetaCount: 1220,
  navEdgesCount: 5002,
})
check('B 版本号原样展示', view.corpusVersion === 'dnd5e-chm-2026.08.06+41305804b4')
check('B 条目数千分位', view.docCountText === '7,016' && view.chunkCountText === '41,356')
check('B 构建时间秒级 UTC', view.builtAtText === '2026-09-22 17:40:47 UTC')
check('B 四项技术计数齐全', view.counters.map((item) => item.value).join(',') === '10,5,002,1,220,5,002')
check('B 来源声明透传', view.sourceStatement.includes('5E不全书'))

// C) 双模式 patch 构造 / Key 三态
check(
  'C 模式 patch 只带 mode',
  JSON.stringify(buildModePatch('per_page')) === JSON.stringify({ llm: { mode: 'per_page' } }),
)
const globalPatch = buildEndpointPatch('global', {
  baseUrl: ' https://api.deepseek.com ',
  model: ' deepseek-flash ',
  apiKey: ' test-key ',
})
check(
  'C global patch：base/model trim + Key 写入',
  globalPatch.llm.global.baseUrl === 'https://api.deepseek.com' &&
    globalPatch.llm.global.model === 'deepseek-flash' &&
    globalPatch.llm.global.apiKey === 'test-key',
)
const pagePatch = buildEndpointPatch('prepare', {
  baseUrl: 'https://api.deepseek.com',
  model: 'deepseek-flash',
  apiKey: '',
})
check(
  'C per_page patch：apiKey 空串整体省略（不误清除）',
  pagePatch.llm.pages.prepare.baseUrl === 'https://api.deepseek.com' &&
    pagePatch.llm.pages.prepare.model === 'deepseek-flash' &&
    !Object.prototype.hasOwnProperty.call(pagePatch.llm.pages.prepare, 'apiKey'),
)
check(
  'C 清除 Key 走显式空串',
  JSON.stringify(buildClearKeyPatch('play')) === JSON.stringify({ llm: { pages: { play: { apiKey: '' } } } }),
)
check(
  'C endpointDirty：Key 草稿非空即 dirty',
  endpointDirty(
    { baseUrl: 'https://api.deepseek.com', model: 'deepseek-flash', hasApiKey: true },
    { baseUrl: 'https://api.deepseek.com', model: 'deepseek-flash', apiKey: 'x' },
  ),
)
check(
  'C 端点校验拦截非法 Base URL / 空模型',
  validateEndpointDraft({ baseUrl: 'api.deepseek.com', model: 'deepseek-flash', apiKey: '' }) !== null &&
    validateEndpointDraft({ baseUrl: 'https://api.deepseek.com', model: '', apiKey: '' }) !== null,
)

// D) 检索 scope 三分支 / 请求体边界
const npcDecision = decideRetrievalScope('npc', '档案A')
check('D npc → D7 占位', npcDecision.kind === 'placeholder' && npcDecision.message.includes('NPC 记忆点库建成后实装（D7）'))
const moduleMissing = decideRetrievalScope('module', null)
check(
  'D module 无档案 → 左上角引导',
  moduleMissing.kind === 'profile_required' && moduleMissing.message.includes('左上角'),
)
check('D module 有档案 → 发起检索', decideRetrievalScope('module', '档案A').kind === 'search')
check('D global → 发起检索', decideRetrievalScope('global', null).kind === 'search')
check('D 模组空库文案', emptyHitsText('module') === '模组库暂无内容。')
check('D 全局零命中文案', emptyHitsText('global') === '无结果，建议换问法。')
const validRequest = buildRetrievalRequest(' 火球术 ', 8, 'global')
check(
  'D 请求体：trim + topK + includeContext=false',
  validRequest.ok &&
    validRequest.body.query === '火球术' &&
    validRequest.body.topK === 8 &&
    validRequest.body.includeContext === false,
)
check('D 空查询拦截', buildRetrievalRequest('   ', 8, 'global').ok === false)
check('D topK=0 拦截', buildRetrievalRequest('火球术', 0, 'global').ok === false)
check('D topK=21 拦截', buildRetrievalRequest('火球术', 21, 'global').ok === false)
check('D 超长查询拦截', buildRetrievalRequest('火'.repeat(4001), 8, 'global').ok === false)
check(
  'D CORPUS_NOT_FOUND 明确重装文案',
  retrievalErrorText('CORPUS_NOT_FOUND', 'CORPUS_NOT_FOUND') === '语料缺失或损坏，请重新安装应用。',
)
check(
  'D PROFILE_REQUIRED 一等码引导左上方',
  retrievalErrorText('PROFILE_REQUIRED', null) === '请先在左上角选择档案。',
)
check(
  'D PROFILE_REQUIRED 旧 detail 嗅探形态不再命中',
  retrievalErrorText('HTTP_ERROR', 'PROFILE_REQUIRED') === null,
)

// E) errors.ts 四码接线 / 不可重试
check(
  'E API_ERROR_CODES 四码齐全',
  ['RETRIEVAL_INVALID', 'DICT_INVALID', 'NOT_IMPLEMENTED', 'CORPUS_NOT_FOUND'].every(
    (code) => typeof API_ERROR_CODES[code] === 'string' && API_ERROR_CODES[code].length > 0,
  ),
)
for (const code of ['RETRIEVAL_INVALID', 'DICT_INVALID', 'NOT_IMPLEMENTED', 'CORPUS_NOT_FOUND']) {
  check(`E ${code} 后端码映射`, mapBackendErrorCode(code) === code)
  const error = new ApiError({ code, message: '测试' })
  check(`E ${code} 不进 RETRYABLE_CODES`, error.retryable === false)
}

// E2) 幕间包 E：PROFILE_REQUIRED 一等码（文案 / 映射 / ⛔ 不进 RETRYABLE_CODES）
check(
  'E2 PROFILE_REQUIRED 一等码就位且不可重试',
  typeof API_ERROR_CODES.PROFILE_REQUIRED === 'string' &&
    API_ERROR_CODES.PROFILE_REQUIRED.length > 0 &&
    mapBackendErrorCode('PROFILE_REQUIRED') === 'PROFILE_REQUIRED' &&
    new ApiError({ code: 'PROFILE_REQUIRED' }).retryable === false,
)

// F) 静态红线：Key 不落前端存储 / 只读页无写入口 / settings 草稿已迁出
const files = {
  vaultStore: stripComments(fs.readFileSync(path.join(SRC_ROOT, 'stores/vault.ts'), 'utf8')),
  vaultCore: stripComments(fs.readFileSync(path.join(SRC_ROOT, 'stores/vault-core.ts'), 'utf8')),
  settingsStore: stripComments(fs.readFileSync(path.join(SRC_ROOT, 'stores/settings.ts'), 'utf8')),
  corpusSection: stripComments(fs.readFileSync(path.join(SRC_ROOT, 'pages/vault/corpus-section.tsx'), 'utf8')),
  apiSection: stripComments(fs.readFileSync(path.join(SRC_ROOT, 'pages/vault/api-management-section.tsx'), 'utf8')),
}
check(
  'F vault 全链零 localStorage / IndexedDB',
  !Object.values(files).some((source) => /localStorage|indexedDB|sessionStorage/i.test(source)),
)
check('F vault-core 零 @/ 别名', !files.vaultCore.includes("@/"))
check('F settings 不再管理 llmKeyDraft', !/llmKeyDraft|setLlmKeyDraft/.test(files.settingsStore))
check(
  'F 只读知识库区无文件上传控件',
  !/type="file"|FormData|fetch\(|apiRequest\(/.test(files.corpusSection),
)
check(
  'F API 管理仅走类型化 client',
  files.apiSection.includes("from '@/stores/vault'") && !/fetch\(|localStorage|indexedDB/i.test(files.apiSection),
)
check('F 格式小工具纯函数', formatInteger(1234567) === '1,234,567' && formatBuiltAt('bad') === 'bad')

const failed = checks.filter((ok) => !ok).length
console.log(`[smoke-vault] 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`)
process.exitCode = failed === 0 ? 0 : 1
setTimeout(() => {
  process.exit(process.exitCode ?? 0)
}, 500)
