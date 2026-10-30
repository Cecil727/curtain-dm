#!/usr/bin/env node
/** 执行真实 worklet/编码器/控制器：覆盖滚动输出、背压、尾音与取消边界。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import ts from 'typescript'
import { apiRequest } from '../src/api/client/http.ts'
import { toApiError } from '../src/api/client/errors.ts'

const compile = (path) => ts.transpileModule(fs.readFileSync(new URL(path, import.meta.url), 'utf8'), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
}).outputText.replace(/^import .*$/gm, '').replace(/\bexport /g, '')
const { wavBase64 } = new Function('workletUrl', compile('../src/lib/voice-audio.ts') +
  '\nreturn { wavBase64, pcmSupported, startPcmCapture }')('/worklet.js')
const transcriptJs = ts.transpileModule(fs.readFileSync(new URL('../src/lib/voice-transcript.ts', import.meta.url), 'utf8'), { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText.replace(/\bexport /g, '')
const { VoiceTranscript, pcmRange } = new Function(transcriptJs + '\nreturn { VoiceTranscript, pcmRange }')()
const { createVoiceInput } = new Function('apiRequest', 'toApiError', 'pcmSupported', 'startPcmCapture', 'wavBase64', 'VOICE_SAMPLE_RATE', 'VoiceTranscript', 'pcmRange',
  compile('../src/hooks/use-voice-input.ts') + '\nreturn { createVoiceInput }')(apiRequest, toApiError, () => false, undefined, wavBase64, 16000, VoiceTranscript, pcmRange)
let count = 0
const check = (name, condition) => { assert.ok(condition, name); count++; console.log('[PASS] ' + name) }
const flush = async () => { for (let i = 0; i < 20; i++) await new Promise((resolve) => setImmediate(resolve)) }
const deferred = () => { let resolve, reject; const promise = new Promise((a, b) => { resolve = a; reject = b }); return { promise, resolve, reject } }

const bytes = Buffer.from(wavBase64([new Float32Array([-2, -0.5]), new Float32Array([0, 0.5, 2, NaN])], 6), 'base64')
check('WAV 头、长度、单声道16kHz PCM16正确', bytes.toString('ascii', 0, 4) === 'RIFF' && bytes.toString('ascii', 8, 12) === 'WAVE' &&
  bytes.length === 56 && bytes.readUInt16LE(22) === 1 && bytes.readUInt32LE(24) === 16000 && bytes.readUInt32LE(40) === 12)
check('跨块PCM次序、削波及非有限值处理', [-32768, -16384, 0, 16384, 32767, 0].every((x, i) => bytes.readInt16LE(44 + i * 2) === x))

const worklet = fs.readFileSync(new URL('../src/lib/voice-input.worklet.js', import.meta.url), 'utf8')
for (const rate of [48000, 44100, 16000]) {
  let Processor
  vm.runInNewContext(worklet, { sampleRate: rate, Float32Array,
    AudioWorkletProcessor: class { constructor() { this.messages = []; this.port = { postMessage: (data) => this.messages.push(data) } } },
    registerProcessor: (_name, value) => { Processor = value },
  })
  const p = new Processor()
  const seconds = 1.13
  const total = Math.round(rate * seconds)
  for (let i = 0; i < total; i += 128) {
    const frames = Math.min(128, total - i)
    p.process([[new Float32Array(frames).fill(0.75), new Float32Array(frames).fill(0.25)]])
  }
  p.port.onmessage({ data: 'flush' })
  const result = p.messages.filter((x) => x.type === 'samples').flatMap((x) => [...x.samples])
  check(`${rate}Hz重采样跨128帧无丢样且双声道正确混合`, Math.abs(result.length - total * 16000 / rate) <= 1 && result.every((x) => Math.abs(x - 0.5) < 1e-5))
  check(`${rate}Hz尾音先于flush确认且停止后不再收音`, p.messages.at(-1).type === 'flushed' && p.process([]) === false)
}

function fixture(options = {}) {
  let state, samples, ended, captureError, now = 0, timerId = 0, stops = 0, releases = 0
  let holder = { kind: 'console' }, revision = 1
  const timers = new Map(), requests = [], texts = []
  const deps = {
    vocabulary: options.vocabulary,
    supportedMime: () => 'audio/wav',
    getStream: async () => ({ getTracks: () => [{ stop: () => { stops++ } }] }),
    recorder: () => { throw new Error('PCM不应走MediaRecorder') },
    capture: async (_stream, onSamples, onEnded, onError) => {
      samples = onSamples; ended = onEnded; captureError = onError
      if (options.setup) await options.setup.promise
      let stopping
      return { stop: () => stopping ??= (async () => {
        if (options.tail) samples(new Float32Array(options.tail).fill(0.3))
        if (options.stop) await options.stop.promise
      })() }
    },
    request: async (_method, path, opts) => {
      if (path.endsWith('/acquire')) return { holder, revision }
      if (path.endsWith('/status')) return { holder, revision }
      if (path.endsWith('/release')) { releases++; return { holder: null, revision: revision + 1 } }
      if (path.endsWith('/transcribe')) {
        const wav = Buffer.from(opts.body.audioBase64, 'base64')
        requests.push({ samples: wav.readUInt32LE(40) / 2, mime: opts.body.mimeType, body: opts.body })
        const result = options.result ? await options.result(requests.length) : { text: `预览${requests.length}` }
        return { hasSpeech: true, speechEndMs: wav.readUInt32LE(40) / 32, ...result,
          words: result.words ?? (result.text ? [{ text: result.text, startMs: 0, endMs: wav.readUInt32LE(40) / 32 }] : []) }
      }
      throw new Error('unexpected request')
    },
    now: () => now,
    later: (fn, ms) => { const id = ++timerId; timers.set(id, { fn, at: now + ms }); return id },
    clear: (id) => timers.delete(id),
  }
  const input = createVoiceInput({ kind: 'console' }, async (text) => { texts.push(text); if (options.deliver) await options.deliver(text) }, (s) => { state = s }, deps)
  return { input, requests, texts, timers, get state() { return state }, get stops() { return stops }, get releases() { return releases },
    emit: (length) => samples(new Float32Array(length).fill(0.2)),
    end: () => ended(), fail: () => captureError(),
    evict: () => { holder = { kind: 'npc', npcId: 'other' }; revision++ },
    advance: async (ms) => {
      const end = now + ms
      for (;;) {
        const next = [...timers].filter(([, x]) => x.at <= end).sort((a, b) => a[1].at - b[1].at)[0]
        if (!next) break
        now = next[1].at; timers.delete(next[0]); next[1].fn(); await flush()
      }
      now = end; await flush()
    },
  }
}
const a = fixture()
await a.input.start(); a.emit(32000); await a.advance(2000)
check('停止之前已有预览且没有最终交付', a.state.phase === 'recording' && a.state.preview === '预览1' && a.texts.length === 0)
a.emit(32000); await a.advance(2000)
check('累积快照完整覆盖前后文、预览替换不重复追加', a.requests.map((x) => x.samples).join() === '32000,64000' && a.state.preview === '预览2' && a.requests.every((x) => x.mime === 'audio/wav'))
a.input.stop(); await flush()
check('无新增尾音复用最后结果、最终只交付一次并释放', a.requests.length === 2 && a.texts.join() === '预览2' && a.releases === 1 && a.state.phase === 'idle' && a.timers.size === 0)

const gate = deferred(), slow = fixture({ result: (n) => n === 1 ? gate.promise : { text: '最新完整文本' } })
await slow.input.start(); slow.emit(32000); await slow.advance(2000)
for (let i = 0; i < 3; i++) { slow.emit(32000); await slow.advance(2000) }
check('慢CPU只保留一个在飞请求、不排队旧快照', slow.requests.length === 1 && slow.state.phase === 'recording')
gate.resolve({ text: '旧预览' }); await flush()
check('推理空闲后直接识别最新快照', slow.requests.length === 2 && slow.requests[1].samples === 128000 && slow.state.preview === '最新完整文本')
slow.input.stop(); await flush()

const first = deferred(), tailFlush = deferred()
const tail = fixture({ tail: 1234, stop: tailFlush, result: (n) => n === 1 ? first.promise : { text: '含尾音' } })
await tail.input.start(); tail.emit(32000); await tail.advance(2000); tail.input.stop(); await flush()
first.resolve({ text: '不含尾音' }); await flush()
check('在飞预览完成仍等待采集器flush、不提前交付', tail.texts.length === 0 && tail.requests.length === 1 && tail.state.phase === 'transcribing' && tail.stops > 0)
tailFlush.resolve(); await flush()
check('最后不足2秒尾音被最终快照包含', tail.requests[1].samples === 33234 && tail.texts.join() === '含尾音' && tail.releases === 1)

for (const action of ['close', 'dispose', 'evict']) {
  const late = deferred(), f = fixture({ result: () => late.promise })
  await f.input.start(); f.emit(32000); await f.advance(2000)
  if (action === 'evict') { f.evict(); await f.advance(1000) }
  else await f.input[action]()
  late.resolve({ text: '迟到文本' }); await flush()
  check(`${action}后丢弃在飞预览与最终交付、释放一次`, f.texts.length === 0 && f.releases === 1 && f.stops > 0)
}
const heldFlush = deferred(), stolen = fixture({ stop: heldFlush })
await stolen.input.start(); stolen.emit(32000); await stolen.advance(2000); stolen.input.stop(); stolen.evict(); heldFlush.resolve(); await flush()
check('缓存结果最终交付前仍校验revision', stolen.texts.length === 0 && stolen.state.message.includes('接管'))

const natural = fixture({ tail: 100 })
await natural.input.start(); natural.emit(1000); natural.end(); await flush()
check('设备自然结束提交短于2秒的尾段且只交付一次', natural.requests.length === 1 && natural.requests[0].samples === 1100 && natural.texts.length === 1 && natural.releases === 1)
const failed = fixture({ result: async () => { throw new Error('ASR故障') } })
await failed.input.start(); failed.emit(32000); await failed.advance(2000)
check('滚动请求失败停止收音、不重试风暴、不误交付', failed.requests.length === 1 && failed.releases === 1 && failed.texts.length === 0 && failed.state.message.includes('ASR故障'))
const noAudio = fixture(); await noAudio.input.start(); noAudio.input.stop(); await flush()
check('零采样停止不请求ASR且释放', noAudio.requests.length === 0 && noAudio.state.message.includes('未录到') && noAudio.releases === 1)
const noText = fixture({ result: () => ({ text: '' }) }); await noText.input.start(); noText.emit(2000); noText.input.stop(); await flush()
check('空正文不误交付', noText.texts.length === 0 && noText.state.message.includes('未识别'))
const brokenFlush = deferred(), flushError = fixture({ stop: brokenFlush })
await flushError.input.start(); flushError.emit(2000); flushError.input.stop(); brokenFlush.reject(new Error('尾音故障')); await flush()
check('flush失败不会将预览当最终结果发送', flushError.texts.length === 0 && flushError.releases === 1 && flushError.state.message.includes('尾音故障'))
const setup = deferred(), lateSetup = fixture({ setup }); const starting = lateSetup.input.start(); await flush(); await lateSetup.input.close(); setup.resolve(); await starting
check('取消后迟到采集器被清理、不复活', lateSetup.requests.length === 0 && lateSetup.releases === 1 && lateSetup.state.phase === 'idle')
const limited = fixture(); await limited.input.start(); limited.emit(55 * 16000 + 100); await flush()
check('55秒录音拆为有界窗口、没有超大请求且最终只交付一次', limited.requests.length > 1 && limited.requests.every((r) => r.samples <= 12 * 16000) && limited.texts.length === 1)


// 时间戳合并：重复词属于口述内容，不能用字符串去重删除。
const transcript = new VoiceTranscript()
const response = (words) => ({ text: words.map((w) => w.text).join(''), hasSpeech: true, words })
const phrase = [
  { text: '艾琳', startMs: 200, endMs: 1000 }, { text: '，艾琳', startMs: 1000, endMs: 2000 },
  { text: '问', startMs: 2000, endMs: 3500 }, { text: ' NPC', startMs: 3500, endMs: 4500 },
  { text: '。', startMs: 4500, endMs: 5000 },
]
transcript.apply(response(phrase), 0, 6000, false)
transcript.apply(response(phrase), 0, 8000, false)
const range = transcript.range(12000)
check('前文确认后窗口向前推进并留1秒重叠', range.start === 4000 && range.end === 12000)
const next = [{ text: '。', startMs: 0, endMs: 1000 }, { text: '再问', startMs: 1100, endMs: 1500 }, { text: ' DM。', startMs: 1500, endMs: 2500 }]
check('时间戳去重保留真实重复人名与中英空格', transcript.apply(response(next), 4000, 12000, true) === '艾琳，艾琳问 NPC。再问 DM。')
const silence = new VoiceTranscript()
silence.apply({ text: '', words: [], hasSpeech: false }, 0, 12000, false)
check('纯静音也推进游标、不在同一窗口空转', silence.range(20000).start === 11000 && silence.text === '')
const slices = pcmRange([new Float32Array([1,2,3]), new Float32Array([4,5,6])], 2, 5)
check('PCM窗口跨采样块准确切片', slices.flatMap((x) => [...x]).join() === '3,4,5')
const immediate = fixture(); await immediate.input.start(); immediate.emit(32000); await flush()
check('首次恰满2秒采样立即触发、无需等4秒定时器', immediate.requests.length === 1)
await immediate.input.close()
const vocab = fixture({ vocabulary: async () => ['测试人物'] }); await vocab.input.start(); vocab.emit(32000); await flush()
check('收音快照术语随请求发送并开启词级时间戳', vocab.requests[0].body.vocabulary.join() === '测试人物' && vocab.requests[0].body.wordTimestamps && vocab.requests[0].body.language === 'zh')
await vocab.input.close()
const termsGate = deferred(), cancelled = fixture({ vocabulary: () => termsGate.promise })
const opening = cancelled.input.start(); await flush(); await cancelled.input.close(); termsGate.resolve(['迟到名字']); await opening
check('术语加载期间关闭也释放占用、不开启采集器', cancelled.releases === 1 && cancelled.requests.length === 0 && cancelled.state.phase === 'idle')
const silentTail = fixture({ tail: 1000, result: (n) => n === 1 ? { text: '已结束', speechEndMs: 1500 } : { text: '', words: [], hasSpeech: false, speechEndMs: 0 } })
await silentTail.input.start(); silentTail.emit(32000); await flush(); silentTail.input.stop(); await flush()
check('新增静音尾段只运行VAD探测、复用已识别文字', silentTail.requests.length === 2 && silentTail.requests[1].body.detectOnly && silentTail.texts.join() === '已结束')
const shortSpeech = fixture({ tail: 1000, result: (n) => n === 1 ? { text: '前文', speechEndMs: 1500 } : n === 2 ? { text: '', words: [], hasSpeech: true, speechEndMs: 2060 } : { text: '前文和尾音' } })
await shortSpeech.input.start(); shortSpeech.emit(32000); await flush(); shortSpeech.input.stop(); await flush()
check('不足一秒新增语音经探测后仍转写、不会按长度丢尾字', shortSpeech.requests.length === 3 && shortSpeech.requests[1].body.detectOnly && !shortSpeech.requests[2].body.detectOnly && shortSpeech.texts.join() === '前文和尾音')

const brokenTerms = fixture({ vocabulary: async () => { throw new Error('档案不可读') } })
await brokenTerms.input.start(); await flush()
check('术语读取失败明确提示并释放、不误报麦克风权限问题', brokenTerms.releases === 1 && brokenTerms.requests.length === 0 && brokenTerms.state.message.startsWith('语音术语加载失败'))
const stuck = new VoiceTranscript()
assert.throws(() => stuck.apply(response([{ text: '字', startMs: 0, endMs: 0 }]), 0, 12000, false), /无法推进/)
check('畸形零时间戳中止而非无限重试相同窗口', true)

const jitter = new VoiceTranscript()
const oldWords = [{ text: '页面,', startMs: 4000, endMs: 4880 }]
jitter.apply(response(oldWords), 0, 7000, false)
jitter.apply(response(oldWords), 0, 9000, false)
const seamStart = jitter.range(11000).start
const withJitter = [{ text: '面,', startMs: 4660 - seamStart, endMs: 5020 - seamStart },
  { text: '面,', startMs: 5200 - seamStart, endMs: 5500 - seamStart },
  { text: '把资料放上面。', startMs: 5600 - seamStart, endMs: 9000 - seamStart }]
check('窗口边界时间漂移不重复末字，真实再次重复仍保留', jitter.apply(response(withJitter), seamStart, 11000, true) === '页面,面,把资料放上面。')

console.log(`[smoke-voice-rolling] ${count}/${count} 断言通过`)
