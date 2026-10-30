/** Whisper 词级时间戳合并：确认前文，保留可修改的尾部，不按字符串猜测重叠。 */
export const WINDOW_MS = 12_000
const HOLD_MS = 3_000
const OVERLAP_MS = 1_000
type Word = { text: string; startMs: number; endMs: number }
type Result = { text: string; words: Word[]; hasSpeech: boolean }

export class VoiceTranscript {
  private confirmed: Word[] = []
  private pending: Word[] = []
  private cursor = 0
  private covered = 0
  text = ''

  range(totalMs: number) {
    const start = Math.max(0, this.cursor - OVERLAP_MS)
    return { start, end: Math.min(totalMs, start + WINDOW_MS) }
  }

  get coveredMs() { return this.covered }

  apply(result: Result, start: number, end: number, final: boolean) {
    const words = result.words.map((word) => ({ ...word, startMs: word.startMs + start, endMs: word.endMs + start }))
      // 用词的中心判定所属窗口，允许同一个词的结束时间在重识别时轻微漂移。
      .filter((word) => (word.startMs + word.endMs) / 2 > this.cursor || (this.cursor === 0 && word.endMs >= 0))
    if (result.text.trim() && result.words.length === 0) throw new Error('语音服务未返回词级时间戳，请更新本地服务。')
    let take = 0
    if (final) take = words.length
    else {
      const force = end - start >= WINDOW_MS - 500
      for (let i = 0; i < words.length && words[i]!.endMs <= end - HOLD_MS; i++) {
        const previous = this.pending[i]
        if (!force && (!previous || words[i]!.text !== previous.text || Math.abs(words[i]!.endMs - previous.endMs) > 700)) break
        take = i + 1
      }
      // 优先在完整分句处确认，避免时间戳偏移使“模型”等词被窗口截断。
      let clause = 0
      for (let i = 0; i < take; i++) {
        const word = words[i]!
        if (/[，。！？；,.!?;]$/.test(word.text)) clause = i + 1
      }
      if (clause) take = clause
      else if (!force) take = 0
      // 一组零时长 token 应整体确认，否则下一窗口会误丢同时间戳的后续字。
      while (take > 0 && take < words.length && words[take]!.endMs === words[take - 1]!.endMs) take++
      if (force && take === 0 && words.length) take = 1
    }
    if (!final && end - start >= WINDOW_MS - 500 && take && words[take - 1]!.endMs <= this.cursor) {
      throw new Error('语音时间戳无法推进，请停止后重新收音。')
    }
    this.confirmed.push(...words.slice(0, take))
    this.pending = words.slice(take)
    if (take) this.cursor = words[take - 1]!.endMs
    if (!words.length || final) this.cursor = end
    this.covered = end
    this.text = [...this.confirmed, ...this.pending].map((word) => word.text).join('').trim()
    return this.text
  }
}

/** 返回视图，不复制整段 PCM；编码器只消费指定样本区间。 */
export function pcmRange(chunks: Float32Array[], start: number, end: number): Float32Array[] {
  const result: Float32Array[] = []
  let offset = 0
  for (const chunk of chunks) {
    if (offset >= end) break
    if (offset + chunk.length > start) result.push(chunk.subarray(Math.max(0, start - offset), Math.min(chunk.length, end - offset)))
    offset += chunk.length
  }
  return result
}
