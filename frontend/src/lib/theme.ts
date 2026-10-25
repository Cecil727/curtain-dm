import { useSyncExternalStore } from 'react'

export type Theme = 'classical' | 'modern'
const storageKey = 'curtain-ui-theme'
const listeners = new Set<() => void>()

function readTheme(): Theme {
  try {
    return localStorage.getItem(storageKey) === 'modern' ? 'modern' : 'classical'
  } catch {
    return 'classical'
  }
}
let theme: Theme = readTheme()

/** 模块加载时落地：独立 NPC 窗口同样生效；不读取系统明暗偏好。 */
export function applyTheme(): void {
  document.documentElement.dataset.theme = theme
}
export function setTheme(next: Theme): void {
  theme = next
  applyTheme()
  try {
    localStorage.setItem(storageKey, next)
  } catch {
    // 禁用持久化的 WebView 仍允许本窗口切换。
  }
  listeners.forEach((listener) => listener())
}
const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => { listeners.delete(listener) }
}
export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, () => theme, () => 'classical')
}
applyTheme()
window.addEventListener('storage', (event) => {
  if (event.key !== storageKey && event.key !== null) return
  theme = readTheme()
  applyTheme()
  listeners.forEach((listener) => listener())
})