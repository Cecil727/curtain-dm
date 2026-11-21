import { CurtainIcon } from '@/components/ui/curtain-icon'
import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Bot, Info, LoaderCircle, Mic, Search, Send, Square, UserRound, X } from 'lucide-react'
import { Popover } from 'radix-ui'

import { Button } from '@/components/ui/button'
import { submitOnEnter } from '@/lib/submit-on-enter'
import { useChatDisplay } from '@/lib/chat-display'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useVoiceInput } from '@/hooks/use-voice-input'
import { useProfilesStore } from '@/stores/profiles'
import { useConsoleStore } from '@/stores/console'
import { CONSOLE_MAX_TURNS, latestConsoleAnswer, latestConsoleTurn, searchConsoleMessages, streamStateToMessage } from '@/stores/console-core'

import { ApiAlertDialog } from './api-alert-dialog'
import { MessageBubble } from './message-bubble'
import { MessageActions } from './message-actions'

export function ConsolePanel({
  disabled,
  profileMissing,
}: {
  disabled: boolean
  profileMissing: boolean
}) {
  const display = useChatDisplay('console')
  const profileEpoch = useProfilesStore((state) => state.epoch)
  const messages = useConsoleStore((state) => state.messages)
  const stream = useConsoleStore((state) => state.stream)
  const taskId = useConsoleStore((state) => state.taskId)
  const deleting = useConsoleStore((state) => state.deleting)
  const hydration = useConsoleStore((state) => state.hydration)
  const profileRequired = useConsoleStore((state) => state.profileRequired)
  const error = useConsoleStore((state) => state.error)
  const send = useConsoleStore((state) => state.send)
  const regenerate = useConsoleStore((state) => state.regenerate)
  const deleteLatest = useConsoleStore((state) => state.deleteLatest)
  const refreshSession = useConsoleStore((state) => state.refreshSession)
  const cancel = useConsoleStore((state) => state.cancel)
  const dismissError = useConsoleStore((state) => state.dismissError)

  const [query, setQuery] = useState('')
  const [search, setSearch] = useState('')
  const [searchScope, setSearchScope] = useState(profileEpoch)
  const keyword = searchScope === profileEpoch ? search.trim() : ''
  const visibleMessages = useMemo(() => searchConsoleMessages(messages, keyword), [messages, keyword])
  const latest = useMemo(() => latestConsoleTurn(messages), [messages])
  const deletable = useMemo(() => latestConsoleAnswer(messages), [messages])
  const scrollRef = useRef<HTMLDivElement>(null)
  const streaming = stream.phase === 'thinking' || stream.phase === 'streaming'
  const blocked = disabled || profileMissing || profileRequired
  const voice = useVoiceInput({
    target: { kind: 'console' }, disabled: blocked || streaming || deleting || taskId !== null || hydration === 'loading',
    scope: profileEpoch, onText: (text) => setQuery(text),
  })
  const voiceAlert = /不支持|失败|错误|不可用|被拒绝|接管|重启|过大|超时|未识别|无法确认/.test(voice.message)
  const liveMessage = streaming || taskId !== null ? streamStateToMessage(stream) : null

  useEffect(() => {
    if (keyword === '') scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight })
  }, [messages, stream, error, keyword])

  useEffect(() => {
    if (keyword !== '') scrollRef.current?.scrollTo({ top: 0 })
  }, [keyword])

  const submit = async (): Promise<void> => {
    const text = query.trim()
    if (text === '' || blocked || streaming || deleting || voice.busy) {
      return
    }
    if (await send(text)) setQuery((current) => current.trim() === text ? '' : current)
  }

  return (
    <Card className="min-h-0 min-w-0 overflow-hidden">
      <CardHeader className="shrink-0 border-b">
        <CardTitle role="heading" aria-level={2}>总控台</CardTitle>
        <div role="search" aria-label="总控台历史搜索" className="mt-2 flex items-center gap-2">
          <div className="border-input bg-background flex min-w-0 flex-1 items-center gap-2 rounded-lg border px-3 py-2">
            <CurtainIcon name="search" fallback={Search} className="text-muted-foreground size-4 shrink-0" />
            <input type="search" aria-label="搜索总控台会话" placeholder="搜索保留的提问和回答"
              value={searchScope === profileEpoch ? search : ''}
              onChange={(event) => { setSearch(event.target.value); setSearchScope(profileEpoch) }}
              className="placeholder:text-muted-foreground min-w-0 flex-1 bg-transparent text-sm outline-none" />
            {keyword ? <Button type="button" variant="ghost" size="icon-xs" aria-label="清除会话搜索"
              onClick={() => setSearch('')}><X aria-hidden="true" /></Button> : null}
          </div>
          <Popover.Root>
            <Popover.Trigger asChild>
              <Button type="button" variant="ghost" size="icon-sm" aria-label="会话保留说明" title="会话保留说明">
                <Info aria-hidden="true" />
              </Button>
            </Popover.Trigger>
            <Popover.Portal>
              <Popover.Content align="end" sideOffset={8}
                className="bg-popover text-popover-foreground border-border z-50 w-64 rounded-lg border p-3 text-sm shadow-lg">
                保留最近 {CONSOLE_MAX_TURNS} 轮问答，超出后自动清理最早记录。
              </Popover.Content>
            </Popover.Portal>
          </Popover.Root>
        </div>
        {keyword ? <p role="status" className="text-muted-foreground text-xs">
          匹配 {visibleMessages.filter(({ message }) => message.role === 'user').length} 轮问答
        </p> : null}
      </CardHeader>
      <CardContent className="flex min-h-0 flex-1 flex-col gap-0 overflow-hidden px-0">
        <div ref={scrollRef} role="region" aria-label="总控台对话记录" tabIndex={0}
          className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto overscroll-contain px-5 py-5">
          {keyword && visibleMessages.length === 0 ? <p className="text-muted-foreground py-4 text-sm">
            未找到包含“{keyword}”的会话记录。
          </p> : null}
          {keyword === '' && messages.length === 0 && liveMessage === null ? (
            <EmptyState>输入规则问题或跑团指令，总控台会自动识别意图并回答。</EmptyState>
          ) : null}
          {visibleMessages.map(({ message, index }) => (
            <div key={`${message.role}-${message.timestamp ?? ''}-${String(index)}`} className="flex shrink-0 flex-col gap-1">
              <div className="text-muted-foreground flex items-center gap-1 text-xs">
                {message.role === 'user' ? <UserRound className="size-3" /> : <Bot className="size-3" />}
                {message.role === 'user' ? '主持人' : 'AI 总控台'}
              </div>
              <MessageBubble message={message} {...display} />
              {message.role === 'assistant' ? <MessageActions message={message}
                onRegenerate={latest?.timestamp && index === latest.answerIndex ? () => { setSearch(''); void regenerate() } : undefined}
                onDelete={index === deletable?.answerIndex ? () => deleteLatest(deletable.timestamp) : undefined}
                disabled={blocked || streaming || deleting || taskId !== null || hydration !== 'ready' || voice.busy} /> : null}
            </div>
          ))}
          {liveMessage === null || keyword !== '' ? null : (
            <div className="flex flex-col gap-1">
              <div className="text-muted-foreground flex items-center gap-1 text-xs">
                <Bot className="size-3" />
                AI 总控台
              </div>
              <MessageBubble message={liveMessage} streaming {...display} />
            </div>
          )}
        </div>

        {profileMissing || profileRequired ? (
          <div className="border-border bg-muted/40 text-muted-foreground shrink-0 border-t px-5 py-3 text-sm">
            请先在左上角创建或选择模组档案
          </div>
        ) : null}

        {hydration === 'error' || error !== null ? (
          <div
            role="alert"
            className="border-destructive/30 bg-destructive/10 text-destructive flex shrink-0 items-start justify-between gap-3 border-t px-5 py-3 text-sm"
          >
            <span className="break-all">
              {error === null ? '历史会话读取失败。' : `${error.code}：${error.message}`}
            </span>
            {hydration === 'error' ? <Button type="button" variant="ghost" size="xs"
              onClick={() => void refreshSession()}>重试读取</Button> : null}
            <Button type="button" variant="ghost" size="xs" onClick={dismissError}>
              关闭
            </Button>
          </div>
        ) : null}

        <form
          className="shrink-0 border-t p-4"
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <div className="border-input bg-background focus-within:border-ring focus-within:ring-ring/50 flex items-end gap-2 rounded-xl border p-2 focus-within:ring-3">
            <textarea
              data-testid="console-query"
              aria-label="总控台输入"
              value={voice.busy && voice.preview !== null ? voice.preview : query}
              rows={2}
              disabled={blocked || voice.busy}
              placeholder={blocked ? '请先选择模组档案' : '输入问题或指令，Enter 发送，Shift+Enter 换行'}
              className="placeholder:text-muted-foreground min-h-14 flex-1 resize-none bg-transparent px-2 py-1 text-sm outline-none disabled:opacity-60"
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => submitOnEnter(event, () => event.currentTarget.form?.requestSubmit())}
            />
            <Button type="button" variant="outline" size="icon-lg"
              data-testid="console-mic" aria-label={voice.phase === 'recording' ? '停止收音并转写' : '开启语音输入'}
              aria-pressed={voice.phase === 'recording'} aria-busy={voice.phase === 'acquiring' || voice.phase === 'transcribing'}
              disabled={blocked || streaming || deleting || taskId !== null || hydration === 'loading' || voice.phase === 'acquiring' || voice.phase === 'transcribing'}
              onClick={voice.toggle}>
              {voice.phase === 'acquiring' || voice.phase === 'transcribing'
                ? <LoaderCircle className="animate-spin" aria-hidden="true" />
                : voice.phase === 'recording' ? <Square aria-hidden="true" /> : <CurtainIcon name="voice-tts" fallback={Mic} />}
            </Button>
            {streaming || taskId !== null ? (
              <Button
                type="button"
                variant="outline"
                size="icon-lg"
                aria-label="停止生成"
                onClick={() => void cancel()}
              >
                <Square className="size-4" />
              </Button>
            ) : (
              <Button
                type="submit"
                size="icon-lg"
                aria-label="发送"
                disabled={blocked || deleting || voice.busy || query.trim() === '' || hydration === 'loading'}
              >
                {hydration === 'loading' ? <LoaderCircle className="animate-spin" /> : <Send />}
              </Button>
            )}
          </div>
          <p role={voiceAlert ? 'alert' : 'status'} aria-live="polite" data-testid="console-voice-status"
            className={voiceAlert || voice.phase === 'recording' ? 'text-destructive mt-2 text-xs' : 'text-muted-foreground mt-2 text-xs empty:mt-0'}>
            {voice.phase === 'recording' ? `● 收音中 ${voice.seconds}s / 55s；${voice.message} 停止后可编辑。` : voice.message}
          </p>
          {voice.busy ? <Button type="button" variant="ghost" size="xs" data-testid="console-voice-cancel"
            aria-label="取消语音输入" onClick={voice.close}>取消语音</Button> : null}
        </form>
      </CardContent>
      <ApiAlertDialog />
    </Card>
  )
}
