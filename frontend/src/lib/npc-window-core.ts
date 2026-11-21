/** 窗口命名、地址、参数及可注入唤起流程；不依赖 Tauri 或浏览器全局。 */
import type { components } from '../api/schema'

export type NpcSessionScope = NonNullable<components['schemas']['NpcChatRequest']['scope']>
export const NPC_SESSION_SCOPES: readonly NpcSessionScope[] = ['play', 'prepare']

export function npcWindowLabel(npcId: string, scope: NpcSessionScope): string {
  return `npc-${scope}-` + npcId.replace(/[^a-zA-Z0-9_-]/g, '-').slice(0, 48)
}

export function npcWindowUrl(npcId: string, displayName: string, scope: NpcSessionScope): string {
  return `index.html#/npc-window?npcId=${encodeURIComponent(npcId)}&name=${encodeURIComponent(displayName)}&scope=${scope}`
}

export function parseNpcWindowQuery(search: string): { npcId: string; name: string; scope: NpcSessionScope } | null {
  const params = new URLSearchParams(search)
  const npcId = params.get('npcId') ?? ''
  const scope = params.get('scope') ?? 'play'
  if (npcId.trim() === '' || (scope !== 'play' && scope !== 'prepare')) return null
  return { npcId, name: params.get('name') ?? '', scope }
}

export function npcWindowTitle(displayName: string, scope: NpcSessionScope): string {
  return `${scope === 'prepare' ? '对话测试' : '开团对话'} · ${displayName}`
}

export function npcWindowOptions(npcId: string, displayName: string, scope: NpcSessionScope) {
  return {
    url: npcWindowUrl(npcId, displayName, scope),
    title: npcWindowTitle(displayName, scope),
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
  return async (npcId: string, displayName: string, scope: NpcSessionScope): Promise<void> => {
    const label = npcWindowLabel(npcId, scope)
    if (!runtime.isTauri()) {
      runtime.openBrowser(npcWindowUrl(npcId, displayName, scope), label)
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
      await runtime.create(label, npcWindowOptions(npcId, displayName, scope))
    })()
    pending.set(label, operation)
    try {
      await operation
    } finally {
      pending.delete(label)
    }
  }
}
