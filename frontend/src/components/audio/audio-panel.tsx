import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useState, type MouseEvent } from 'react'

import { isPlainLinkClick, openExternalUrl } from '@/lib/external-link'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useAudioStore } from '@/stores/audio'
import { tagsFor } from '@/stores/audio-core'

export function AudioPanel({ disabled = false }: { disabled?: boolean }) {
  const audio = useAudioStore()
  const [linkError, setLinkError] = useState<string | null>(null)
  function openLink(event: MouseEvent<HTMLAnchorElement>, url: string) {
    if (!isPlainLinkClick(event)) return
    event.preventDefault()
    setLinkError(null)
    void openExternalUrl(url).catch(() => {
      setLinkError('无法打开系统浏览器，请复制链接后手动打开。')
    })
  }
  const refresh = audio.refresh
  useEffect(() => {
    if (!disabled) void refresh()
  }, [disabled, refresh])
  const busy = disabled || audio.loading || audio.searching
  const tags = tagsFor(audio.presets, audio.category)

  return (
    <Card size="sm">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle role="heading" aria-level={2}>配乐</CardTitle>
          {audio.presets ? <span className="text-muted-foreground text-xs"
            title={`${audio.presets.library.version} · 曲名链接在浏览器中打开`}>{audio.presets.library.cardTotal} 首</span> : null}
        </div>
      </CardHeader>
      <CardContent className="flex flex-col gap-3 text-xs">
        {linkError ? <p role="alert" className="text-destructive">{linkError}</p> : null}
        {audio.loading ? <p role="status">正在加载曲库</p> : null}
        <div className="flex flex-wrap gap-1" aria-label="曲库类别">
          {audio.presets?.presets.map((preset) => (
            <Button key={preset.category} size="xs" disabled={busy}
              aria-pressed={audio.category === preset.category}
              variant={audio.category === preset.category ? 'secondary' : 'ghost'}
              className="aria-pressed:font-semibold"
              onClick={() => void audio.selectCategory(preset.category)}>{preset.category}</Button>
          ))}
        </div>
        <div className="flex max-h-40 flex-wrap gap-1 overflow-y-auto" aria-label="二级标签">
          {tags.map((tag) => (
            <Button key={tag} size="xs" disabled={busy}
              aria-pressed={audio.tagL2 === tag}
              variant={audio.tagL2 === tag ? 'secondary' : 'ghost'}
              onClick={() => void audio.selectTag(audio.tagL2 === tag ? null : tag)}>{tag}</Button>
          ))}
        </div>
        <form className="flex flex-col gap-2" onSubmit={(event) => { event.preventDefault(); void audio.search() }}>
          <label htmlFor="audio-free-text" className="sr-only">补充配乐风格</label>
          <input id="audio-free-text" className="border-input bg-background w-full rounded-md border px-2 py-2"
            maxLength={200} placeholder="补充风格（可选）" title="例如：更阴暗一点带女声吟唱"
            value={audio.freeText} disabled={busy}
            onChange={(event) => audio.setFreeText(event.target.value)} />
          <Button size="sm" disabled={busy || audio.category === ''} type="submit">
            {audio.searching ? '正在检索' : '检索配乐'}
          </Button>
        </form>
        {audio.error ? <div role="alert" className="text-destructive flex flex-col gap-2">
          <p>{audio.error}</p>
          {audio.presets === null ? <Button size="xs" variant="outline" disabled={busy}
            onClick={() => void refresh()}>重试加载</Button> : null}
        </div> : null}
        {audio.searching ? <p role="status">正在匹配音乐，请稍候</p> : null}
        {audio.result?.rewrite ? <p className="text-muted-foreground">
          特征：{audio.result.rewrite.featureWords.join('、')}
        </p> : null}
        {audio.result ? <div className="flex flex-col gap-3" aria-live="polite">
          {audio.result.fallback.items.length > 0 ? <div className="flex flex-wrap items-center gap-2">
            {audio.result.fallback.items.map((item) => (
              <Button key={item.searchUrl} asChild size="xs" variant="outline">
                <a href={item.searchUrl} target="_blank" rel="noreferrer"
                  title="在系统浏览器搜索，站外结果的可用性和授权由站点决定"
                  onClick={(event) => openLink(event, item.searchUrl)}>{item.name}</a>
              </Button>
            ))}
            {audio.result.fallback.triggered && audio.result.tracks.length > 0
              ? <p className="text-muted-foreground">{audio.result.fallback.notice}</p> : null}
          </div> : null}
          {audio.result.tracks.length === 0 ? <EmptyState>库内暂无匹配曲目。</EmptyState> : (
            <ul className="flex max-h-96 flex-col gap-3 overflow-y-auto" aria-label="曲库结果">
              {audio.result.tracks.map((track) => <li key={track.seq} className="flex flex-col gap-1">
                <a href={track.url} target="_blank" rel="noreferrer" className="text-primary underline"
                  onClick={(event) => openLink(event, track.url)}>{track.title}</a>
                <p className="text-muted-foreground">{track.author || '作者未标注'} · {track.duration || '时长未标注'}</p>
                <p className="text-muted-foreground">{track.features}</p>
              </li>)}
            </ul>
          )}
        </div> : null}
      </CardContent>
    </Card>
  )
}
