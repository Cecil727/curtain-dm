import { useEffect, useState } from 'react'
import { useLocation } from 'react-router'

import { apiRequest, toApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { NpcChatPanel } from '@/components/npc/npc-chat-panel'
import { ArchiveCloseGuard } from '@/components/npc/archive-close-guard'
import { Button } from '@/components/ui/button'
import type { ArchivePolicy } from '@/lib/npc-archive-core'
import { npcWindowTitle, parseNpcWindowQuery } from '@/lib/npc-window-core'
import type { NpcSessionMessage } from '@/stores/npc-chat-core'
import { npcDisplayName } from '@/stores/prepare-core'
import { DEFAULT_NPC_PORTRAIT_STYLE } from '@/stores/settings'
import type { NpcPortraitStyle } from '@/stores/settings'

type NpcItem = components['schemas']['NpcRosterItem']
type Bootstrap = {
  item: NpcItem
  profile: string
  displayName: string
  archivePolicy: ArchivePolicy
  portraitStyle: NpcPortraitStyle
  savedMessages: NpcSessionMessage[]
} | { error: string }

/** 新 webview 的引导全部走 HTTP；主窗口的 Zustand 内存不参与。 */
export default function NpcWindowPage() {
  const { search } = useLocation()
  const [loaded, setLoaded] = useState<{ search: string; result: Bootstrap } | null>(null)
  const [attempt, setAttempt] = useState(0)
  const parsed = parseNpcWindowQuery(search)
  const result = loaded?.search === search ? loaded.result : null

  useEffect(() => {
    const query = parseNpcWindowQuery(search)
    if (query === null) return
    document.title = npcWindowTitle(query.name || 'NPC', query.scope)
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
        document.title = npcWindowTitle(displayName, query.scope)
        const session = await apiRequest('get', '/api/npc/{npcId}/session', {
          pathParams: { npcId: item.npcId }, query: { scope: query.scope }, signal: controller.signal,
        })
        if (controller.signal.aborted) return
        setLoaded({ search, result: {
          item, profile, displayName, archivePolicy: config.archivePolicy, savedMessages: session.items,
          portraitStyle: config.npcPortraitStyle ?? DEFAULT_NPC_PORTRAIT_STYLE,
        } })
      } catch (error) {
        if (!controller.signal.aborted) {
          setLoaded({ search, result: { error: 'NPC 窗口加载失败：' + toApiError(error, 'HTTP_ERROR').message } })
        }
      }
    })()
    return () => controller.abort()
  }, [search, attempt])

  if (parsed === null) return <WindowNotice error text="NPC 窗口参数无效，请从备团或开团页面重新打开。" />
  if (result === null) return <WindowNotice text="正在读取 NPC" />
  if ('error' in result) return <WindowNotice error text={result.error} onRetry={() => {
    setLoaded(null)
    setAttempt((previous) => previous + 1)
  }} />
  return <>
    <ArchiveCloseGuard npcId={result.item.npcId} profile={result.profile} scope={parsed.scope} policy={result.archivePolicy} />
    <NpcChatPanel key={result.profile + ':' + result.item.npcId + ':' + parsed.scope} item={result.item}
      displayName={result.displayName} profile={result.profile} savedMessages={result.savedMessages}
      portraitStyle={result.portraitStyle} scope={parsed.scope} />
  </>
}

function WindowNotice({ text, error = false, onRetry }: { text: string; error?: boolean; onRetry?: () => void }) {
  return <main className="bg-background flex h-dvh flex-col items-center justify-center gap-3 p-5">
    <p role={error ? 'alert' : 'status'} className={error ? 'text-destructive wrap-anywhere' : 'text-muted-foreground'}>{text}</p>
    {onRetry ? <Button type="button" variant="outline" onClick={onRetry}>重试</Button> : null}
  </main>
}
