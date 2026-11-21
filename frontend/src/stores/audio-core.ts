/** 音频纯逻辑：请求构造、派生选择、错误映射；无运行时依赖。 */
import type { components } from '../api/schema'

export type AudioRequest = components['schemas']['AudioSearchRequest']
export type AudioPresets = components['schemas']['AudioPresetsResponse']
export type AudioResult = components['schemas']['AudioSearchResponse']

export function buildAudioRequest(category: string, tagL2: string | null, freeText: string): AudioRequest {
  return { category, ...(tagL2 === null ? {} : { tagL2 }),
    ...(freeText.trim() === '' ? {} : { freeText: freeText.trim() }), topK: 5, localOnly: true }
}

export function tagsFor(presets: AudioPresets | null, category: string): string[] {
  return presets?.presets.find((item) => item.category === category)?.tags ?? []
}

export function audioErrorText(code: string, detail: string | undefined, message: string): string {
  if (code === 'AUDIO_LIBRARY_NOT_FOUND' || detail === 'AUDIO_LIBRARY_NOT_FOUND') {
    return '曲库未就绪，请重装应用。'
  }
  if (code === 'AUDIO_INVALID' || detail === 'AUDIO_INVALID') {
    return '请选择曲库类别，修正描述不超过 200 字。'
  }
  return message
}
