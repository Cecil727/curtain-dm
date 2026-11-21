import { useEffect, useRef, useState } from 'react'

import { toApiError } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { openNpcWindow } from '@/lib/npc-window'
import { usePrepareStore } from '@/stores/prepare'
import type { NpcRoster } from '@/stores/prepare'
import { npcDisplayName } from '@/stores/prepare-core'
import { useSettingsStore } from '@/stores/settings'

type NpcItem = NpcRoster['items'][number]
type NpcGroup = 'module' | 'preset'

/** 开团入口只消费当前档案已装配的 roster，预设库本身不提供可唤起的 npcId。 */
export function NpcConsolePanel({ disabled, profileMissing }: { disabled: boolean; profileMissing: boolean }) {
  const roster = usePrepareStore((state) => state.npcRoster)
  const phase = usePrepareStore((state) => state.npcRosterPhase)
  const error = usePrepareStore((state) => state.npcRosterError)
  const showOriginalModuleName = useSettingsStore((state) => state.showOriginalModuleName)
  const hydration = useSettingsStore((state) => state.hydration)
  const hydrate = useSettingsStore((state) => state.hydrateFromBackend)
  useEffect(() => {
    if (!disabled && !profileMissing && hydration === 'idle') void hydrate()
  }, [disabled, profileMissing, hydration, hydrate])
  const [selected, setSelected] = useState<Record<NpcGroup, string>>({ module: '', preset: '' })
  const [opening, setOpening] = useState(false)
  const [windowError, setWindowError] = useState<string | null>(null)
  const alive = useRef(true)
  const pending = useRef(false)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])

  const unavailable = disabled || profileMissing
  const ready = !unavailable && phase === 'ready'
  // 防御重复条目：同一 npcId 在两侧最多出现一次。
  const items = ready ? [...new Map((roster?.items ?? []).map((item) => [item.npcId, item])).values()] : []
  const groups: { kind: NpcGroup; label: string; items: NpcItem[] }[] = [
    { kind: 'module', label: '模组 NPC', items: items.filter((item) => item.origin === 'generated') },
    { kind: 'preset', label: '预设 NPC', items: items.filter((item) => item.origin === 'preset') },
  ]
  const summon = async (item: NpcItem): Promise<void> => {
    if (!ready || pending.current) return
    pending.current = true
    setOpening(true)
    setWindowError(null)
    const displayName = npcDisplayName(item, showOriginalModuleName)
    try {
      await openNpcWindow(item.npcId, displayName, 'play')
    } catch (error) {
      if (alive.current) setWindowError(toApiError(error, 'HTTP_ERROR').message)
    } finally {
      pending.current = false
      if (alive.current) setOpening(false)
    }
  }

  return (
    <Card size="sm" data-testid="npc-console-panel" aria-label="NPC 控制台" aria-busy={!unavailable && (phase === 'idle' || phase === 'loading')}>
      <CardHeader>
        <CardTitle role="heading" aria-level={2}>NPC 控制台</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {unavailable ? <p role="status" className="text-muted-foreground text-sm">
          {disabled ? '后端未就绪，NPC 控制台暂不可用。' : '请先在左上角选择或创建模组档案。'}
        </p> : null}
        {!unavailable && (phase === 'idle' || phase === 'loading') ?
          <p role="status" data-testid="npc-console-loading" className="text-muted-foreground text-sm">正在读取 NPC 名册…</p> : null}
        {!unavailable && phase === 'error' ?
          <p role="alert" data-testid="npc-console-roster-error" className="text-destructive text-sm">{error ?? 'NPC 名册读取失败，请稍后重新进入开团页。'}</p> : null}
        {ready && items.length === 0 ? <EmptyState illustration="npc-library">
          当前档案暂无已装配 NPC，请前往「备团页 → 模组 NPC 库」完成装配。
        </EmptyState> : null}
        {groups.map((group) => {
          const item = group.items.find((entry) => entry.npcId === selected[group.kind])
          return <div key={group.kind} className="space-y-2">
            <span className="text-muted-foreground block text-xs font-medium">{group.label}</span>
            <div className="flex items-center gap-2">
              <select data-testid={'npc-console-' + group.kind + '-select'} aria-label={group.label}
                className="bg-muted h-8 min-w-0 flex-1 rounded-md border px-2 text-sm disabled:opacity-50"
                disabled={!ready || opening || group.items.length === 0} value={item?.npcId ?? ''}
                onChange={(event) => {
                  setSelected((previous) => ({ ...previous, [group.kind]: event.target.value }))
                  setWindowError(null)
                }}>
                <option value="">选择人物</option>
                {group.items.map((entry) => <option key={entry.npcId} value={entry.npcId}>
                  {npcDisplayName(entry, showOriginalModuleName)}
                </option>)}
              </select>
              <Button type="button" size="sm" variant="secondary" data-testid={'npc-console-' + group.kind + '-open'}
                aria-label={'唤起' + group.label} disabled={!ready || opening || !item}
                onClick={() => { if (item) void summon(item) }}>唤起</Button>
            </div>
            {ready && group.items.length === 0 ? <p role="status" className="text-muted-foreground text-xs">
              {group.kind === 'preset' ? '暂无已装配预设 NPC，请前往「备团页 → 模组 NPC 库 → 代入预设装配」。' :
                '暂无模组 NPC，请前往「备团页 → 模组 NPC 库」完成生成装配。'}
            </p> : null}
          </div>
        })}
        {!unavailable && windowError ? <p role="alert" data-testid="npc-console-window-error" className="text-destructive text-sm">{windowError}</p> : null}
      </CardContent>
    </Card>
  )
}
