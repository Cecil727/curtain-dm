import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'

import { apiRequest } from '@/api/client'
import { usePresetStore } from '@/stores/presets'
import type { PresetCharacter } from '@/stores/presets'
import { portraitHue, portraitInitial } from '@/stores/presets-core'
import { useSettingsStore } from '@/stores/settings'
import type { NpcPortraitStyle } from '@/stores/settings'

export function PresetPortrait({ character }: { character: PresetCharacter }) {
  const revision = usePresetStore((state) => state.portraitRevision[character.id] ?? 0)
  const style = useSettingsStore((state) => state.npcPortraitStyle)
  const fallback = (
    <span
      className="text-primary-foreground flex size-12 shrink-0 items-center justify-center rounded-lg text-lg font-semibold"
      style={{ backgroundColor: `hsl(${String(portraitHue(character.name))} 55% 42%)` }}
      aria-hidden="true"
    >
      {portraitInitial(character.name)}
    </span>
  )

  if (!character.hasPortrait) return fallback

  return (
    <PresetPortraitImage
      key={`${character.id}:${style}:${revision}`}
      characterId={character.id}
      style={style}
      alt={`${character.name}立绘`}
      fallback={fallback}
    />
  )
}

function PresetPortraitImage({ characterId, style, alt, fallback }: {
  characterId: string
  style: NpcPortraitStyle
  alt: string
  fallback: ReactNode
}) {
  const [src, setSrc] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    let objectUrl: string | null = null
    // 安装版的 CSP 允许 fetch 访问本地后端，并允许 <img> 显示 blob: URL。
    void apiRequest('get', '/api/presets/{characterId}/portrait', {
      pathParams: { characterId },
      query: { style },
      cache: 'no-cache',
      responseType: 'blob',
      signal: controller.signal,
    }).then((blob) => {
      if (controller.signal.aborted) return
      objectUrl = URL.createObjectURL(blob)
      setSrc(objectUrl)
    }).catch(() => {
      // 请求失败时继续显示首字占位。
    })

    return () => {
      controller.abort()
      if (objectUrl !== null) URL.revokeObjectURL(objectUrl)
    }
  }, [characterId, style])

  if (src === null) return fallback
  return (
    <img
      src={src}
      alt={alt}
      className="size-12 shrink-0 rounded-lg object-cover"
      onError={() => setSrc(null)}
    />
  )
}
