/** 窗口命名、地址、参数及可注入唤起流程；不依赖 Tauri 或浏览器全局。 */
export function npcWindowLabel(npcId: string): string {
  return 'npc-' + npcId.replace(/[^a-zA-Z0-9_-]/g, '-').slice(0, 48)
}

export function npcWindowUrl(npcId: string, displayName: string): string {
  return `index.html#/npc-window?npcId=${encodeURIComponent(npcId)}&name=${encodeURIComponent(displayName)}`
}

export function parseNpcWindowQuery(search: string): { npcId: string; name: string } | null {
  const params = new URLSearchParams(search)
  const npcId = params.get('npcId') ?? ''
  return npcId.trim() === '' ? null : { npcId, name: params.get('name') ?? '' }
}

export function npcWindowOptions(npcId: string, displayName: string) {
  return {
    url: npcWindowUrl(npcId, displayName), title: `对话 · ${displayName}`,
    width: 420, height: 640, minWidth: 360, minHeight: 480, resizable: true,
  }
}

export interface NpcWindowRuntime {
  isTauri: () => boolean
  getByLabel: (label: string) => Promise<{ setFocus: () => Promise<void> } | null>
  create: (label: string, options: ReturnType<typeof npcWindowOptions>) => Promise<void>
  openBrowser: (url: string, label: string) => void
}

/** 同一调用方连续点击同一 NPC 时等待创建完成，避免重复创建。 */
export function createNpcWindowOpener(runtime: NpcWindowRuntime) {
  const pending = new Map<string, Promise<void>>()
  return async (npcId: string, displayName: string): Promise<void> => {
    const label = npcWindowLabel(npcId)
    if (!runtime.isTauri()) {
      runtime.openBrowser(npcWindowUrl(npcId, displayName), label)
      return
    }
    const opening = pending.get(label)
    if (opening) {
      await opening
      const existing = await runtime.getByLabel(label)
      if (existing) await existing.setFocus()
      return
    }
    const operation = (async () => {
      const existing = await runtime.getByLabel(label)
      if (existing) {
        await existing.setFocus()
        return
      }
      await runtime.create(label, npcWindowOptions(npcId, displayName))
    })()
    pending.set(label, operation)
    try {
      await operation
    } finally {
      pending.delete(label)
    }
  }
}
