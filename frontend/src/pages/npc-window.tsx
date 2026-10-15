import { useEffect, useState } from 'react'
import { useLocation } from 'react-router'

import { apiRequest, toApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { NpcChatPanel } from '@/components/npc/npc-chat-panel'
import { ArchiveCloseGuard } from '@/components/npc/archive-close-guard'
import type { ArchivePolicy } from '@/lib/npc-archive-core'
import { parseNpcWindowQuery } from '@/lib/npc-window-core'
import { npcDisplayName } from '@/stores/prepare-core'

type NpcItem = components['schemas']['NpcRosterItem']
type Bootstrap = { item: NpcItem; profile: string; displayName: string; archivePolicy: ArchivePolicy } | { error: string }

/** 新 webview 的引导全部走 HTTP；主窗口的 Zustand 内存不参与。 */
export default function NpcWindowPage() {
  const { search } = useLocation()
  const [loaded, setLoaded] = useState<{ search: string; result: Bootstrap } | null>(null)
  const parsed = parseNpcWindowQuery(search)
  const result = loaded?.search === search ? loaded.result : null

  useEffect(() => {
    const query = parseNpcWindowQuery(search)
    if (query === null) return
    document.title = query.name ? `对话 · ${query.name}` : 'NPC 对话'
    const controller = new AbortController()
    void (async () => {
      try {
        const profiles = await apiRequest('get', '/api/system/profiles', { signal: controller.signal })
        const roster = await apiRequest('get', '/api/npc/roster', { signal: controller.signal })
        const config = await apiRequest('get', '/api/system/config', { signal: controller.signal })
        const profile = profiles.find((row) => row.isActive)?.name
        const item = roster.state?.items.find((row) => row.npcId === query.npcId)
        if (controller.signal.aborted) return
        if (!profile || !item) {
          setLoaded({ search, result: { error: 'NPC 不存在或档案已切换' } })
          return
        }
        const displayName = npcDisplayName(item, config.showOriginalModuleName)
        document.title = `对话 · ${displayName}`
        setLoaded({ search, result: { item, profile, displayName, archivePolicy: config.archivePolicy } })
      } catch (error) {
        if (!controller.signal.aborted) {
          setLoaded({ search, result: { error: 'NPC 窗口加载失败：' + toApiError(error, 'HTTP_ERROR').message } })
        }
      }
    })()
    return () => controller.abort()
  }, [search])

  if (parsed === null) return <WindowNotice error text="缺少 NPC 标识（npcId），请从 NPC 库重新打开窗口。" />
  if (result === null) return <WindowNotice text="正在读取 NPC" />
  if ('error' in result) return <WindowNotice error text={result.error} />
  return <><ArchiveCloseGuard npcId={result.item.npcId} profile={result.profile} policy={result.archivePolicy} /><NpcChatPanel key={result.profile + ':' + result.item.npcId} item={result.item} displayName={result.displayName} /></>
}

function WindowNotice({ text, error = false }: { text: string; error?: boolean }) {
  return <main className="bg-background flex h-dvh items-center justify-center p-5">
    <p role={error ? 'alert' : 'status'} className={error ? 'text-destructive' : 'text-muted-foreground'}>{text}</p>
  </main>
}
