import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useRef, useState } from 'react'
import { Ellipsis, UserRound } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'

import { apiRequest, toApiError } from '@/api/client'
import { NpcArchivePanel } from '@/components/npc/npc-archive-panel'
import { ModalShell } from '@/components/profile/profile-dialogs'
import { openNpcWindow } from '@/lib/npc-window'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useBackendStore } from '@/stores/backend'
import { selectBackendPhase } from '@/stores/backend-core'
import { usePrepareStore } from '@/stores/prepare'
import type { NpcRoster } from '@/stores/prepare'
import { MODULE_NPC_EMPTY_TEXT, npcDisplayName, npcDeleteDescription } from '@/stores/prepare-core'
import { buildPortraitRequest, splitDataUrl } from '@/stores/presets-core'
import { useProfilesStore } from '@/stores/profiles'
import { useSettingsStore } from '@/stores/settings'
import type { NpcPortraitStyle } from '@/stores/settings'

type NpcItem = NpcRoster['items'][number]

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : '')
    reader.onerror = () => reject(new Error('读取立绘文件失败'))
    reader.readAsDataURL(file)
  })
}

function ModuleNpcCard({ item, displayName }: { item: NpcItem; displayName: string }) {
  const revision = usePrepareStore((state) => state.portraitRevision[item.npcId] ?? 0)
  const portraitStyle = useSettingsStore((state) => state.npcPortraitStyle)
  const busy = usePrepareStore((state) => state.npcMutationId !== null)
  const uploadPortrait = usePrepareStore((state) => state.uploadNpcPortrait)
  const deleteNpc = usePrepareStore((state) => state.deleteNpc)
  const fileInput = useRef<HTMLInputElement>(null)
  const alive = useRef(true)
  const [portrait, setPortrait] = useState<{ url: string; revision: number; style: NpcPortraitStyle } | null>(null)
  const [portraitError, setPortraitError] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [archiveOpen, setArchiveOpen] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [windowError, setWindowError] = useState<string | null>(null)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false }
  }, [])
  useEffect(() => {
    if (!item.hasPortrait) return
    const controller = new AbortController()
    let objectUrl: string | null = null
    // 时间戳 + revision：重新挂载与同 NPC 重传都不复用旧响应。
    void apiRequest('get', '/api/npc/{npcId}/portrait', {
      pathParams: { npcId: item.npcId },
      query: { bust: String(Date.now()) + '-' + String(revision), style: portraitStyle },
      responseType: 'blob', signal: controller.signal,
    }).then((blob) => {
      if (controller.signal.aborted) return
      objectUrl = URL.createObjectURL(blob)
      setPortrait({ url: objectUrl, revision, style: portraitStyle })
      setPortraitError(null)
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setPortraitError(toApiError(error, 'HTTP_ERROR').message)
    })
    return () => {
      controller.abort()
      if (objectUrl !== null) URL.revokeObjectURL(objectUrl)
    }
  }, [item.npcId, item.hasPortrait, revision, portraitStyle])

  const uploadFile = async (file: File): Promise<void> => {
    setUploading(true)
    setPortraitError(null)
    try {
      const split = splitDataUrl(await readFileAsDataUrl(file))
      if (!alive.current) return
      if (split === null) {
        setPortraitError('立绘读取失败，请重新选择图片文件。')
        return
      }
      const request = buildPortraitRequest(file.size, split.mimeType, split.imageBase64)
      if (!request.ok) {
        setPortraitError(request.message)
        return
      }
      await uploadPortrait(item.npcId, request.body.imageBase64, request.body.mimeType)
    } catch (error) {
      if (alive.current) setPortraitError(toApiError(error, 'HTTP_ERROR').message)
    } finally {
      if (alive.current) setUploading(false)
    }
  }
  return (
    <li className="py-2 first:pt-0">
      <div className="flex items-center gap-3">
        {item.hasPortrait && portrait?.revision === revision && portrait.style === portraitStyle
          ? <img src={portrait.url} alt={displayName + '的立绘'} className="size-12 shrink-0 rounded-md object-cover" />
          : <div className="art-portrait-sm bg-muted flex size-12 shrink-0 items-center justify-center rounded-md" role="img" aria-label="暂无立绘">
            <UserRound className="art-empty-fallback text-muted-foreground size-5" aria-hidden="true" />
          </div>}
        <div className="min-w-0 flex-1">
          <h3 className="text-base font-semibold wrap-anywhere">{displayName}</h3>
          <p className="text-muted-foreground mt-1 text-xs">
            {item.origin === 'generated' ? '模组生成' : '预设代入'} · {String(item.points.length)} 条记忆点
          </p>
        </div>
        <Button type="button" size="sm" variant="secondary" onClick={() => {
          setWindowError(null)
          void openNpcWindow(item.npcId, displayName, 'prepare').catch((error: unknown) => {
            if (alive.current) setWindowError(toApiError(error, 'HTTP_ERROR').message)
          })
        }}>对话测试</Button>
        <input ref={fileInput} type="file" accept=".png,.jpg,.jpeg,.webp" className="sr-only"
          aria-label={displayName + '上传立绘'} disabled={busy || uploading}
          onChange={(event) => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (file) void uploadFile(file)
          }} />
        <DropdownMenu.Root>
          <DropdownMenu.Trigger asChild>
            <Button type="button" size="icon-sm" variant="ghost" aria-label={`${displayName}的更多操作`} title="更多操作">
              <Ellipsis aria-hidden="true" />
            </Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Portal>
            <DropdownMenu.Content align="end" sideOffset={4}
              className="bg-popover text-popover-foreground border-border z-50 min-w-40 rounded-lg border p-1 text-sm shadow-lg [&_[role=menuitem]]:cursor-pointer [&_[role=menuitem]]:rounded [&_[role=menuitem]]:px-3 [&_[role=menuitem]]:py-2 [&_[data-highlighted]]:bg-muted [&_[data-disabled]]:opacity-50">
              <DropdownMenu.Item onSelect={() => setArchiveOpen(true)}>查看归档会话</DropdownMenu.Item>
              <DropdownMenu.Item disabled={busy || uploading} onSelect={() => fileInput.current?.click()}>
                {uploading ? '正在上传立绘' : '上传立绘'}
              </DropdownMenu.Item>
              <DropdownMenu.Item disabled={busy || uploading} className="text-destructive"
                onSelect={() => setConfirmDelete(true)}>删除人物</DropdownMenu.Item>
              <DropdownMenu.Separator className="bg-border my-1 h-px" />
              <DropdownMenu.Label className="text-muted-foreground px-3 py-1 text-xs">
                装配于 <time dateTime={item.assembledAt}>{new Date(item.assembledAt).toLocaleString('zh-CN')}</time>
              </DropdownMenu.Label>
            </DropdownMenu.Content>
          </DropdownMenu.Portal>
        </DropdownMenu.Root>
      </div>
      {portraitError ? <p role="alert" className="text-destructive mt-2 text-sm">{portraitError}</p> : null}
      {windowError ? <p role="alert" className="text-destructive mt-2 text-sm">{windowError}</p> : null}
      {archiveOpen ? <NpcArchivePanel npcId={item.npcId} name={displayName} scope="prepare" onClose={() => setArchiveOpen(false)} /> : null}
      <ModalShell open={confirmDelete} title="删除人物" description={npcDeleteDescription(displayName)}
        danger onClose={() => { if (!busy) setConfirmDelete(false) }}>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" disabled={busy} onClick={() => setConfirmDelete(false)}>取消</Button>
          <Button type="button" variant="destructive" disabled={busy}
            onClick={() => void deleteNpc(item.npcId).then((ok) => {
              if (ok && alive.current) setConfirmDelete(false)
            })}>确认删除</Button>
        </div>
      </ModalShell>
    </li>
  )
}

/** 右上区块：档案级 NPC 库，显示名开关由全局设置回读。 */
export function ModuleNpcSection() {
  const roster = usePrepareStore((state) => state.npcRoster)
  const profile = usePrepareStore((state) => state.profile)
  const epoch = useProfilesStore((state) => state.epoch)
  const phase = usePrepareStore((state) => state.npcRosterPhase)
  const error = usePrepareStore((state) => state.npcRosterError)
  const backendReady = selectBackendPhase(useBackendStore((state) => state.snapshot)) === 'ready'
  const showOriginalModuleName = useSettingsStore((state) => state.showOriginalModuleName)
  const hydration = useSettingsStore((state) => state.hydration)
  const saving = useSettingsStore((state) => state.moduleNameSettingSaving)
  const settingError = useSettingsStore((state) => state.errorMessage)
  const hydrate = useSettingsStore((state) => state.hydrateFromBackend)
  const setShowOriginalModuleName = useSettingsStore((state) => state.setShowOriginalModuleName)
  useEffect(() => {
    if (backendReady && hydration === 'idle') void hydrate()
  }, [backendReady, hydration, hydrate])
  return (
    <Card className="prepare-panel">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle role="heading" aria-level={2}>模组 NPC 库</CardTitle>
          <Button type="button" size="xs" variant="ghost" aria-pressed={showOriginalModuleName}
            aria-label="显示原模组名"
            disabled={!backendReady || hydration !== 'ready' || saving}
            onClick={() => void setShowOriginalModuleName(!showOriginalModuleName)}>
            原模组名：{showOriginalModuleName ? '开' : '关'}
          </Button>
        </div>
      </CardHeader>
      <CardContent role="region" aria-label="模组 NPC 库内容" tabIndex={0}
        className="prepare-panel-content">
        {settingError ? <div role="alert" className="text-destructive text-sm">{settingError}
          <Button type="button" variant="outline" size="sm" disabled={!backendReady || saving} onClick={() => void hydrate()}>重读设置</Button>
        </div> : null}
        {phase === 'loading' ? <p className="text-muted-foreground text-sm">正在读取模组 NPC 库</p> : null}
        {error ? <p role="alert" className="text-destructive text-sm">{error}</p> : null}
        {roster && roster.items.length > 0 ? <ul className="divide-border/50 divide-y">
          {roster.items.map((item) => <ModuleNpcCard key={String(profile) + ':' + String(epoch) + ':' + item.npcId}
            item={item} displayName={npcDisplayName(item, showOriginalModuleName)} />)}
        </ul> : <EmptyState illustration="npc-library">{MODULE_NPC_EMPTY_TEXT}</EmptyState>}
      </CardContent>
    </Card>
  )
}
