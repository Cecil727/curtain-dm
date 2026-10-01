/**
 * 全局预设 NPC 库 store（D5R1）。
 *
 * 全局数据口径（PRD §1.6 L80）：本库落 `<data_dir>/presets/`，**不随档案切换变化**，
 * 因此 ⛔ 不接 `profilesStore.epoch`（与 vault 检索调试区的档案级失效相反）。
 * 写操作（导入 / 上传立绘 / 删除）成功后一律**重取 library**，⛔ 不做乐观更新。
 */

import { create } from 'zustand'

import { apiRequest, toApiError } from '@/api/client'
import type { components } from '@/api/schema'

import { presetErrorText } from './presets-core.ts'

export type PresetLibrary = components['schemas']['PresetLibraryResponse']
export type PresetGroup = components['schemas']['PresetGroupPayload']
export type PresetCharacter = components['schemas']['PresetCharacterPayload']

export type PresetPhase = 'idle' | 'loading' | 'ready' | 'error'

export interface PresetStore {
  phase: PresetPhase
  library: PresetLibrary | null
  errorCode: string | null
  errorMessage: string | null
  notice: string | null
  importing: boolean
  busyCharacterId: string | null
  /** 立绘版本号：同 id 替换立绘后自增，让 `<img>` 绕过浏览器缓存。 */
  portraitRevision: Record<string, number>

  refreshLibrary: () => Promise<void>
  importCharacter: (contentJson: string) => Promise<boolean>
  uploadPortrait: (characterId: string, imageBase64: string, mimeType: string) => Promise<boolean>
  deleteCharacter: (characterId: string) => Promise<boolean>
  reportLocalError: (message: string) => void
  clearNotice: () => void
}

function errorText(error: unknown): { code: string | null; message: string } {
  const apiError = toApiError(error, 'HTTP_ERROR')
  return { code: apiError.code, message: presetErrorText(apiError.code, apiError.message) }
}

export const usePresetStore = create<PresetStore>()((set, get) => {
  const readLibrary = async (): Promise<void> => {
    const library = await apiRequest('get', '/api/presets/library')
    set({ phase: 'ready', library, errorCode: null, errorMessage: null })
  }

  const refreshLibrary = async (): Promise<void> => {
    set({ phase: 'loading' })
    try {
      await readLibrary()
    } catch (error) {
      const failure = errorText(error)
      set({
        phase: 'error',
        library: null,
        errorCode: failure.code,
        errorMessage: failure.message,
      })
    }
  }

  return {
    phase: 'idle',
    library: null,
    errorCode: null,
    errorMessage: null,
    notice: null,
    importing: false,
    busyCharacterId: null,
    portraitRevision: {},

    refreshLibrary,

    importCharacter: async (contentJson) => {
      if (get().importing) {
        return false
      }
      set({ importing: true, errorCode: null, errorMessage: null, notice: null })
      try {
        const result = await apiRequest('post', '/api/presets/import', { body: { contentJson } })
        set({ notice: `已导入「${result.character.name}」，可在「自定义预设」组查看。` })
        await readLibrary()
        return true
      } catch (error) {
        const failure = errorText(error)
        set({ errorCode: failure.code, errorMessage: failure.message })
        return false
      } finally {
        set({ importing: false })
      }
    },

    uploadPortrait: async (characterId, imageBase64, mimeType) => {
      if (get().busyCharacterId !== null) {
        return false
      }
      set({ busyCharacterId: characterId, errorCode: null, errorMessage: null, notice: null })
      try {
        const result = await apiRequest('post', '/api/presets/{characterId}/portrait', {
          pathParams: { characterId },
          body: { imageBase64, mimeType },
        })
        set((state) => ({
          notice: `已更新「${result.character.name}」的立绘。`,
          portraitRevision: {
            ...state.portraitRevision,
            [characterId]: (state.portraitRevision[characterId] ?? 0) + 1,
          },
        }))
        await readLibrary()
        return true
      } catch (error) {
        const failure = errorText(error)
        set({ errorCode: failure.code, errorMessage: failure.message })
        return false
      } finally {
        set({ busyCharacterId: null })
      }
    },

    deleteCharacter: async (characterId) => {
      if (get().busyCharacterId !== null) {
        return false
      }
      set({ busyCharacterId: characterId, errorCode: null, errorMessage: null, notice: null })
      try {
        await apiRequest('delete', '/api/presets/{characterId}', { pathParams: { characterId } })
        set((state) => {
          const nextRevisions = { ...state.portraitRevision }
          delete nextRevisions[characterId]
          return { notice: '已删除该预设人物（含立绘文件），重启不会恢复。', portraitRevision: nextRevisions }
        })
        await readLibrary()
        return true
      } catch (error) {
        const failure = errorText(error)
        set({ errorCode: failure.code, errorMessage: failure.message })
        return false
      } finally {
        set({ busyCharacterId: null })
      }
    },

    reportLocalError: (message) => {
      set({ errorCode: null, errorMessage: message, notice: null })
    },

    clearNotice: () => {
      set({ notice: null })
    },
  }
})