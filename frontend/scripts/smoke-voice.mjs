#!/usr/bin/env node
/** D9R3：执行共用语音控制器，假设备/假时钟/假 HTTP，零服务零网络。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import ts from 'typescript'
import { apiRequest } from '../src/api/client/http.ts'
import { toApiError } from '../src/api/client/errors.ts'
const source = fs.readFileSync(new URL('../src/hooks/use-voice-input.ts', import.meta.url), 'utf8')
const js = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText
const transcriptJs = ts.transpileModule(fs.readFileSync(new URL('../src/lib/voice-transcript.ts', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText.replace(/\bexport /g, '')
const { VoiceTranscript, pcmRange } = new Function(transcriptJs + '\nreturn { VoiceTranscript, pcmRange }')()
const { createVoiceInput, MAX_RECORDING_MS } = new Function('apiRequest', 'toApiError', 'pcmSupported', 'startPcmCapture', 'wavBase64', 'VOICE_SAMPLE_RATE', 'VoiceTranscript', 'pcmRange',
  js.replace(/^import .*$/gm, '').replace(/\bexport /g, '') + '\nreturn { createVoiceInput, MAX_RECORDING_MS }')(apiRequest, toApiError, () => false, undefined, undefined, 16000, VoiceTranscript, pcmRange)
let count = 0
function check(name, condition) { assert.ok(condition, name); count++; console.log('[PASS] ' + name) }
const flush = async () => { for (let n = 0; n < 25; n++) await new Promise((resolve) => setImmediate(resolve)) }
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no }); return { promise, resolve, reject } }
function fixture(options = {}) {
  const target = options.target ?? { kind: 'console' }
  const calls = [], states = [], texts = [], timers = new Map()
  let now = 0, timerId = 0, stops = 0, recorder
  let status = { holder: target, revision: 1 }
  const stream = { getTracks: () => [{ stop: () => { stops++ } }] }
  const deps = {
    supportedMime: () => options.unsupported ? '' : 'audio/webm;codecs=opus',
    getStream: async () => { calls.push('getUserMedia'); if (options.device) return options.device(); return stream },
    recorder: (_stream, mime) => {
      calls.push(['recorder', mime])
      recorder = { state: 'inactive', start() { this.state = 'recording' }, stop() {
        this.state = 'inactive'
        queueMicrotask(() => { this.ondataavailable?.({ data: new Blob([options.audio ?? 'audio']) }); this.onstop?.() })
      } }
      return recorder
    },
    request: async (method, path, opts) => {
      calls.push([method, path, opts])
      if (options.request) return options.request(method, path, opts)
      if (path.endsWith('/acquire')) {
        if (options.acquire) return options.acquire.promise
        return { ...status, evicted: null }
      }
      if (path.endsWith('/release')) return { holder: null, revision: status.revision + 1 }
      if (path.endsWith('/status')) { if (options.pollError) throw new Error('offline'); return status }
      if (path.endsWith('/transcribe')) {
        if (options.asr) return options.asr.promise
        return { text: options.text ?? '  冒险者你好  ', language: 'zh' }
      }
      throw new Error('unexpected request')
    },
    now: () => now,
    later: (fn, ms) => { const id = ++timerId; timers.set(id, { fn, at: now + ms }); return id },
    clear: (id) => timers.delete(id),
  }
  const input = createVoiceInput(target, async (text) => { texts.push(text); if (options.onText) await options.onText(text) }, (s) => states.push(s), deps)
  return { input, calls, states, texts, timers, stream,
    get stopped() { return stops }, get recorder() { return recorder }, get state() { return states.at(-1) },
    get releaseCount() { return calls.filter((c) => c[1] === '/api/mic/release').length },
    get asrCount() { return calls.filter((c) => c[1] === '/api/asr/transcribe').length },
    status: (value) => { status = value },
    advance: async (ms) => {
      const end = now + ms
      while (true) {
        const next = [...timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0]
        if (!next) break
        now = next[1].at; timers.delete(next[0]); next[1].fn(); await flush()
      }
      now = end; await flush()
    },
  }
}
const a = fixture()
await a.input.start()
check('acquire 成功先于设备授权', a.calls[0][1] === '/api/mic/acquire' && a.calls[1] === 'getUserMedia')
check('录音格式优先 Opus', a.calls.find((c) => c[0] === 'recorder')[1] === 'audio/webm;codecs=opus')
check('收音态与计时初态', a.state.phase === 'recording' && a.state.seconds === 0)
await a.advance(2000)
check('递归轮询与秒数更新', a.state.seconds === 2 && a.calls.filter((c) => c[1] === '/api/mic/status').length === 3)
a.input.toggle(); a.input.toggle(); await a.input.start()
check('停止立即 busy 且防重入', a.state.phase === 'transcribing' && a.calls.filter((c) => c[1] === '/api/mic/acquire').length === 1)
await flush()
check('停止立即停轨', a.stopped > 0)
check('整段 base64 与 webm 契约', a.calls.some((c) => c[1] === '/api/asr/transcribe' && c[2].body.audioBase64 === btoa('audio') && c[2].body.mimeType === 'audio/webm'))
check('转写文本 trim 后仅回调一次', a.texts.join() === '冒险者你好')
check('完成释放并清所有定时器', a.releaseCount === 1 && a.timers.size === 0 && a.state.phase === 'idle')
const unsupported = fixture({ unsupported: true }); await unsupported.input.start()
check('无录音 API 提示且无锁请求', unsupported.calls.length === 0 && unsupported.state.message.includes('打字'))
for (const name of ['NotAllowedError', 'NotFoundError', 'NotReadableError']) {
  const f = fixture({ device: async () => { throw new DOMException('设备不可用', name) } }); await f.input.start()
  check(name + ' 失败提示与 release', f.state.phase === 'idle' && f.releaseCount === 1 && f.state.message.includes('打字') && f.timers.size === 0)
}
const badAcquire = deferred(); badAcquire.reject(new Error('acquire failed'))
const ba = fixture({ acquire: badAcquire }); await ba.input.start()
check('acquire 失败不收音', !ba.calls.includes('getUserMedia') && ba.state.phase === 'idle')
const close = fixture(); await close.input.start(); await close.input.close(); await flush()
check('关闭停止设备且丢弃片段', close.stopped > 0 && close.releaseCount === 1 && close.asrCount === 0 && close.texts.length === 0)
const unmount = fixture(); await unmount.input.start(); unmount.input.dispose(); await flush()
check('卸载停轨释放且不回调', unmount.stopped > 0 && unmount.releaseCount === 1 && unmount.texts.length === 0 && unmount.timers.size === 0)
const acq = deferred(), late = fixture({ acquire: acq }); const starting = late.input.start(); late.input.dispose()
acq.resolve({ holder: { kind: 'console' }, revision: 1, evicted: null }); await starting; await flush()
check('迟到 acquire 补 release 且无设备访问', late.releaseCount === 1 && !late.calls.includes('getUserMedia'))
const device = deferred(), ld = fixture({ device: () => device.promise }); const pending = ld.input.start(); await flush(); await ld.input.close(); device.resolve(ld.stream); await pending
check('迟到 getUserMedia 停轨无 recorder', ld.stopped > 0 && !ld.recorder && ld.releaseCount === 1)
for (const holder of [{ kind: 'npc', npcId: 'other' }, null]) {
  const f = fixture(); await f.input.start(); f.status({ holder, revision: 2 }); await f.advance(1000)
  check('被抢占或空 holder 自动停轨', f.stopped > 0 && f.state.message === '麦克风已被其他窗口接管' && f.releaseCount === 1 && f.asrCount === 0)
}
const reset = fixture(); await reset.input.start(); reset.status({ holder: null, revision: 0 }); await reset.advance(1000)
check('重启 revision=0 停止并提示重新开启', reset.stopped > 0 && reset.state.message.includes('服务已重启'))
reset.status({ holder: { kind: 'console' }, revision: 1 }); await reset.input.start()
check('重启后按当前 UI 可重新获取', reset.state.phase === 'recording'); await reset.input.close()
const changed = fixture(); await changed.input.start(); changed.status({ holder: { kind: 'console' }, revision: 3 }); await changed.advance(1000)
check('同身份但 revision 变化也失效', changed.stopped > 0 && changed.state.phase === 'idle')
const pe = fixture({ pollError: true }); await pe.input.start()
check('首轮状态确认失败停止并释放', pe.stopped > 0 && pe.releaseCount === 1 && pe.state.phase === 'idle')
const asr = deferred(), flight = fixture({ asr }); await flight.input.start(); flight.input.stop(); await flush()
flight.status({ holder: { kind: 'npc', npcId: 'B' }, revision: 2 }); await flight.advance(1000)
asr.resolve({ text: '迟到文字' }); await flush()
check('在飞转写被抢占：迟到文本丢弃', flight.texts.length === 0 && flight.releaseCount === 1 && flight.state.message.includes('接管'))
const ua = deferred(), uf = fixture({ asr: ua }); await uf.input.start(); uf.input.stop(); await flush(); uf.input.dispose(); ua.resolve({ text: '迟到' }); await flush()
check('转写中卸载：结果丢弃并释放', uf.texts.length === 0 && uf.releaseCount === 1)
const empty = fixture({ text: ' \n ' }); await empty.input.start(); empty.input.stop(); await flush()
check('纯空白转写不发送且正常释放', empty.texts.length === 0 && empty.releaseCount === 1 && empty.state.message.includes('未识别'))
const silence = fixture({ audio: '' }); await silence.input.start(); silence.input.stop(); await flush()
check('零字节片段提示且不请求转写', silence.asrCount === 0 && silence.releaseCount === 1 && silence.state.message.includes('未录到'))
const large = fixture({ audio: new Uint8Array(7_500_001) }); await large.input.start(); large.input.stop(); await flush()
check('过大片段本地拒绝并释放', large.asrCount === 0 && large.releaseCount === 1 && large.state.message.includes('过大'))
const limitAsr = deferred(), limit = fixture({ asr: limitAsr }); await limit.input.start(); await limit.advance(MAX_RECORDING_MS)
check('55 秒自动停止并明确上限提示', limit.state.phase === 'transcribing' && limit.state.message.includes('55 秒') && limit.stopped > 0 && limit.asrCount === 1)
limit.input.toggle(); await flush(); check('转写中点击忽略不重入', limit.asrCount === 1)
limitAsr.resolve({ text: '限时片段' }); await flush(); check('限时片段正常转写收尾', limit.texts[0] === '限时片段' && limit.releaseCount === 1)
const npc = fixture({ target: { kind: 'npc', npcId: 'npc-A' } }); await npc.input.start(); npc.input.stop(); await flush()
check('NPC acquire/release 始终绑定原 npcId', npc.calls.filter((c) => ['/api/mic/acquire','/api/mic/release'].includes(c[1])).every((c) => c[2].body.npcId === 'npc-A'))
check('NPC 回调收到显式文本', npc.texts[0] === '冒险者你好')
const re = fixture(); await re.input.start(); re.recorder.onerror(); await flush()
check('MediaRecorder 错误清理', re.stopped > 0 && re.releaseCount === 1 && re.asrCount === 0 && re.state.message.includes('设备'))
const callbackError = fixture({ onText: async () => { throw new Error('文字过长') } }); await callbackError.input.start(); callbackError.input.stop(); await flush()
check('接收端错误也释放并提示', callbackError.releaseCount === 1 && callbackError.state.message.includes('文字过长'))
const originalFetch = globalThis.fetch
try {
  for (const [status, errorCode] of [[422, 'ASR_INVALID'], [500, 'ASR_TRANSCRIBE_FAILED'], [500, 'ASR_MODEL_NOT_FOUND']]) {
    globalThis.fetch = async () => new Response(JSON.stringify({ errorCode, message: '本地转写不可用' }), { status })
    const f = fixture({ request: async (_method, path, opts) => {
      if (path.endsWith('/acquire')) return { holder: { kind: 'console' }, revision: 1 }
      if (path.endsWith('/status')) return { holder: { kind: 'console' }, revision: 1 }
      if (path.endsWith('/release')) return { holder: null, revision: 2 }
      return apiRequest('post', '/api/asr/transcribe', opts)
    } })
    await f.input.start(); f.input.stop(); await flush()
    check('HTTP ' + status + '/' + errorCode + ' 提示不崩且释放', f.state.phase === 'idle' && f.releaseCount === 1 && f.state.message.includes('本地转写不可用') && f.texts.length === 0)
  }
} finally { globalThis.fetch = originalFetch }
const makeBrowserDepsRaw = new Function('apiRequest', 'toApiError', 'navigator', 'MediaRecorder', 'pcmSupported', 'startPcmCapture',
  js.replace(/^import .*$/gm, '').replace(/\bexport /g, '') + '\nreturn browserDeps')
const makeBrowserDeps = (...args) => makeBrowserDepsRaw(...args, () => false, undefined)
const available = { mediaDevices: { getUserMedia() {} } }
check('原生 MIME 回退 webm', makeBrowserDeps(apiRequest, toApiError, available, { isTypeSupported: (mime) => mime === 'audio/webm' }).supportedMime() === 'audio/webm')
check('原生 MIME 优先 Opus', makeBrowserDeps(apiRequest, toApiError, available, { isTypeSupported: () => true }).supportedMime() === 'audio/webm;codecs=opus')
check('无支持 MIME 不收音', makeBrowserDeps(apiRequest, toApiError, available, { isTypeSupported: () => false }).supportedMime() === '')
check('无 getUserMedia 不收音', makeBrowserDeps(apiRequest, toApiError, {}, { isTypeSupported: () => true }).supportedMime() === '')
const pollOptions = {}, pollFailure = fixture(pollOptions); await pollFailure.input.start(); pollOptions.pollError = true; await pollFailure.advance(1000)
check('录音中 status 故障立即停轨释放', pollFailure.stopped > 0 && pollFailure.releaseCount === 1 && pollFailure.state.message.includes('无法确认'))
const releaseGate = deferred(), releasePending = fixture({ request: async (_m, path) => {
  if (path.endsWith('/acquire')) return { holder: {kind: 'console'}, revision: 1 }
  if (path.endsWith('/status')) return { holder: {kind: 'console'}, revision: 1 }
  if (path.endsWith('/release')) return releaseGate.promise
} }); await releasePending.input.start(); const releasing = releasePending.input.close(); await releasePending.input.start()
check('旧 release 在飞期间禁止同目标重开', releasePending.calls.filter((c) => c[1] === '/api/mic/acquire').length === 1)
releaseGate.resolve({holder: null, revision: 2}); await releasing; await releasePending.input.start()
check('release 完成后允许重新收音', releasePending.state.phase === 'recording'); await releasePending.input.close()
const acqGate = deferred(), acquiring = fixture({ acquire: acqGate }); const ap = acquiring.input.start(); await acquiring.input.close(); await acquiring.input.start()
check('迟到 acquire 尚未返回时禁止重开', acquiring.calls.filter((c) => c[1] === '/api/mic/acquire').length === 1)
acqGate.resolve({ holder: {kind: 'console'}, revision: 1 }); await ap; await flush()
check('关闭后迟到授权释放且不复活', acquiring.releaseCount === 1 && !acquiring.calls.includes('getUserMedia'))
const finalAsr = deferred(), finalVerify = fixture({ asr: finalAsr }); await finalVerify.input.start(); finalVerify.input.stop(); await flush()
finalVerify.status({ holder: { kind: 'npc', npcId: 'new' }, revision: 2 }); finalAsr.resolve({text: '不能发送'}); await flush()
check('轮询间隔内抢占由交付前校验拦截', finalVerify.texts.length === 0 && finalVerify.releaseCount === 1)
const failedRelease = fixture({ request: async (_m, path) => {
  if (path.endsWith('/acquire') || path.endsWith('/status')) return {holder: {kind: 'console'}, revision: 1}
  if (path.endsWith('/release')) throw new Error('network down')
} }); await failedRelease.input.start(); await failedRelease.input.close()
check('release 失败提示且 UI 回空闲', failedRelease.state.phase === 'idle' && failedRelease.state.message.includes('释放失败'))

const endedAsr = deferred(), ended = fixture({ asr: endedAsr }); await ended.input.start(); ended.recorder.stop(); await flush()
check('设备自然结束也进入转写 busy', ended.state.phase === 'transcribing' && ended.stopped > 0 && ended.asrCount === 1)
ended.input.toggle(); endedAsr.resolve({text: '自然结束'}); await flush()
check('自然结束片段只交付一次并释放', ended.texts.length === 1 && ended.releaseCount === 1)
const oldAcquire = deferred(), old = fixture({ acquire: oldAcquire }); const oldStart = old.input.start(); old.input.dispose()
const replacement = fixture(); const newStart = replacement.input.start(); await flush()
check('组件重建等待旧同目标授权清理', replacement.calls.length === 0 && replacement.state.phase === 'acquiring')
oldAcquire.resolve({holder: {kind: 'console'}, revision: 1}); await oldStart; await newStart
check('旧同目标 release 完成才允许新组件 acquire', old.releaseCount === 1 && replacement.state.phase === 'recording'); await replacement.input.close()
const sending = deferred(); let ownBusy
ownBusy = fixture({ onText: async () => { ownBusy.input.disable(); await sending.promise } })
await ownBusy.input.start(); ownBusy.input.stop(); await flush()
check('ASR 完成后先 release 再等待 NPC 对话创建', ownBusy.releaseCount === 1 && ownBusy.state.phase === 'transcribing')
check('NPC 自身 busy 不取消已交付文字', ownBusy.texts.length === 1 && !ownBusy.state.message.includes('关闭'))
sending.resolve(); await flush()
check('NPC 回调完成收尾保留成功提示', ownBusy.state.phase === 'idle' && ownBusy.state.message === '转写完成。')
check('仅轮询无新增 SSE/tasks 接线', !source.includes('connectSse') && !source.includes('/api/tasks') && !source.includes('EventSource'))
check('hook 回调注入两面板消费差异', source.includes('callback.current(text)') && source.includes('onText: (text: string)'))
console.log(`[smoke-voice] 断言 ${count} 条，通过 ${count} 条，失败 0 条`)