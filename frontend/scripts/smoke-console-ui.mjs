#!/usr/bin/env node
/**
 * D4R3 总控台 UI / 档案选择器纯计算冒烟——零服务器、零网络、零真实 Key。
 *
 * 直接加载 React 无关核心：
 *   - stores/profiles-core.ts：删除解锁、PROFILE_REQUIRED 识别
 *   - stores/console-core.ts：session 映射、intent 分支、SSE reducer、红告警码集合
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  canUnlockDelete,
  isProfileRequiredError,
  profileBackupHint,
  recentProfileNames,
} from '../src/stores/profiles-core.ts'
import {
  RED_ALERT_CODES,
  displayMessageText,
  initialStreamState,
  isRedAlertCode,
  normalizeSessionMessages,
  reduceStreamEvent,
  resolveIntentRender,
  streamStateToMessage,
} from '../src/stores/console-core.ts'
import { ApiError } from '../src/api/client/errors.ts'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const SRC_ROOT = path.resolve(HERE, '..', 'src')
const checks = []

function check(name, ok, detail = '') {
  checks.push(ok)
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${name}${detail === '' ? '' : ` — ${detail}`}`)
}

// A) 删除确认解锁条件
check('A 删除解锁：输入完全一致才 true', canUnlockDelete('龙后的宝山', '龙后的宝山') === true)
check('A 删除不解锁：大小写差异', canUnlockDelete('longhou', 'Longhou') === false)
check('A 删除不解锁：首尾空格差异', canUnlockDelete(' 档案 ', '档案') === false)
check('A 备份提示含完整 save 路径', profileBackupHint('档案A') === 'save\\档案A\\')

const profiles = ['A', 'B', 'C', 'D', 'E', 'F', 'G'].map((name) => ({ name, isActive: name === 'A' }))
check('A 旧档案初次载入时优先当前档案，按创建时间补足五个',
  recentProfileNames(profiles, []).join(',') === 'A,G,F,E,D')
check('A 创建或切换档案后移到首项，去重并排除已删除档案',
  recentProfileNames(profiles, ['已删除', 'F', 'G', 'F'], 'B').join(',') === 'B,F,G,E,D')

// B) 历史恢复映射
const restored = normalizeSessionMessages([
  {
    role: 'user',
    content: '火球术射程？',
    references: [],
    placeholder: false,
    aborted: false,
    timestamp: 't1',
  },
  {
    role: 'assistant',
    content: '150 尺',
    thinking: '先查火球术',
    references: [{ docId: 'd1', titlePath: '玩家手册 > 火球术', score: 0.9, scope: 'global' }],
    intent: 'dictionary',
    placeholder: false,
    aborted: false,
    timestamp: 't2',
  },
  { role: 'system', content: '应丢弃' },
  null,
])
check('B session 恢复：过滤非法 role，保留两条', restored.length === 2)
check('B session 恢复：thinking / references / intent 一并还原', restored[1].thinking === '先查火球术' && restored[1].references.length === 1 && restored[1].intent === 'dictionary')

// C) intent 渲染分支
check(
  'C dictionary + references → 知识库依据区',
  resolveIntentRender(restored[1]).kind === 'references',
)
check(
  'C dictionary + 空 references → 隐藏依据区（列举型回答）',
  resolveIntentRender({ ...restored[1], references: [] }).kind === 'none',
)
check(
  'C fallback → 不显示依据区',
  resolveIntentRender({ ...restored[1], intent: 'fallback', references: [] }).kind === 'none',
)
const placeholder = normalizeSessionMessages([
  {
    role: 'assistant',
    content: '',
    references: [],
    intent: 'audio',
    placeholder: true,
    message: '音频检索模块尚未开放。',
    aborted: false,
  },
])[0]
check(
  'C audio/npc/combat placeholder → 普通提示气泡',
  resolveIntentRender(placeholder).kind === 'placeholder' && displayMessageText(placeholder) === '音频检索模块尚未开放。',
)

// D) SSE reducer：thinking → token → done
let stream = initialStreamState()
stream = reduceStreamEvent(stream, 'thinking', JSON.stringify({ delta: '思考一' }))
stream = reduceStreamEvent(stream, 'thinking', JSON.stringify({ delta: '思考二' }))
stream = reduceStreamEvent(stream, 'token', JSON.stringify({ delta: '回答' }))
stream = reduceStreamEvent(
  stream,
  'done',
  JSON.stringify({
    finishReason: 'stop',
    result: {
      intent: 'dictionary',
      references: [{ docId: 'd1', titlePath: '来源', score: 0.5, scope: 'global' }],
    },
  }),
)
check('D SSE：thinking/token 增量累积', stream.thinking === '思考一思考二' && stream.content === '回答')
check('D SSE：done.result 投影 intent/references', stream.phase === 'done' && stream.intent === 'dictionary' && stream.references.length === 1)
check('D SSE：done 可转历史气泡', streamStateToMessage(stream).references.length === 1)

// E) 错误分支 / 红告警集合
let errorState = reduceStreamEvent(initialStreamState(), 'error', JSON.stringify({ errorCode: 'LLM_INVALID_KEY', message: 'Key 无效' }))
check('E SSE error：保留明确错误码文案', errorState.phase === 'error' && errorState.errorCode === 'LLM_INVALID_KEY')
check(
  'E 配置问题交给统一引导，旧红告警只处理网络不可达',
  RED_ALERT_CODES.size === 1 && isRedAlertCode('LLM_NETWORK_ERROR') && !isRedAlertCode('LLM_NOT_CONFIGURED') && !isRedAlertCode('LLM_INVALID_KEY'),
)

// F) 409 PROFILE_REQUIRED 一等码识别（幕间包 E：不再靠 detail 嗅探）
const required = new ApiError({ code: 'PROFILE_REQUIRED', httpStatus: 409, detail: 'PROFILE_REQUIRED', message: '无档案' })
check('F PROFILE_REQUIRED 可由一等码识别', isProfileRequiredError(required))
const sniffed = new ApiError({ code: 'HTTP_ERROR', httpStatus: 409, detail: 'PROFILE_REQUIRED', message: '无档案' })
check('F 旧 detail 嗅探形态不再被识别', !isProfileRequiredError(sniffed))

// G) 静态红线：固定红告警文案与单入口路径
const consoleStore = fs.readFileSync(path.join(SRC_ROOT, 'stores/console.ts'), 'utf8')
const topBar = fs.readFileSync(path.join(SRC_ROOT, 'components/layout/app-top-bar.tsx'), 'utf8')
check(
  'G 红告警文案固定为 PRD #30 定案原句',
  consoleStore.includes('API配置不可用，请前往仓库管理页面检查'),
)
check(
  'G SSE 单入口：POST /api/console/chat + /api/tasks/{id}/events',
  consoleStore.includes("apiRequest('post', '/api/console/chat'") &&
    consoleStore.includes('/api/tasks/${created.taskId}/events'),
)
check('G 左上角 AppTopBar 已挂档案选择器', /<ProfileSelector\b/.test(topBar))

const panel = fs.readFileSync(path.join(SRC_ROOT, 'components/console/console-panel.tsx'), 'utf8')
check('H 共享语音 hook', panel.includes("from '@/hooks/use-voice-input'") && panel.includes('useVoiceInput({'))
check('H console 目标', panel.includes("target: { kind: 'console' }"))
const voiceCallback = panel.match(/onText: \(text\) => ([^\n]+)/)?.[1] ?? ''
check('H #25 仅落框不自动发送', voiceCallback.trim() === 'setQuery(text),')
check('H 输入框稳定锚点', panel.includes('data-testid="console-query"') && panel.includes('aria-label="总控台输入"'))
check('H 麦克风按钮可访问锚点', panel.includes('data-testid="console-mic"') && panel.includes("aria-pressed={voice.phase === 'recording'}"))
check('H 收音/转写状态可访问锚点', panel.includes('data-testid="console-voice-status"') && panel.includes('aria-live="polite"') && panel.includes('voice.seconds'))
check('H 语音 busy 防文字发送与可取消', panel.includes("text === '' || blocked || streaming || deleting || voice.busy") && panel.includes('data-testid="console-voice-cancel"'))
check('H 档案切换使旧语音失效', panel.includes('scope: profileEpoch') && panel.includes('useProfilesStore((state) => state.epoch)'))

const failed = checks.filter((ok) => !ok).length
console.log(`[smoke-console-ui] 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`)
process.exitCode = failed === 0 ? 0 : 1
setTimeout(() => {
  process.exit(process.exitCode ?? 0)
}, 500)

const { submitOnEnter } = await import('../src/lib/submit-on-enter.ts')
const enterEvent = (props = {}) => {
  let prevented = 0, submitted = 0
  const event = { key: 'Enter', shiftKey: false, repeat: false, keyCode: 13, nativeEvent: { isComposing: false },
    preventDefault: () => { prevented += 1 }, ...props }
  submitOnEnter(event, () => { submitted += 1 })
  return prevented + ':' + submitted
}
if (enterEvent() !== '1:1' || enterEvent({ shiftKey: true }) !== '0:0' ||
    enterEvent({ repeat: true }) !== '1:0' || enterEvent({ keyCode: 229 }) !== '0:0' ||
    enterEvent({ nativeEvent: { isComposing: true } }) !== '0:0') {
  throw new Error('Enter / Shift+Enter / 键盘重复 / IME 分支错误')
}
console.log('[smoke-console-ui] Enter/Shift+Enter、键盘重复、IME 通过')
