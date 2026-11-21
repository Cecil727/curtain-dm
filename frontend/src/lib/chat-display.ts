import { useSyncExternalStore } from 'react'

export type ChatSurface = 'console' | 'npc'
type ChatDisplay = { showThinking: boolean; showReferences: boolean }
export type ChatDisplayOption = keyof ChatDisplay

const DEFAULT_DISPLAY: Record<ChatSurface, ChatDisplay> = {
  console: { showThinking: true, showReferences: true },
  npc: { showThinking: false, showReferences: false },
}
const STORAGE_PREFIX = 'curtain-chat-display:'
const listeners = new Set<() => void>()

function storageKey(surface: ChatSurface, option: ChatDisplayOption): string {
  return `${STORAGE_PREFIX}${surface}:${option}`
}

function readDisplay(surface: ChatSurface): ChatDisplay {
  const defaults = DEFAULT_DISPLAY[surface]
  try {
    const storage = window.localStorage
    const thinking = storage.getItem(storageKey(surface, 'showThinking'))
    const references = storage.getItem(storageKey(surface, 'showReferences'))
    return {
      showThinking: thinking === 'on' || (thinking !== 'off' && defaults.showThinking),
      showReferences: references === 'on' || (references !== 'off' && defaults.showReferences),
    }
  } catch {
    return defaults
  }
}

const display = { console: readDisplay('console'), npc: readDisplay('npc') }

function notify(): void {
  listeners.forEach((listener) => listener())
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}

export function useChatDisplay(surface: ChatSurface): ChatDisplay {
  return useSyncExternalStore(subscribe, () => display[surface], () => DEFAULT_DISPLAY[surface])
}

export function setChatDisplay(surface: ChatSurface, option: ChatDisplayOption, visible: boolean): void {
  if (display[surface][option] === visible) return
  try {
    window.localStorage.setItem(storageKey(surface, option), visible ? 'on' : 'off')
  } catch {
    // 本机存储不可用时，当前窗口仍可切换显示。
  }
  display[surface] = { ...display[surface], [option]: visible }
  notify()
}

// 主窗口与独立 NPC 窗口同源，和界面风格一样通过 storage 事件同步。
if (typeof window !== 'undefined') {
  window.addEventListener('storage', (event) => {
    if (event.key !== null && !event.key.startsWith(STORAGE_PREFIX)) return
    let changed = false
    for (const surface of ['console', 'npc'] as const) {
      const next = readDisplay(surface)
      if (next.showThinking !== display[surface].showThinking || next.showReferences !== display[surface].showReferences) {
        display[surface] = next
        changed = true
      }
    }
    if (changed) notify()
  })
}
