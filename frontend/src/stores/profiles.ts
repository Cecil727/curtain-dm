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
import { recentProfileNames } from './profiles-core'

export type ProfileInfo = components['schemas']['ProfileInfo']

export type ProfileHydration = 'idle' | 'loading' | 'ready' | 'error'

export interface ProfilesStore {
  profiles: ProfileInfo[]
  recentProfiles: string[]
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

const recentProfilesKey = 'curtain-recent-profiles'

function readRecentProfiles(): string[] {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(recentProfilesKey) ?? '[]')
    return Array.isArray(value) ? value.filter((name): name is string => typeof name === 'string') : []
  } catch {
    return []
  }
}

export const useProfilesStore = create<ProfilesStore>()((set, get) => {
  const profileState = (profiles: ProfileInfo[], opened?: string) => {
    const previous = get().recentProfiles
    const recent = recentProfileNames(profiles, previous, opened)
    const changed = recent.length !== previous.length || recent.some((name, index) => name !== previous[index])
    if (changed) {
      try {
        localStorage.setItem(recentProfilesKey, JSON.stringify(recent))
      } catch {
        // 本机存储不可用时，列表仍会在当前窗口更新。
      }
    }
    return { profiles, activeProfile: activeFrom(profiles), recentProfiles: changed ? recent : previous }
  }

  return {
    profiles: [],
    recentProfiles: readRecentProfiles(),
    activeProfile: null,
    hydration: 'idle',
    errorMessage: null,
    notice: null,
    epoch: 0,

    hydrate: async () => {
      set({ hydration: 'loading', errorMessage: null })
      try {
        const profiles = await apiRequest('get', '/api/system/profiles')
        set({ ...profileState(profiles), hydration: 'ready' })
      } catch (error) {
        set({ hydration: 'error', errorMessage: errorText(error) })
      }
    },

    createProfile: async (name) => {
      set({ errorMessage: null, notice: null })
      try {
        const created = await apiRequest('post', '/api/system/profiles', { body: { name } })
        const profiles = await apiRequest('get', '/api/system/profiles')
        set({
          ...profileState(profiles, created.name),
          hydration: 'ready',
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
          ...profileState(profiles, updated.activeProfile ?? undefined),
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
          ...profileState(profiles),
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
