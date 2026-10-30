// 必须独立同源文件；内联 data: URL 会被 Tauri 的 script-src 'self' 拦截。
import workletUrl from './voice-input.worklet.js?url&no-inline'

export const VOICE_SAMPLE_RATE = 16_000
export type PcmCapture = { stop: () => Promise<void> }

export function pcmSupported(): boolean {
  return typeof AudioContext !== 'undefined' && typeof AudioWorkletNode !== 'undefined' &&
    'audioWorklet' in AudioContext.prototype && Boolean(navigator.mediaDevices?.getUserMedia)
}

/** 只负责采集；锁、目标、取消与最终交付均由 voice controller 管理。 */
export async function startPcmCapture(
  stream: MediaStream,
  onSamples: (samples: Float32Array) => void,
  onEnded: () => void,
  onError: () => void,
): Promise<PcmCapture> {
  const context = new AudioContext()
  let source: MediaStreamAudioSourceNode | undefined
  let node: AudioWorkletNode | undefined
  let sink: GainNode | undefined
  let stopping: Promise<void> | undefined
  let flushed: (() => void) | undefined
  const ended = () => onEnded()
  const cleanup = async () => {
    stream.getAudioTracks().forEach((track) => track.removeEventListener('ended', ended))
    if (node) { node.port.onmessage = null; node.onprocessorerror = null; node.port.close() }
    source?.disconnect()
    node?.disconnect()
    sink?.disconnect()
    await context.close().catch(() => undefined)
  }
  try {
    await context.audioWorklet.addModule(workletUrl)
    source = context.createMediaStreamSource(stream)
    node = new AudioWorkletNode(context, 'voice-pcm')
    sink = context.createGain()
    sink.gain.value = 0
    node.port.onmessage = ({ data }: MessageEvent<{ type: string; samples?: Float32Array }>) => {
      if (data.type === 'samples' && data.samples) onSamples(data.samples)
      if (data.type === 'flushed') flushed?.()
    }
    node.onprocessorerror = onError
    stream.getAudioTracks().forEach((track) => track.addEventListener('ended', ended))
    source.connect(node)
    node.connect(sink)
    sink.connect(context.destination)
    await context.resume()
    return { stop: () => {
      stopping ??= (async () => {
        let timer: ReturnType<typeof setTimeout> | undefined
        try {
          await new Promise<void>((resolve, reject) => {
            flushed = resolve
            // 丢失 flush 不能将缺尾音的预览伪装为最终识别。
            timer = setTimeout(() => reject(new Error('录音尾部读取超时，请重试。')), 2_000)
            node!.port.postMessage('flush')
          })
        } finally {
          clearTimeout(timer)
          await cleanup()
        }
      })()
      return stopping
    } }
  } catch (error) {
    await cleanup()
    throw error
  }
}

/** 独立 WAV 快照；不能把 MediaRecorder 任意 webm 分块当独立文件解码。 */
export function wavBase64(chunks: readonly Float32Array[], sampleCount: number): string {
  const bytes = new Uint8Array(44 + sampleCount * 2)
  const view = new DataView(bytes.buffer)
  const label = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) bytes[offset + i] = text.charCodeAt(i)
  }
  label(0, 'RIFF'); view.setUint32(4, bytes.length - 8, true); label(8, 'WAVE')
  label(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true)
  view.setUint16(22, 1, true); view.setUint32(24, VOICE_SAMPLE_RATE, true)
  view.setUint32(28, VOICE_SAMPLE_RATE * 2, true); view.setUint16(32, 2, true)
  view.setUint16(34, 16, true); label(36, 'data'); view.setUint32(40, sampleCount * 2, true)
  let index = 0
  for (const chunk of chunks) {
    for (const sample of chunk) {
      if (index >= sampleCount) break
      const value = Math.max(-1, Math.min(1, Number.isFinite(sample) ? sample : 0))
      view.setInt16(44 + index * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true)
      index++
    }
    if (index >= sampleCount) break
  }
  let binary = ''
  for (let offset = 0; offset < bytes.length; offset += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000))
  }
  return btoa(binary)
}
