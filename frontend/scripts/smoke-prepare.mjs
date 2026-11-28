#!/usr/bin/env node
/**
 * D5R2 备团页纯计算冒烟——零服务器、零网络、零真实上传。
 *
 * 直接加载：
 *   - stores/prepare-core.ts：上传前置校验、ArrayBuffer → base64、任务 SSE reducer、
 *     八类失败清单映射、占位文案常量
 *   - api/client/errors.ts：MODULE_UPLOAD_INVALID 接线与不可重试口径
 *
 * 另做静态红线扫描：四区块标题齐 / 上传按钮 accept 白名单 / 候选解析占位不假装 /
 * 预设库使用侧只读且不接 epoch / prepare store 接 epoch / 全部 ⛔ 不直连 fetch。
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { API_ERROR_CODES, ApiError, mapBackendErrorCode } from '../src/api/client/errors.ts'
import {
  FAILURE_LABELS,
  MAX_UPLOAD_BYTES,
  MODULE_ERROR_TEXT,
  MODULE_NPC_EMPTY_TEXT,
  MODULE_UPLOAD_INVALID_CODE,
  PARSE_GUIDE_TEXT,
  PRESET_READONLY_TEXT,
  UPLOAD_ACCEPT_ATTR,
  UPLOAD_EXTENSIONS,
  arrayBufferToBase64,
  buildUploadRequest,
  bytesToBase64,
  canStartCandidateParse,
  failureRows,
  formatBytes,
  hasSupportedExtension,
  ingestSummaryText,
  initialModuleTaskState,
  initialMemoryPointTaskState,
  reduceMemoryPointTaskEvent,
  memoryPointsCanGenerate,
  moduleErrorText,
  reduceModuleTaskEvent,
  stageLabel,
  taskIsActive,
} from '../src/stores/prepare-core.ts'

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

function readPrepareSources() {
  const dir = path.join(SRC_ROOT, 'pages', 'prepare')
  const names = fs.readdirSync(dir).filter((name) => name.endsWith('.tsx') || name.endsWith('.ts'))
  return {
    names,
    text: names.map((name) => readSource(path.join('pages', 'prepare', name))).join('\n'),
  }
}

// A) 新码接线 / 不可重试
check(
  'A MODULE_UPLOAD_INVALID 前端码表就位',
  typeof API_ERROR_CODES[MODULE_UPLOAD_INVALID_CODE] === 'string' &&
    API_ERROR_CODES[MODULE_UPLOAD_INVALID_CODE].length > 0,
)
check(
  'A MODULE_UPLOAD_INVALID 后端码映射',
  mapBackendErrorCode(MODULE_UPLOAD_INVALID_CODE) === MODULE_UPLOAD_INVALID_CODE,
)
check(
  'A MODULE_UPLOAD_INVALID 不进 RETRYABLE_CODES',
  new ApiError({ code: MODULE_UPLOAD_INVALID_CODE }).retryable === false,
)
check('A 码值为 MODULE_UPLOAD_INVALID', MODULE_UPLOAD_INVALID_CODE === 'MODULE_UPLOAD_INVALID')

// B) 常量与后端同口径
check('B 扩展名白名单恰三项', UPLOAD_EXTENSIONS.length === 3)
check('B accept 属性与白名单同源', UPLOAD_ACCEPT_ATTR === '.txt,.docx,.pdf')
check('B 体积上限 50MB', MAX_UPLOAD_BYTES === 50 * 1024 * 1024)
check(
  'B 新码中文文案',
  moduleErrorText(MODULE_UPLOAD_INVALID_CODE, null) === MODULE_ERROR_TEXT.MODULE_UPLOAD_INVALID,
)
check('B 未知码回落后端说明', moduleErrorText('CUSTOM', '后端说明') === '后端说明')

// C) 扩展名判定
check('C .txt 通过', hasSupportedExtension('绿龙.txt'))
check('C 大写扩展名通过', hasSupportedExtension('绿龙.DOCX'))
check('C .md 拦截', !hasSupportedExtension('绿龙.md'))
check('C 无扩展名拦截', !hasSupportedExtension('绿龙'))

// D) 上传请求体构造与前置校验
const okUpload = buildUploadRequest('绿龙.txt', 12, 'QUJD')
check(
  'D 合法上传通过且省略 moduleName',
  okUpload.ok && okUpload.body.fileName === '绿龙.txt' && !('moduleName' in okUpload.body),
)
const namedUpload = buildUploadRequest('绿龙.txt', 12, 'QUJD', '  绿龙模组  ')
check('D moduleName 非空则透传（去空白）', namedUpload.ok && namedUpload.body.moduleName === '绿龙模组')
const blankModule = buildUploadRequest('绿龙.txt', 12, 'QUJD', '   ')
check('D moduleName 空白 = 不传', blankModule.ok && !('moduleName' in blankModule.body))
check('D 白名单外拦截', !buildUploadRequest('绿龙.md', 12, 'QUJD').ok)
check('D 空文件名拦截', !buildUploadRequest('   ', 12, 'QUJD').ok)
check('D 空文件拦截', !buildUploadRequest('绿龙.txt', 0, 'QUJD').ok)
check('D 超 50MB 拦截', !buildUploadRequest('绿龙.txt', MAX_UPLOAD_BYTES + 1, 'QUJD').ok)
check('D base64 为空拦截', !buildUploadRequest('绿龙.txt', 12, '   ').ok)

// E) base64 编码（与 Node Buffer 逐字节一致）
const samples = [
  new Uint8Array([]),
  new Uint8Array([0]),
  new Uint8Array([0, 255]),
  new Uint8Array([1, 2, 3]),
  new Uint8Array([1, 2, 3, 4]),
  new Uint8Array([255, 254, 253, 252, 251]),
  new TextEncoder().encode('绿龙巢穴 Encounter #1'),
]
check(
  'E bytesToBase64 与 Buffer 一致（7 组）',
  samples.every((bytes) => bytesToBase64(bytes) === Buffer.from(bytes).toString('base64')),
)
check(
  'E arrayBufferToBase64 走同一通道',
  arrayBufferToBase64(samples[6].buffer) === Buffer.from(samples[6]).toString('base64'),
)

// F) 展示映射
check('F formatBytes 三档', formatBytes(0) === '0 B' && formatBytes(2048) === '2.0 KB' && formatBytes(3 * 1024 * 1024) === '3.00 MB')
check('F stageLabel 两态', stageLabel('inbox') === '待归档' && stageLabel('archived') === '已归档')
check('F 候选解析按钮两态', !canStartCandidateParse(0) && canStartCandidateParse(1))

// G) 任务状态 reducer
const idle = initialModuleTaskState()
check('G 初始态是 idle 且零计数', idle.phase === 'idle' && idle.percent === 0 && idle.failures.length === 0)
check('G 上传中 / 运行中算活跃', !taskIsActive(idle) && taskIsActive({ ...idle, phase: 'running' }))

const running = reduceModuleTaskEvent(idle, 'progress', JSON.stringify({ percent: 42, stage: '解析入库（1/2）' }))
check(
  'G progress 事件进状态',
  running.phase === 'running' && running.percent === 42 && running.stage === '解析入库（1/2）',
)
check('G percent 越界被夹紧', reduceModuleTaskEvent(idle, 'progress', '{"percent": 250}').percent === 100)
check('G 非法 JSON 保持原状态', reduceModuleTaskEvent(running, 'progress', '{ oops') === running)
check('G 未知事件保持原状态', reduceModuleTaskEvent(running, 'thinking', '{"delta":"x"}') === running)

const donePayload = JSON.stringify({
  finishReason: 'stop',
  result: {
    moduleName: '绿龙模组',
    total: 3,
    ingested: 1,
    skipped: 1,
    chunkTotal: 12,
    failedTotal: 1,
    failed: {
      missing: [],
      unsupportedExt: [],
      decodeFailed: [{ file: 'a.txt', reason: '解码失败' }],
      parseFailed: [],
      emptyShell: [],
      duplicateInput: [],
      relPathConflict: [],
      sourceConflict: [],
    },
  },
})
const done = reduceModuleTaskEvent(running, 'done', donePayload)
check(
  'G done 事件落计数与摘要',
  done.phase === 'done' &&
    done.percent === 100 &&
    done.moduleName === '绿龙模组' &&
    done.ingested === 1 &&
    done.skipped === 1 &&
    done.chunkTotal === 12 &&
    done.failedTotal === 1,
)
check('G done 只列非空失败类别', done.failures.length === 1 && done.failures[0].key === 'decodeFailed')
check('G 失败明细带 file 与 reason', done.failures[0].items[0].file === 'a.txt' && done.failures[0].items[0].reason === '解码失败')
check('G 终局摘要文案', ingestSummaryText(done).includes('入库 1 篇') && ingestSummaryText(done).includes('新增知识块 12 个'))

const cancelled = reduceModuleTaskEvent({ ...running, cancelling: true }, 'done', JSON.stringify({
  finishReason: 'aborted',
  result: { ...JSON.parse(donePayload).result, pending: 2 },
}))
check('G 取消解除等待并保留已入库和待处理数',
  cancelled.phase === 'cancelled' && !cancelled.cancelling && !taskIsActive(cancelled) &&
  cancelled.ingested === 1 && cancelled.pending === 2)

const failed = reduceModuleTaskEvent(running, 'error', JSON.stringify({ errorCode: 'LLM_UPSTREAM_ERROR', message: '上游错误' }))
check(
  'G error 事件落错误态',
  failed.phase === 'error' && failed.errorCode === 'LLM_UPSTREAM_ERROR' && failed.errorMessage === '上游错误',
)
check('G 八类失败标签齐', FAILURE_LABELS.length === 8 && new Set(FAILURE_LABELS.map((row) => row.key)).size === 8)
check('G 非对象 failed 回落空清单', failureRows(null).length === 0 && failureRows({ missing: [] }).length === 0)

// H) 空态与引导
check('H 候选解析上传引导文案', PARSE_GUIDE_TEXT.includes('上传模组文件'))
check('H 模组 NPC 库空态文案', MODULE_NPC_EMPTY_TEXT.includes('暂无已装配'))
check('H 预设库只读说明', PRESET_READONLY_TEXT.includes('只读'))

// I) 静态红线：四区块 / 上传入口 / 占位不假装
const prepare = readPrepareSources()
for (const title of ['模组文件', '模组 NPC 库', '候选解析区', '预设 NPC 库']) {
  check(`I 区块标题就位（${title}）`, prepare.text.includes(title))
}
check(
  'I 四区块各占一个组件文件',
  ['module-files-section.tsx', 'module-npc-section.tsx', 'candidate-parse-section.tsx', 'preset-library-section.tsx'].every(
    (name) => prepare.names.includes(name),
  ),
)

const filesSection = readSource('pages/prepare/module-files-section.tsx')
check('I 上传按钮与 accept 白名单', filesSection.includes('上传模组') && filesSection.includes('accept={UPLOAD_ACCEPT_ATTR}'))
check('I 文件卡片展示 stage 徽标', filesSection.includes('stageLabel(') && filesSection.includes('所属模组'))
check('I 上传进度区已接入', filesSection.includes('ModuleUploadProgress'))

const progress = readSource('pages/prepare/module-upload-progress.tsx')
check(
  'I 任务进度区消费 SSE 状态（percent / stage / 终局）',
  progress.includes('task.percent') && progress.includes('role="progressbar"') && progress.includes('task.failures'),
)
check('I 无候选任务时不显示占位进度', progress.includes("candidateTask.phase === 'idle' ? null"))

const npcSection = readSource('pages/prepare/module-npc-section.tsx')
check('I 模组 NPC 库空态文案接线', npcSection.includes('MODULE_NPC_EMPTY_TEXT'))

const candidateSection = readSource('pages/prepare/candidate-parse-section.tsx')
check(
  'I 候选解析按钮禁用逻辑和上传引导',
  candidateSection.includes('disabled={!ready}') &&
    candidateSection.includes('canStartCandidateParse') &&
    candidateSection.includes('PARSE_GUIDE_TEXT'),
)
check(
  'I 候选解析区 ⛔ 不发起任何请求',
  !/apiRequest\(/.test(candidateSection) && !/fetch\(/.test(candidateSection),
)

check('I 候选装配下拉使用共享分组过滤', candidateSection.includes('visiblePresetGroups(') && candidateSection.includes('groups={presetGroups}'))

const presetSection = readSource('pages/prepare/preset-library-section.tsx')
check(
  'I 预设库使用侧只读（无上传 / 删除入口）',
  !presetSection.includes('上传立绘') &&
    !presetSection.includes('上传新预设人物') &&
    !presetSection.includes('Trash2') &&
    !presetSection.includes('deleteCharacter'),
)
check('I 备团页使用共享预设立绘组件', presetSection.includes('<PresetPortrait'))
check('I 预设消费 ⛔ 不接 epoch', !/epoch/.test(presetSection))

const prepareStore = readSource('stores/prepare.ts')
const prepareCore = readSource('stores/prepare-core.ts')
check('I prepare store 接 ensureProfile + epoch', prepareStore.includes('ensureProfile') && prepareStore.includes('epoch'))
check('I prepare store SSE 消费三事件', prepareStore.includes('connectSse') && prepareStore.includes("events: ['progress', 'done', 'error']"))
check('I prepare store 仅走类型化 client', prepareStore.includes("from '@/api/client'") && !/fetch\(/.test(prepareStore))
check('I prepare 页与组件 ⛔ 不直连 fetch', !/fetch\(/.test(prepare.text))
check('I prepare 页与组件 ⛔ 不假进度（无定时器）', !/setInterval|setTimeout/.test(prepare.text))
check('I store/core 零 localStorage', !/localStorage|indexedDB|sessionStorage/i.test(prepareStore + prepareCore))
check('I core ⛔ 不引 @/ 别名', !prepareCore.includes('@/'))
check(
  'I 备团页 ⛔ 不打包二进制占位图',
  !prepare.names.some((name) => /\.(png|jpe?g|webp|gif|svg|bmp)$/i.test(name)),
)

// J) D6R1 记忆点任务与确认 UI（纯计算 + 静态接线）
for (const code of ['CANDIDATES_NOT_CONFIRMED', 'MEMORY_POINTS_INVALID']) {
  check('J 错误码表 ' + code, typeof API_ERROR_CODES[code] === 'string')
  check('J 后端错误映射 ' + code, mapBackendErrorCode(code) === code)
  check('J 错误码不可重试 ' + code, !new ApiError({ code }).retryable)
}
const memoryInitial = initialMemoryPointTaskState()
check('J 第三槽初始化独立', memoryInitial.phase === 'idle' && memoryInitial.characterCount === 0 && memoryInitial.failedCount === 0 && !memoryInitial.truncated)
const memoryRunning = reduceMemoryPointTaskEvent(memoryInitial, 'progress', '{"percent":50,"stage":"角色 1/2"}')
check('J 第三槽进度及角色阶段', memoryRunning.phase === 'running' && memoryRunning.percent === 50 && memoryRunning.stage === '角色 1/2')
check('J 第三槽进度单调', reduceMemoryPointTaskEvent(memoryRunning, 'progress', '{"percent":5}').percent === 50)
const memoryDone = reduceMemoryPointTaskEvent(memoryRunning, 'done', '{"finishReason":"stop","result":{"itemCount":3,"characterCount":2,"failedCount":1,"truncated":true}}')
check('J 第三槽 done 计数', memoryDone.phase === 'done' && memoryDone.itemCount === 3 && memoryDone.characterCount === 2 && memoryDone.failedCount === 1 && memoryDone.truncated)
check('J 第三槽 done 文案', memoryDone.stage === '记忆点生成完成' && memoryDone.percent === 100)
check('J 第三槽取消', reduceMemoryPointTaskEvent(memoryRunning, 'done', '{"finishReason":"aborted"}').phase === 'idle')
check('J 第三槽错误', reduceMemoryPointTaskEvent(memoryRunning, 'error', '{"errorCode":"LLM_NETWORK_ERROR","message":"失败"}').errorCode === 'LLM_NETWORK_ERROR')
check('J 非法事件不改变状态', reduceMemoryPointTaskEvent(memoryRunning, 'progress', 'invalid') === memoryRunning)
check('J 未确认禁止生成', !memoryPointsCanGenerate(false, ['a'], ['a'], []))
check('J 未选择禁止生成', !memoryPointsCanGenerate(true, [], [], []))
check('J 仅 0 号禁止生成', !memoryPointsCanGenerate(true, ['npc-zero'], ['npc-zero'], []))
check('J 本地删除后需确认', !memoryPointsCanGenerate(true, ['a'], ['a'], ['b']))
check('J 本地选择改变需确认', !memoryPointsCanGenerate(true, ['a'], ['b'], []))
check('J 确认的普通目标可生成', memoryPointsCanGenerate(true, ['a', 'b'], ['a', 'b'], []))
for (const action of ['generateMemoryPoints', 'subscribeMemoryPointTask', 'cancelMemoryPointTask', 'removePoint', 'confirmMemoryPoints', 'refreshMemoryPoints']) {
  check('J store action ' + action, prepareStore.includes(action + ':'))
}
check('J 第三任务槽及连接', prepareStore.includes('memoryPointTask: MemoryPointTaskState') && prepareStore.includes('memoryPointConnection'))
check('J 第三槽 epoch 重置重取', prepareStore.includes('closeMemoryPointConnection()') && prepareStore.includes('void get().refreshMemoryPoints()'))
check('J 第三槽 SSE reducer', prepareStore.includes('reduceMemoryPointTaskEvent(get().memoryPointTask, event, data)'))
check('J 记忆点三端点接线', prepareStore.includes("'/api/modules/memory-points'") && prepareStore.includes("'/api/modules/memory-points/generate'"))
check('J 删除 id 暂存', prepareStore.includes('removedPointIds: [...state.removedPointIds, id]'))
check('J 定稿 PUT 接线', prepareStore.includes('removedPointIds: state.removedPointIds, confirmed: true'))
check('J 生成阶段实时进度', candidateSection.includes('memoryPointTask.stage') && candidateSection.includes('memoryPointTask.percent'))
check('J 可取消生成', candidateSection.includes('cancelMemoryPointTask()'))
check('J 候选分页上下页', candidateSection.includes('上一页') && candidateSection.includes('下一页') && candidateSection.includes('String(pageIndex + 1)') && candidateSection.includes('String(pageCount)'))
check('J 候选卡片仅显示人物摘要，不展开来源副文本', candidateSection.includes('item.summary') && !candidateSection.includes('label="候选原文出处"'))
check('J 记忆点内容及逐字出处', candidateSection.includes('point.text') && candidateSection.includes('point.sourceQuote'))
check('J 原文出处语义标记', candidateSection.includes('<blockquote aria-label={label}') && candidateSection.includes('label="记忆点原文出处"'))
check('J 出处同时显示文件和页段', ['source.file', 'source.page', 'source.paragraph', 'point.source'].every((field) => candidateSection.includes(field)))
check('J 逐行删除记忆点', candidateSection.includes('removePoint(point.id)'))
check('J 确认定稿与时间', candidateSection.includes('确认定稿') && candidateSection.includes('confirmMemoryPoints()') && candidateSection.includes('memoryState.confirmedAt'))
check('J 失败角色和整体重试', candidateSection.includes('failedCharacters.map') && candidateSection.includes('重新生成全部记忆点') && candidateSection.includes('整体覆盖'))
check('J 自动模式空结果可按角色重新生成', candidateSection.includes('!pinned && (manualMemory || points.length === 0)') &&
  candidateSection.includes('generateMemoryPoints(candidates.moduleName, item.id)'))
check('J 完成步骤随状态推进', candidateSection.includes('memoryState?.confirmed ? 3'))
check('J 去除第二轮禁用占位', !candidateSection.includes('D6R1 实装'))
check('J 候选区直接链接记忆点设置', candidateSection.includes('to="/settings"') && candidateSection.includes('在设置中选择记忆点处理方式'))

const failedCount = checks.filter((ok) => !ok).length
console.log(
  `[smoke-prepare] 断言 ${checks.length} 条，通过 ${checks.length - failedCount} 条，失败 ${failedCount} 条`,
)
process.exitCode = failedCount === 0 ? 0 : 1
setTimeout(() => {
  process.exit(process.exitCode ?? 0)
}, 500)
