import { openUrl } from '@tauri-apps/plugin-opener'

/** 只接管无辅助键的主键点击；中键、组合键保留原生链接行为。 */
export function isPlainLinkClick(event: {
  button: number
  altKey: boolean
  ctrlKey: boolean
  metaKey: boolean
  shiftKey: boolean
}): boolean {
  return event.button === 0 && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey
}

/** 外链唯一入口。拒绝非 HTTP(S) URL；打开失败交由调用组件就近提示。 */
export async function openExternalUrl(url: string): Promise<void> {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return
  }
  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return
  if (typeof window === 'undefined') return
  if ('__TAURI_INTERNALS__' in window) {
    await openUrl(parsed.href)
  } else {
    window.open(parsed.href, '_blank', 'noopener,noreferrer')
  }
}