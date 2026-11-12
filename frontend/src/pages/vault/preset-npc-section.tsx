import { CurtainIcon } from '@/components/ui/curtain-icon'
import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useRef, useState } from 'react'
import { ChevronRight, ImagePlus, LoaderCircle, RefreshCw, Trash2, Upload } from 'lucide-react'

import { apiUrl } from '@/api/base'
import { ModalShell } from '@/components/profile/profile-dialogs'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import { usePresetStore } from '@/stores/presets'
import type { PresetCharacter, PresetGroup } from '@/stores/presets'
import {
  buildImportRequest,
  buildPortraitRequest,
  groupCountLabel,
  portraitHue,
  portraitInitial,
  portraitPath,
  splitDataUrl,
} from '@/stores/presets-core'

/** 文件 → data URL（立绘内容式上传；⛔ 不用 FormData / multipart）。 */
function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      resolve(typeof reader.result === 'string' ? reader.result : '')
    }
    reader.onerror = () => {
      reject(new Error('读取文件失败'))
    }
    reader.readAsDataURL(file)
  })
}

/**
 * 全局预设 NPC 库（D5R1）：三组折叠（社区二创 / 经典种族预设 / 自定义预设）
 * + 逐人物【上传立绘】【删除】+ 【上传新预设人物.json】。
 *
 * 全局数据口径：本区块 ⛔ 不接 `profilesStore.epoch`（预设库不随档案切换变化）。
 */
export function PresetNpcSection({ disabled }: { disabled: boolean }) {
  const phase = usePresetStore((state) => state.phase)
  const library = usePresetStore((state) => state.library)
  const errorCode = usePresetStore((state) => state.errorCode)
  const errorMessage = usePresetStore((state) => state.errorMessage)
  const notice = usePresetStore((state) => state.notice)
  const importing = usePresetStore((state) => state.importing)
  const refreshLibrary = usePresetStore((state) => state.refreshLibrary)
  const importCharacter = usePresetStore((state) => state.importCharacter)
  const reportLocalError = usePresetStore((state) => state.reportLocalError)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({
    community: true,
    races: true,
    custom: true,
  })
  const [pendingDelete, setPendingDelete] = useState<PresetCharacter | null>(null)
  const [uploadingId, setUploadingId] = useState<string | null>(null)

  useEffect(() => {
    if (!disabled && phase === 'idle') {
      void refreshLibrary()
    }
  }, [disabled, phase, refreshLibrary])

  const handleImportFile = async (file: File): Promise<void> => {
    try {
      const text = await file.text()
      const request = buildImportRequest(file.name, file.size, text)
      if (!request.ok) {
        reportLocalError(request.message)
        return
      }
      const ok = await importCharacter(request.body.contentJson)
      if (ok) {
        setOpenGroups((state) => ({ ...state, custom: true }))
      }
    } catch {
      reportLocalError('读取文件失败，请重新选择 JSON 文件。')
    }
  }

  const handlePortraitFile = async (character: PresetCharacter, file: File): Promise<void> => {
    setUploadingId(character.id)
    try {
      const dataUrl = await readFileAsDataUrl(file)
      const split = splitDataUrl(dataUrl)
      if (split === null) {
        reportLocalError('立绘读取失败，请重新选择图片文件。')
        return
      }
      const request = buildPortraitRequest(file.size, split.mimeType, split.imageBase64)
      if (!request.ok) {
        reportLocalError(request.message)
        return
      }
      const upload = usePresetStore.getState().uploadPortrait
      await upload(character.id, request.body.imageBase64, request.body.mimeType)
    } catch {
      reportLocalError('读取立绘文件失败，请重试。')
    } finally {
      setUploadingId(null)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ImagePlus className="size-4" aria-hidden="true" />
          全局预设 NPC 库
        </CardTitle>
        <CardDescription>
          三组来源：经典传奇人物（社区二创）/ 经典种族预设 / 自定义预设。逐人物可上传立绘、删除；
          导入 chara_card_v2 JSON 只进自定义组。本库为全局数据，不随模组档案切换变化。
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {disabled ? (
          <p className="text-muted-foreground text-sm">后端未就绪，暂不能读取预设库。</p>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <input
                ref={fileInputRef}
                type="file"
                accept=".json"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files?.[0]
                  event.target.value = ''
                  if (file !== undefined) {
                    void handleImportFile(file)
                  }
                }}
              />
              <Button
                type="button"
                size="sm"
                disabled={importing || uploadingId !== null}
                onClick={() => fileInputRef.current?.click()}
              >
                {importing ? <LoaderCircle className="animate-spin" /> : <CurtainIcon name="upload" fallback={Upload} />}
                上传新预设人物.json
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={phase === 'loading'}
                onClick={() => void refreshLibrary()}
              >
                <RefreshCw className={phase === 'loading' ? 'animate-spin' : undefined} />
                刷新
              </Button>
              <span className="text-muted-foreground text-xs">
                chara_card_v2 兼容：JSON ≤ 1 MB，立绘 ≤ 5 MB（png / jpeg / webp）。
              </span>
            </div>

            {errorMessage === null ? null : (
              <div
                role="alert"
                className="border-destructive/40 bg-destructive/10 text-destructive flex flex-col gap-1 rounded-lg border px-4 py-3 text-sm"
              >
                <span className="font-medium">预设库操作失败</span>
                <span className="break-all">{errorMessage}</span>
                {errorCode === null ? null : (
                  <span className="text-xs opacity-80">错误码：{errorCode}</span>
                )}
              </div>
            )}

            {notice === null ? null : (
              <div
                role="status"
                className="border-border bg-muted/30 text-muted-foreground rounded-lg border px-4 py-3 text-sm"
              >
                {notice}
              </div>
            )}

            {library === null ? (
              <p className="text-muted-foreground flex items-center gap-2 text-sm">
                {phase === 'loading' ? (
                  <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
                ) : null}
                {phase === 'loading' ? '正在读取预设库…' : '预设库暂不可用，请点击「刷新」重试。'}
              </p>
            ) : (
              library.groups.map((group) => (
                <PresetGroupPanel
                  key={group.id}
                  group={group}
                  open={openGroups[group.id] ?? false}
                  uploadingId={uploadingId}
                  onToggle={(next) => {
                    setOpenGroups((state) => ({ ...state, [group.id]: next }))
                  }}
                  onPortraitFile={handlePortraitFile}
                  onRequestDelete={setPendingDelete}
                />
              ))
            )}
          </>
        )}
      </CardContent>

      <ModalShell
        open={pendingDelete !== null}
        danger
        title="删除预设人物"
        description={
          pendingDelete === null
            ? undefined
            : `将删除「${pendingDelete.name}」及其立绘文件，删除后重启不会恢复。`
        }
        onClose={() => setPendingDelete(null)}
      >
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={() => setPendingDelete(null)}>
            取消
          </Button>
          <Button
            type="button"
            variant="destructive"
            onClick={() => {
              const target = pendingDelete
              if (target === null) {
                return
              }
              setPendingDelete(null)
              void usePresetStore.getState().deleteCharacter(target.id)
            }}
          >
            <Trash2 />
            确认删除
          </Button>
        </div>
      </ModalShell>
    </Card>
  )
}

function PresetGroupPanel({
  group,
  open,
  uploadingId,
  onToggle,
  onPortraitFile,
  onRequestDelete,
}: {
  group: PresetGroup
  open: boolean
  uploadingId: string | null
  onToggle: (next: boolean) => void
  onPortraitFile: (character: PresetCharacter, file: File) => Promise<void>
  onRequestDelete: (character: PresetCharacter) => void
}) {
  return (
    <details
      open={open}
      onToggle={(event) => onToggle(event.currentTarget.open)}
      className="rounded-xl border"
    >
      <summary className="hover:bg-muted/50 flex cursor-pointer list-none items-center gap-2 rounded-xl px-3 py-2.5 text-sm font-medium">
        <ChevronRight
          className={cn('size-4 transition-transform', open && 'rotate-90')}
          aria-hidden="true"
        />
        {group.title}
        <span className="text-muted-foreground text-xs font-normal">
          {groupCountLabel(group.count)}
        </span>
      </summary>

      <div className="flex flex-col gap-3 px-3 pb-3">
        {group.disclaimer === null ? null : (
          <p className="border-border bg-muted/30 text-muted-foreground rounded-lg border px-3 py-2 text-xs leading-5">
            {group.disclaimer}
          </p>
        )}

        {group.characters.length === 0 ? (
          <EmptyState illustration="preset-library" hint="导入 chara_card_v2 JSON 会进入「自定义预设」组。">
            本组暂无人物。
          </EmptyState>
        ) : (
          group.characters.map((character) => (
            <PresetCharacterCard
              key={character.id}
              character={character}
              uploading={uploadingId === character.id}
              onPortraitFile={onPortraitFile}
              onRequestDelete={onRequestDelete}
            />
          ))
        )}
      </div>
    </details>
  )
}

function PresetCharacterCard({
  character,
  uploading,
  onPortraitFile,
  onRequestDelete,
}: {
  character: PresetCharacter
  uploading: boolean
  onPortraitFile: (character: PresetCharacter, file: File) => Promise<void>
  onRequestDelete: (character: PresetCharacter) => void
}) {
  const revision = usePresetStore((state) => state.portraitRevision[character.id] ?? 0)
  const pending = usePresetStore((state) => state.busyCharacterId === character.id)
  const src = character.hasPortrait ? apiUrl(portraitPath(character.id, revision)) : null
  const hue = portraitHue(character.name)

  return (
    <div className="flex items-start gap-3 rounded-xl border px-3 py-2.5">
      {src === null ? (
        <span
          className="text-primary-foreground flex size-12 shrink-0 items-center justify-center rounded-lg text-lg font-semibold"
          style={{ backgroundColor: `hsl(${String(hue)} 55% 42%)` }}
          aria-hidden="true"
        >
          {portraitInitial(character.name)}
        </span>
      ) : (
        <img
          src={src}
          alt={`${character.name}立绘`}
          className="size-12 shrink-0 rounded-lg object-cover"
        />
      )}

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium">{character.name}</span>
          {character.builtin ? (
            <span className="text-muted-foreground rounded-full border px-2 py-0.5 text-2xs">
              {character.note?.startsWith('占位数据') ? '内置占位' : '内置预设'}
            </span>
          ) : null}
          {character.source === 'import' ? (
            <span className="text-muted-foreground rounded-full border px-2 py-0.5 text-2xs">
              自定义导入
            </span>
          ) : null}
        </div>

        <p className="text-muted-foreground mt-1 line-clamp-2 text-xs leading-5">
          {character.description === '' ? '（无描述）' : character.description}
        </p>
        {character.note === null ? null : (
          <p className="text-muted-foreground mt-1 text-2xs">{character.note}</p>
        )}

        <div className="mt-2 flex flex-wrap items-center gap-2">
          <label
            className={cn(
              'border-input bg-background hover:bg-muted inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors',
              (uploading || pending) && 'pointer-events-none opacity-50',
            )}
          >
            {uploading ? <LoaderCircle className="size-3.5 animate-spin" /> : <ImagePlus className="size-3.5" />}
            上传立绘
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              className="sr-only"
              disabled={uploading || pending}
              onChange={(event) => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file !== undefined) {
                  void onPortraitFile(character, file)
                }
              }}
            />
          </label>

          <Button
            type="button"
            variant="destructive"
            size="sm"
            disabled={uploading || pending}
            onClick={() => onRequestDelete(character)}
          >
            <Trash2 />
            删除
          </Button>
        </div>
      </div>
    </div>
  )
}