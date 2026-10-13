import { isTauri } from '@tauri-apps/api/core'
import { WebviewWindow } from '@tauri-apps/api/webviewWindow'

import { createNpcWindowOpener } from './npc-window-core'

export const openNpcWindow: (npcId: string, displayName: string) => Promise<void> = createNpcWindowOpener({
  isTauri,
  getByLabel: (label) => WebviewWindow.getByLabel(label),
  create: (label, options) => new Promise<void>((resolve, reject) => {
    const npcWindow = new WebviewWindow(label, options)
    void npcWindow.once('tauri://created', () => resolve()).catch(reject)
    void npcWindow.once('tauri://error', (event) => reject(new Error(String(event.payload)))).catch(reject)
  }),
  openBrowser: (url, label) => {
    const popup = window.open(url, label, 'width=420,height=640,resizable=yes')
    if (!popup) throw new Error('窗口被浏览器拦截，请允许弹出窗口后重试。')
    popup.focus()
  },
})
