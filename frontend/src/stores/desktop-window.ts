import { invoke } from '@tauri-apps/api/core'
import { create } from 'zustand'

const storageKey = 'curtain-close-to-tray'

export const EXIT_REQUESTED_EVENT = 'curtain://exit-requested'
export const TRAY_PROFILE_EVENT = 'curtain://tray-profile'

function readCloseToTray(): boolean {
  try {
    return localStorage.getItem(storageKey) !== 'off'
  } catch {
    return true
  }
}

type DesktopWindowStore = {
  closeToTray: boolean
  saving: boolean
  errorMessage: string | null
  setCloseToTray: (enabled: boolean) => Promise<void>
}

export const useDesktopWindowStore = create<DesktopWindowStore>()((set) => ({
  closeToTray: readCloseToTray(),
  saving: false,
  errorMessage: null,
  setCloseToTray: async (enabled) => {
    set({ saving: true, errorMessage: null })
    try {
      await invoke('set_close_to_tray', { enabled })
      set({ closeToTray: enabled })
      localStorage.setItem(storageKey, enabled ? 'on' : 'off')
    } catch {
      set({ errorMessage: '无法保存关闭窗口时的设置。' })
    } finally {
      set({ saving: false })
    }
  },
}))
