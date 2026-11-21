import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useRef, useState } from 'react'
import { LoaderCircle } from 'lucide-react'
import { apiRequest, toApiError } from '@/api/client'
import type { components } from '@/api/schema'
import { Button } from '@/components/ui/button'
import { ModalShell } from '@/components/profile/profile-dialogs'
import { createArchive, waitArchives } from '@/lib/npc-archive'
import type { NpcSessionScope } from '@/lib/npc-window-core'
import { submitOnEnter } from '@/lib/submit-on-enter'

type Card = components['schemas']['NpcArchiveCard']
export function NpcArchivePanel({ npcId, name, scope, onClose }: {
  npcId: string; name: string; scope: NpcSessionScope; onClose: () => void
}) {
  const [card, setCard] = useState<Card | null>(null)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [draft, setDraft] = useState<string | null>(null)
  const locked = useRef(false)
  const controller = useRef<AbortController | null>(null)
  useEffect(() => {
    const request = new AbortController()
    controller.current = request
    const { signal } = request
    void apiRequest('get', '/api/npc/{npcId}/archive', { pathParams: { npcId }, query: { scope }, signal })
      .then((result) => { if (!signal.aborted) setCard(result.card ?? null) })
      .catch((err: unknown) => { if (!signal.aborted) setError(toApiError(err, 'HTTP_ERROR').message) })
      .finally(() => { if (!signal.aborted) setBusy(false) })
    return () => request.abort()
  }, [npcId, scope])
  const mutate = async (generate: boolean) => {
    const signal = controller.current?.signal
    if (!signal || signal.aborted || locked.current || busy || (!generate && !draft?.trim())) return
    locked.current = true
    setBusy(true)
    setError(null)
    try {
      if (generate) {
        const taskId = await createArchive({ npcId, scope }, signal)
        if (!await waitArchives([taskId], signal)) throw new Error('归档任务失败或已取消，请重试')
        const result = await apiRequest('get', '/api/npc/{npcId}/archive', { pathParams: { npcId }, query: { scope }, signal })
        if (!signal.aborted) setCard(result.card ?? null)
      } else {
        const updated = await apiRequest('put', '/api/npc/{npcId}/archive', {
          pathParams: { npcId }, query: { scope }, body: { content: draft?.trim() ?? '' }, signal,
        })
        if (!signal.aborted) { setCard(updated); setDraft(null) }
      }
    } catch (err) {
      if (!signal.aborted) setError(toApiError(err, 'HTTP_ERROR').message)
    } finally {
      if (!signal.aborted) {
        locked.current = false
        setBusy(false)
      }
    }
  }
  return <ModalShell open title={`${name} · ${scope === 'prepare' ? '备团测试' : '开团实战'}归档`} onClose={() => { if (!busy) onClose() }}>
    <div className="flex max-h-(--archive-max-height) flex-col gap-3 overflow-y-auto">
      {busy ? <LoaderCircle role="status" aria-label="正在归档" className="animate-spin" /> : null}
      {error ? <p role="alert" className="text-destructive text-sm">{error}</p> : null}
      {draft === null ? card ? <p className="whitespace-pre-wrap text-sm">{card.content}</p> : <EmptyState>暂无归档会话</EmptyState>
        : <textarea aria-label="归档内容" value={draft} maxLength={4000} disabled={busy}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => submitOnEnter(event, () => { void mutate(false) })} className="min-h-52 rounded border p-2 text-sm" />}
      {card ? <dl className="text-muted-foreground text-xs">
        {(['createdAt', 'updatedAt', 'editedAt'] as const).map((field, index) => <div key={field}>
          <dt className="inline">{['创建时间', '更新时间', '手改时间'][index]}：</dt>
          <dd className="inline">{card[field] ? <time dateTime={card[field]}>{new Date(card[field]).toLocaleString('zh-CN')}</time> : '无'}</dd>
        </div>)}
      </dl> : null}
      <div className="flex justify-end gap-2">
        {draft === null ? <>
          <Button variant="outline" disabled={busy} onClick={() => setDraft(card?.content ?? '')}>编辑</Button>
          <Button disabled={busy} onClick={() => { void mutate(true) }}>再次归档</Button>
        </> : <>
          <Button variant="outline" disabled={busy} onClick={() => setDraft(null)}>取消</Button>
          <Button disabled={busy || !draft.trim()} onClick={() => { void mutate(false) }}>保存</Button>
        </>}
      </div>
    </div>
  </ModalShell>
}
