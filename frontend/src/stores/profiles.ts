/**
 * 模组档案 store（D4R3）：列表 / 当前档案 / 创建 / 切换 / 删除。
 *
 * 约束：
 * - 新建档案**不自动激活**（D2R1 既有口径）；
 * - 切换 / 删除成功后 `epoch` 递增，档案级 store（总控台 session 等）据此全量失效重取；
 * - 全局配置（API Key / 设置项 / backend poller）不走本 store，不随档案切换变化。
 */

import { create } from 'zustand'

import { apiRequest, toApiError } from '@/api/client'
import type { components } from '@/api/schema'

export type ProfileInfo = components['schemas']['ProfileInfo']

export type ProfileHydration = 'idle' | 'loading' | 'ready' | 'error'

export interface ProfilesStore {
  profiles: ProfileInfo[]
  activeProfile: string | null
  hydration: ProfileHydration
  errorMessage: string | null
  notice: string | null
  /** 档案级 store 失效版本号；切换 / 删除成功即 +1。 */
  epoch: number

  hydrate: () => Promise<void>
  createProfile: (name: string) => Promise<boolean>
  switchProfile: (name: string) => Promise<boolean>
  deleteProfile: (name: string) => Promise<boolean>
  clearNotice: () => void
}

function activeFrom(profiles: ProfileInfo[]): string | null {
  return profiles.find((item) => item.isActive)?.name ?? null
}

function errorText(error: unknown): string {
  return toApiError(error, 'HTTP_ERROR').message
}

export const useProfilesStore = create<ProfilesStore>()((set, get) => {
  const refresh = async (): Promise<ProfileInfo[]> => {
    const profiles = await apiRequest('get', '/api/system/profiles')
    set({ profiles, activeProfile: activeFrom(profiles) })
    return profiles
  }

  return {
    profiles: [],
    activeProfile: null,
    hydration: 'idle',
    errorMessage: null,
    notice: null,
    epoch: 0,

    hydrate: async () => {
      set({ hydration: 'loading', errorMessage: null })
      try {
        await refresh()
        set({ hydration: 'ready' })
      } catch (error) {
        set({ hydration: 'error', errorMessage: errorText(error) })
      }
    },

    createProfile: async (name) => {
      set({ errorMessage: null, notice: null })
      try {
        const created = await apiRequest('post', '/api/system/profiles', { body: { name } })
        await refresh()
        set({
          notice: `档案「${created.name}」已创建；请在左上角选择器中切换。`,
        })
        return true
      } catch (error) {
        set({ errorMessage: errorText(error) })
        return false
      }
    },

    switchProfile: async (name) => {
      set({ errorMessage: null, notice: null })
      try {
        const updated = await apiRequest('post', '/api/system/profiles/active', {
          body: { name },
        })
        const profiles = await apiRequest('get', '/api/system/profiles')
        set({
          profiles,
          activeProfile: updated.activeProfile,
          hydration: 'ready',
          epoch: get().epoch + 1,
        })
        return true
      } catch (error) {
        set({ errorMessage: errorText(error) })
        return false
      }
    },

    deleteProfile: async (name) => {
      set({ errorMessage: null, notice: null })
      try {
        const updated = await apiRequest('delete', '/api/system/profiles/{name}', {
          pathParams: { name },
        })
        const profiles = await apiRequest('get', '/api/system/profiles')
        set({
          profiles,
          activeProfile: updated.activeProfile,
          hydration: 'ready',
          epoch: get().epoch + 1,
          notice: `已删除档案「${name}」。`,
        })
        return true
      } catch (error) {
        set({ errorMessage: errorText(error) })
        return false
      }
    },

    clearNotice: () => {
      set({ notice: null })
    },
  }
})