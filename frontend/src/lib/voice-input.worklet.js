/* 单声道、16 kHz；跨 render quantum 保留重采样相位，避免分块边界丢样。 */
class VoicePcmProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.ratio = sampleRate / 16000
    this.filled = 0
    this.sum = 0
    this.pending = []
    this.ended = false
    this.port.onmessage = ({ data }) => {
      if (data === 'flush' && !this.ended) {
        this.ended = true
        if (this.filled > 0) this.pending.push(this.sum / this.filled)
        this.emit()
        this.port.postMessage({ type: 'flushed' })
      }
    }
  }
  emit() {
    if (!this.pending.length) return
    const samples = Float32Array.from(this.pending)
    this.pending = []
    this.port.postMessage({ type: 'samples', samples }, [samples.buffer])
  }
  process(inputs) {
    if (this.ended) return false
    const channels = inputs[0]
    if (!channels?.length) return true
    for (let i = 0; i < channels[0].length; i++) {
      let value = 0
      for (const channel of channels) value += channel[i] / channels.length
      let remaining = 1
      while (remaining > 1e-9) {
        const used = Math.min(remaining, this.ratio - this.filled)
        this.sum += value * used
        this.filled += used
        remaining -= used
        if (this.filled >= this.ratio - 1e-9) {
          this.pending.push(this.sum / this.ratio)
          this.filled = 0
          this.sum = 0
          if (this.pending.length >= 4000) this.emit()
        }
      }
    }
    return true
  }
}
registerProcessor('voice-pcm', VoicePcmProcessor)
