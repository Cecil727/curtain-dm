import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useState } from 'react'
import { ChevronRight, ImagePlus, LoaderCircle, RefreshCw } from 'lucide-react'

import { apiUrl } from '@/api/base'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import { PRESET_READONLY_TEXT } from '@/stores/prepare-core'
import { usePresetStore } from '@/stores/presets'
import type { PresetCharacter, PresetGroup } from '@/stores/presets'
import { groupCountLabel, portraitHue, portraitInitial, portraitPath } from '@/stores/presets-core'

/**
 * 右下区块「预设 NPC 库（使用侧只读）」（D5R1 交接口径的只读消费）。
 *
 * 数据源 = `GET /api/presets/library`（三组 + 人物摘要），立绘直取
 * `GET /api/presets/{characterId}/portrait`（`apiUrl(portraitPath(id, revision))` 拼基址 +
 * `?v=` 版本号绕缓存）。本区块 ⛔ 无上传 / 删除 / 导入入口（管理侧在仓库管理页），
 * 且预设库是**全局数据**：⛔ 不接 `profilesStore.epoch`。
 */
export function PresetLibrarySection({ disabled }: { disabled: boolean }) {
  const phase = usePresetStore((state) => state.phase)
  const library = usePresetStore((state) => state.library)
  const errorMessage = usePresetStore((state) => state.errorMessage)
  const refreshLibrary = usePresetStore((state) => state.refreshLibrary)
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({
    community: true,
    races: true,
    custom: true,
  })

  useEffect(() => {
    if (!disabled && phase === 'idle') {
      void refreshLibrary()
    }
  }, [disabled, phase, refreshLibrary])

  return (
    <Card className="prepare-panel">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ImagePlus className="size-4" aria-hidden="true" />
          预设 NPC 库（使用侧只读）
        </CardTitle>
        <CardDescription>
          三组：经典传奇人物（社区二创）/ 经典种族预设 / 自定义预设。{PRESET_READONLY_TEXT}
        </CardDescription>
      </CardHeader>
      <CardContent role="region" aria-label="预设 NPC 库内容" tabIndex={0}
        className="prepare-panel-content flex flex-col gap-4">
        {disabled ? (
          <p className="text-muted-foreground text-sm">后端未就绪，暂不能读取预设库。</p>
        ) : (
          <>
            <div className="flex items-center gap-2">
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
            </div>

            {errorMessage === null ? null : (
              <p role="alert" className="text-destructive text-sm">{errorMessage}</p>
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
                  onToggle={(next) => {
                    setOpenGroups((state) => ({ ...state, [group.id]: next }))
                  }}
                />
              ))
            )}
          </>
        )}
      </CardContent>
    </Card>
  )
}

function PresetGroupPanel({
  group,
  open,
  onToggle,
}: {
  group: PresetGroup
  open: boolean
  onToggle: (next: boolean) => void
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
          <EmptyState illustration="preset-library">本组暂无人物。</EmptyState>
        ) : (
          group.characters.map((character) => (
            <PresetCharacterCard key={character.id} character={character} />
          ))
        )}
      </div>
    </details>
  )
}

function PresetCharacterCard({ character }: { character: PresetCharacter }) {
  const revision = usePresetStore((state) => state.portraitRevision[character.id] ?? 0)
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
      </div>
    </div>
  )
}