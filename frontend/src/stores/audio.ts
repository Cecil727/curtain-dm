/** 全局曲库 store：类型化 client，独立于档案；请求中禁用选择。 */
import { create } from 'zustand'

import { apiRequest, toApiError } from '@/api/client'
import { requireLlmApi } from '@/lib/require-llm-api'

import { audioErrorText, buildAudioRequest } from './audio-core.ts'
import type { AudioPresets, AudioResult } from './audio-core.ts'

interface AudioStore {
  presets: AudioPresets | null
  category: string
  tagL2: string | null
  freeText: string
  loading: boolean
  searching: boolean
  result: AudioResult | null
  error: string | null
  refresh: () => Promise<void>
  selectCategory: (category: string) => Promise<void>
  selectTag: (tag: string | null) => Promise<void>
  setFreeText: (text: string) => void
  search: () => Promise<void>
}

function errorText(error: unknown): string {
  const value = toApiError(error, 'HTTP_ERROR')
  return audioErrorText(value.code, value.detail, value.message)
}

export const useAudioStore = create<AudioStore>()((set, get) => ({
  presets: null, category: '', tagL2: null, freeText: '', loading: false,
  searching: false, result: null, error: null,
  refresh: async () => {
    if (get().loading) return
    set({ loading: true, error: null })
    try {
      const presets = await apiRequest('get', '/api/audio/presets')
      const category = presets.presets.some((item) => item.category === get().category)
        ? get().category : (presets.presets[0]?.category ?? '')
      set({ presets, category, tagL2: null, result: null })
    } catch (error) {
      set({ presets: null, result: null, error: errorText(error) })
    } finally {
      set({ loading: false })
    }
  },
  selectCategory: async (category) => {
    if (get().searching) return
    set({ category, tagL2: null, freeText: '', result: null })
    await get().search()
  },
  selectTag: async (tagL2) => {
    if (get().searching) return
    set({ tagL2, result: null })
    await get().search()
  },
  setFreeText: (freeText) => set({ freeText }),
  search: async () => {
    const state = get()
    if (state.searching || state.loading || state.category === '') return
    set({ searching: true, error: null, result: null })
    try {
      const body = buildAudioRequest(state.category, state.tagL2, state.freeText)
      if (body.freeText !== undefined) await requireLlmApi('play')
      const result = await apiRequest('post', '/api/audio/search', {
        body, timeoutMs: 135_000,
      })
      set({ result })
    } catch (error) {
      set({ error: errorText(error) })
    } finally {
      set({ searching: false })
    }
  },
}))
