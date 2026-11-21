import { useEffect, useRef, useState } from 'react'

import { apiRequest, toApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { pcmSupported, startPcmCapture, wavBase64, VOICE_SAMPLE_RATE } from '@/lib/voice-audio'
import { VoiceTranscript, pcmRange } from '@/lib/voice-transcript'
import type { PcmCapture } from '@/lib/voice-audio'

type Target = components['schemas']['MicConsoleTarget'] | components['schemas']['MicNpcTarget']
type MicStatus = components['schemas']['MicStatusResponse']
export type VoiceState = {
  phase: 'idle' | 'acquiring' | 'recording' | 'transcribing'
  seconds: number
  message: string
  preview: string | null
}
export const MAX_RECORDING_MS = 55_000
export const ROLLING_MS = 2_000
const POLL_MS = 1_000
const idle: VoiceState = { phase: 'idle', seconds: 0, message: '', preview: null }
// 同一 JS 运行时内跨组件重建串行交接；避免旧组件迟到 release 清掉新组件的同身份锁。
const targetSettled = new Map<string, Promise<void>>()
const browserDeps = {
  request: apiRequest,
  vocabulary: async () => (await apiRequest('get', '/api/asr/vocabulary', { timeoutMs: 5_000 })).vocabulary,
  capture: pcmSupported() ? startPcmCapture : undefined,
  getStream: () => navigator.mediaDevices.getUserMedia({ audio: true }),
  recorder: (stream: MediaStream, mimeType: string) => new MediaRecorder(stream, { mimeType }),
  supportedMime: () => {
    if (pcmSupported()) return 'audio/wav'
    if (typeof MediaRecorder === 'undefined' || !navigator.mediaDevices?.getUserMedia) return ''
    return ['audio/webm;codecs=opus', 'audio/webm'].find((mime) => MediaRecorder.isTypeSupported(mime)) ?? ''
  },
  now: () => Date.now(),
  later: (callback: () => void, ms: number) => setTimeout(callback, ms),
  clear: (timer: ReturnType<typeof setTimeout>) => clearTimeout(timer),
}
type Session = {
  valid: boolean
  acquired: boolean
  pendingAcquire: boolean
  delivering: boolean
  unlock: () => void
  releaseError?: boolean
  revision: number
  stream?: MediaStream
  capture?: PcmCapture
  pcm: Float32Array[]
  sampleCount: number
  lastRequested: number
  lastText: string | null
  transcript: VoiceTranscript
  vocabulary: string[]
  speechEnd: number
  rollingBusy: boolean
  captureClosed: boolean
  recorder?: MediaRecorder
  chunks: Blob[]
  timers: Set<ReturnType<typeof setTimeout>>
  controller: AbortController
  released?: Promise<void>
  started: number
}

/** 两处 UI 共用的生命周期；依赖可注入，离线 smoke 执行真实实现。 */
export function createVoiceInput(
  target: Target,
  onText: (text: string) => void | Promise<void>,
  onChange: (state: VoiceState) => void,
  deps: Omit<typeof browserDeps, 'vocabulary'> & { vocabulary?: () => Promise<string[]> } = browserDeps,
) {
  let current: Session | null = null
  let state = idle
  let disposed = false
  const publish = (next: VoiceState) => { state = next; if (!disposed) onChange(next) }
  const live = (session: Session) => !disposed && current === session && session.valid
  const sameHolder = (status: MicStatus) => status.holder?.kind === target.kind &&
    (target.kind === 'console' || (status.holder?.kind === 'npc' && status.holder.npcId === target.npcId
      && (status.holder.scope ?? 'play') === (target.scope ?? 'play')))
  const stopTracks = (session: Session) => session.stream?.getTracks().forEach((track) => track.stop())
  const clearTimers = (session: Session) => { session.timers.forEach(deps.clear); session.timers.clear() }
  const later = (session: Session, callback: () => void, ms: number) => {
    const timer = deps.later(() => { session.timers.delete(timer); if (live(session)) callback() }, ms)
    session.timers.add(timer)
  }
  const release = (session: Session): Promise<void> => {
    if (!session.acquired) return Promise.resolve()
    session.released ??= deps.request('post', '/api/mic/release', { body: target, timeoutMs: 5_000 })
      .then(() => undefined).catch(() => {
        session.releaseError = true
        if (!disposed) publish({ ...state, message: '麦克风释放失败，请关闭语音后重试；可继续打字。' })
      })
    return session.released
  }
  const finish = async (session: Session, message: string) => {
    session.valid = false
    session.controller.abort()
    clearTimers(session)
    if (session.recorder?.state === 'recording') session.recorder.stop()
    stopTracks(session)
    void session.capture?.stop().catch(() => undefined)
    // 等待 release 完成，防止旧 release 清掉同目标的新收音。
    publish({ phase: 'idle', seconds: 0, preview: null, message: session.releaseError
      ? '麦克风释放失败，请关闭语音后重试；可继续打字。' : message })
    await release(session)
    if (!session.pendingAcquire) {
      session.unlock()
      if (current === session) current = null
    }
  }
  const verify = async (session: Session): Promise<boolean> => {
    const status = await deps.request('get', '/api/mic/status', {
      signal: session.controller.signal, timeoutMs: 5_000,
    })
    if (!live(session)) return false
    if (!sameHolder(status) || status.revision !== session.revision) {
      await finish(session, status.revision === 0
        ? '麦克风服务已重启，请重新开启语音输入。' : '麦克风已被其他窗口接管')
      return false
    }
    return true
  }
  const poll = (session: Session) => {
    later(session, () => {
      void verify(session).then((held) => { if (held) poll(session) }).catch(() => {
        if (live(session)) void finish(session, '无法确认麦克风状态，已停止收音；请重试或打字。')
      })
    }, POLL_MS)
  }
  const deliver = async (session: Session, text: string) => {
    if (!live(session)) return
    if (!text) { await finish(session, '未识别到文字，请重试或打字。'); return }
    clearTimers(session)
    await release(session)
    if (!live(session)) return
    session.delivering = true
    await onText(text)
    if (live(session)) await finish(session, '转写完成。')
  }
  // 每会话一个在飞请求；只识别尚未确认的尾部，单窗口最多 12 秒。
  const rolling = async (session: Session): Promise<void> => {
    if (!live(session) || session.rollingBusy || session.delivering) return
    const final = state.phase === 'transcribing' && session.captureClosed
    if (state.phase === 'transcribing' && !final) return
    const totalMs = session.sampleCount / VOICE_SAMPLE_RATE * 1000
    const catchingUp = session.transcript.coveredMs < session.lastRequested / VOICE_SAMPLE_RATE * 1000
    if (!final && !catchingUp && session.sampleCount - session.lastRequested < VOICE_SAMPLE_RATE * ROLLING_MS / 1000) return
    try {
      if (!session.sampleCount) throw new Error('未录到声音，请重试或打字。')
      session.rollingBusy = true
      if (final && session.transcript.coveredMs === totalMs && session.lastText !== null) {
        if (await verify(session)) await deliver(session, session.lastText)
        return
      }
      const { start, end } = session.transcript.range(totalMs)
      const startSample = Math.round(start * VOICE_SAMPLE_RATE / 1000)
      const endSample = Math.round(end * VOICE_SAMPLE_RATE / 1000)
      const body = { audioBase64: wavBase64(pcmRange(session.pcm, startSample, endSample), endSample - startSample),
        mimeType: 'audio/wav' as const, language: 'zh' as const, vocabulary: session.vocabulary, wordTimestamps: true }
      const request = (detectOnly = false) => deps.request('post', '/api/asr/transcribe', {
        body: { ...body, detectOnly }, signal: session.controller.signal, timeoutMs: 180_000,
      })
      // 不按“尾段很短”直接丢弃：先确认旧窗口已静音，并探测新尾段确无新增语音。
      const covered = session.transcript.coveredMs
      if (final && end === totalMs && session.lastText !== null && covered > 0 &&
          totalMs - covered <= 1_000 && covered - session.speechEnd >= 200) {
        const probe = await request(true)
        if (!live(session) || !await verify(session)) return
        if (!probe.hasSpeech || start + probe.speechEndMs <= covered) {
          await deliver(session, session.lastText)
          return
        }
      }
      session.lastRequested = session.sampleCount
      const result = await request()
      if (!live(session) || !await verify(session)) return
      session.speechEnd = result.hasSpeech ? start + result.speechEndMs : start
      session.lastText = session.transcript.apply(result, start, end, final && end === totalMs)
      if (final && end === totalMs) await deliver(session, session.lastText)
      else publish({ ...state, preview: session.lastText })
    } catch (error) {
      if (live(session)) await finish(session, `语音输入失败：${toApiError(error, 'HTTP_ERROR').message}；可继续打字。`)
    } finally {
      session.rollingBusy = false
      if (live(session)) void rolling(session)
    }
  }
  const transcribe = async (session: Session) => {
    if (!live(session)) return
    try {
      const blob = new Blob(session.chunks, { type: 'audio/webm' })
      if (blob.size === 0) throw new Error('未录到声音，请重试或打字。')
      if (blob.size > 7_500_000) throw new Error('录音过大，请缩短收音后重试。')
      const bytes = new Uint8Array(await blob.arrayBuffer())
      let binary = ''
      for (let offset = 0; offset < bytes.length; offset += 0x8000) {
        binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
      }
      if (!live(session)) return
      const result = await deps.request('post', '/api/asr/transcribe', {
        body: { audioBase64: btoa(binary), mimeType: 'audio/webm', language: 'zh', vocabulary: session.vocabulary, wordTimestamps: false, detectOnly: false },
        signal: session.controller.signal, timeoutMs: 180_000,
      })
      if (!live(session) || !await verify(session)) return
      const text = result.text.trim()
      if (text === '') { await finish(session, '未识别到文字，请重试或打字。'); return }
      await deliver(session, text)
    } catch (error) {
      if (live(session)) await finish(session, `语音输入失败：${toApiError(error, 'HTTP_ERROR').message}；可继续打字。`)
    }
  }
  const stop = (limited = false) => {
    const session = current
    if (!session || !live(session) || state.phase !== 'recording') return
    publish({ ...state, phase: 'transcribing', message: limited
      ? '单次收音已达 55 秒，已自动停止，正在完成转写。' : '正在完成转写，请稍候…' })
    if (session.capture) {
      void session.capture.stop().then(() => {
        if (!live(session)) return
        session.captureClosed = true
        void rolling(session)
      }).catch((error: unknown) => {
        if (live(session)) void finish(session, `语音输入失败：${toApiError(error, 'HTTP_ERROR').message}；可继续打字。`)
      })
    }
    if (session.recorder?.state === 'recording') session.recorder.stop()
    stopTracks(session)
  }
  const start = async () => {
    if (disposed || current) return
    const mime = deps.supportedMime()
    if (!mime) { publish({ ...idle, message: '当前环境不支持麦克风录音，请使用打字输入。' }); return }
    const key = target.kind === 'console' ? 'console' : `npc:${target.npcId}:${target.scope ?? 'play'}`
    const previous = targetSettled.get(key)
    let resolveSettled: () => void = () => undefined
    const settled = new Promise<void>((resolve) => { resolveSettled = resolve })
    targetSettled.set(key, settled)
    const unlock = () => {
      resolveSettled()
      if (targetSettled.get(key) === settled) targetSettled.delete(key)
    }
    const session: Session = { valid: true, acquired: false, pendingAcquire: true, delivering: false, unlock, revision: 0, chunks: [],
      pcm: [], sampleCount: 0, lastRequested: 0, lastText: null, transcript: new VoiceTranscript(), vocabulary: [], speechEnd: 0, rollingBusy: false, captureClosed: false,
      timers: new Set(), controller: new AbortController(), started: 0 }
    current = session
    publish({ ...idle, phase: 'acquiring', message: '正在开启麦克风，请允许录音权限…' })
    try {
      if (previous) await previous
      if (!live(session)) {
        session.pendingAcquire = false
        session.unlock()
        if (current === session) current = null
        return
      }
      // 不随组件 abort；消费迟到的 acquire 授权并补 release。
      const acquired = await deps.request('post', '/api/mic/acquire', { body: target, timeoutMs: 5_000 })
      session.pendingAcquire = false
      session.acquired = true
      session.revision = acquired.revision
      if (!live(session)) { await release(session); session.unlock(); if (current === session) current = null; return }
      poll(session)
      try {
        session.vocabulary = await deps.vocabulary?.() ?? []
      } catch (error) {
        if (live(session)) await finish(session, `语音术语加载失败：${toApiError(error, 'HTTP_ERROR').message}；可继续打字。`)
        return
      }
      if (!live(session)) return
      const stream = await deps.getStream()
      session.stream = stream
      if (!live(session)) { stopTracks(session); return }
      if (!await verify(session)) return
      if (deps.capture) {
        const capture = await deps.capture(stream, (samples) => {
          if (!live(session) || session.captureClosed) return
          const remaining = VOICE_SAMPLE_RATE * MAX_RECORDING_MS / 1000 - session.sampleCount
          const accepted = samples.slice(0, Math.max(0, remaining))
          if (accepted.length) { session.pcm.push(accepted); session.sampleCount += accepted.length }
          if (remaining <= samples.length) stop(true)
          else if (state.phase === 'recording') void rolling(session)
        }, () => stop(), () => { if (live(session)) void finish(session, '录音设备出现错误，请重试或打字。') })
        session.capture = capture
        if (!live(session)) { await capture.stop(); return }
      } else {
        const recorder = deps.recorder(stream, mime)
        session.recorder = recorder
        recorder.ondataavailable = (event) => { if (live(session) && event.data.size) session.chunks.push(event.data) }
        recorder.onstop = () => {
          if (!live(session)) return
          if (state.phase === 'recording') {
            publish({ ...state, phase: 'transcribing', message: '收音已结束，正在转写…' })
          }
          stopTracks(session)
          void transcribe(session)
        }
        recorder.onerror = () => { if (live(session)) void finish(session, '录音设备出现错误，请检查设备或使用打字输入。') }
        recorder.start()
      }
      session.started = deps.now()
      publish({ ...idle, phase: 'recording', message: session.capture ? '正在收音并滚动转写。' : '正在收音，停止后转写。' })
      if (session.capture) {
        const update = () => {
          if (state.phase !== 'recording') return
          void rolling(session)
          later(session, update, ROLLING_MS)
        }
        later(session, update, ROLLING_MS)
      }
      const tick = () => {
        if (state.phase !== 'recording') return
        publish({ ...state, seconds: Math.floor((deps.now() - session.started) / 1000) })
        later(session, tick, 1_000)
      }
      later(session, tick, 1_000)
      later(session, () => stop(true), MAX_RECORDING_MS)
    } catch (error) {
      session.pendingAcquire = false
      if (!live(session)) { session.unlock(); if (current === session) current = null }
      if (live(session)) await finish(session, `麦克风不可用或权限被拒绝：${toApiError(error, 'HTTP_ERROR').message}；请检查设备或改用打字。`)
    }
  }
  return {
    start, stop,
    toggle: () => { if (state.phase === 'recording') stop(); else if (state.phase === 'idle') void start() },
    close: () => current?.valid ? finish(current, '已关闭语音输入，可继续打字。') : Promise.resolve(),
    disable: () => { if (current?.valid && !current.delivering) void finish(current, '已关闭语音输入，可继续打字。') },
    dispose: () => { disposed = true; if (current) void finish(current, '') },
  }
}

export function useVoiceInput({ target, disabled, onText, scope }: {
  target: Target
  disabled: boolean
  onText: (text: string) => void | Promise<void>
  scope?: string | number
}) {
  const [state, setState] = useState<VoiceState>(idle)
  const callback = useRef(onText)
  const controller = useRef<ReturnType<typeof createVoiceInput> | null>(null)
  const kind = target.kind
  const npcId = target.kind === 'npc' ? target.npcId : ''
  const npcScope = target.kind === 'npc' ? (target.scope ?? 'play') : 'play'
  useEffect(() => { callback.current = onText }, [onText])
  useEffect(() => {
    const input = createVoiceInput(kind === 'console' ? { kind } : { kind, npcId, scope: npcScope },
      (text) => callback.current(text), setState)
    controller.current = input
    queueMicrotask(() => { if (controller.current === input) setState(idle) })
    return () => { input.dispose(); controller.current = null }
  }, [kind, npcId, npcScope, scope])
  useEffect(() => { if (disabled) void controller.current?.disable() }, [disabled])
  return { ...state, busy: state.phase !== 'idle',
    toggle: () => { if (!disabled) controller.current?.toggle() },
    close: () => { void controller.current?.close() } }
}