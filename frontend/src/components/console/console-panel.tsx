import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useRef, useState } from 'react'
import { Bot, LoaderCircle, Mic, Send, Square, UserRound } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { useVoiceInput } from '@/hooks/use-voice-input'
import { useProfilesStore } from '@/stores/profiles'
import { cn } from '@/lib/utils'
import { useConsoleStore } from '@/stores/console'
import { streamStateToMessage } from '@/stores/console-core'

import { ApiAlertDialog } from './api-alert-dialog'
import { MessageBubble } from './message-bubble'

export function ConsolePanel({
  disabled,
  profileMissing,
}: {
  disabled: boolean
  profileMissing: boolean
}) {
  const profileEpoch = useProfilesStore((state) => state.epoch)
  const messages = useConsoleStore((state) => state.messages)
  const stream = useConsoleStore((state) => state.stream)
  const taskId = useConsoleStore((state) => state.taskId)
  const hydration = useConsoleStore((state) => state.hydration)
  const profileRequired = useConsoleStore((state) => state.profileRequired)
  const error = useConsoleStore((state) => state.error)
  const send = useConsoleStore((state) => state.send)
  const cancel = useConsoleStore((state) => state.cancel)
  const dismissError = useConsoleStore((state) => state.dismissError)

  const [query, setQuery] = useState('')
  const scrollRef = useRef<HTMLDivElement>(null)
  const streaming = stream.phase === 'thinking' || stream.phase === 'streaming'
  const blocked = disabled || profileMissing || profileRequired
  const voice = useVoiceInput({
    target: { kind: 'console' }, disabled: blocked || streaming || taskId !== null || hydration === 'loading',
    scope: profileEpoch, onText: (text) => setQuery(text),
  })
  const voiceAlert = /不支持|失败|错误|不可用|被拒绝|接管|重启|过大|超时|未识别|无法确认/.test(voice.message)
  const liveMessage = streaming || taskId !== null ? streamStateToMessage(stream) : null

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight })
  }, [messages, stream, error])

  const submit = async (): Promise<void> => {
    const text = query.trim()
    if (text === '' || blocked || streaming || voice.busy) {
      return
    }
    setQuery('')
    await send(text)
  }

  return (
    <Card className="min-h-(--console-min-height) overflow-hidden">
      <CardHeader className="border-b">
        <CardTitle className="flex items-center gap-2">
          <Bot className="size-4" aria-hidden="true" />
          总控台
        </CardTitle>
      </CardHeader>
      <CardContent className="flex min-h-0 flex-1 flex-col gap-0 px-0">
        <div ref={scrollRef} className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 py-5">
          {messages.length === 0 && liveMessage === null ? (
            <EmptyState>输入规则问题或跑团指令，总控台会自动识别意图并回答。</EmptyState>
          ) : null}
          {messages.map((message, index) => (
            <div key={`${message.role}-${String(index)}`} className="flex flex-col gap-1">
              <div className="text-muted-foreground flex items-center gap-1 text-xs">
                {message.role === 'user' ? <UserRound className="size-3" /> : <Bot className="size-3" />}
                {message.role === 'user' ? '主持人' : 'AI 总控台'}
              </div>
              <MessageBubble message={message} />
            </div>
          ))}
          {liveMessage === null ? null : (
            <div className="flex flex-col gap-1">
              <div className="text-muted-foreground flex items-center gap-1 text-xs">
                <Bot className="size-3" />
                AI 总控台
              </div>
              <MessageBubble message={liveMessage} streaming />
            </div>
          )}
        </div>

        {profileMissing || profileRequired ? (
          <div className="border-border bg-muted/40 text-muted-foreground border-t px-5 py-3 text-sm">
            请先在左上角创建或选择模组档案
          </div>
        ) : null}

        {hydration === 'error' || error !== null ? (
          <div
            role="alert"
            className="border-destructive/30 bg-destructive/10 text-destructive flex items-start justify-between gap-3 border-t px-5 py-3 text-sm"
          >
            <span className="break-all">
              {error === null ? '历史会话读取失败。' : `${error.code}：${error.message}`}
            </span>
            <Button type="button" variant="ghost" size="xs" onClick={dismissError}>
              关闭
            </Button>
          </div>
        ) : null}

        <form
          className="border-t p-4"
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <div className="border-input bg-background focus-within:border-ring focus-within:ring-ring/50 flex items-end gap-2 rounded-xl border p-2 focus-within:ring-3">
            <textarea
              data-testid="console-query"
              aria-label="总控台输入"
              value={query}
              rows={2}
              disabled={blocked || voice.busy}
              placeholder={blocked ? '请先选择模组档案' : '输入问题或指令，Enter 发送，Shift+Enter 换行'}
              className="placeholder:text-muted-foreground min-h-14 flex-1 resize-none bg-transparent px-2 py-1 text-sm outline-none disabled:opacity-60"
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  void submit()
                }
              }}
            />
            <Button type="button" variant="outline" size="icon-lg"
              data-testid="console-mic" aria-label={voice.phase === 'recording' ? '停止收音并转写' : '开启语音输入'}
              aria-pressed={voice.phase === 'recording'} aria-busy={voice.phase === 'acquiring' || voice.phase === 'transcribing'}
              disabled={blocked || streaming || taskId !== null || hydration === 'loading' || voice.phase === 'acquiring' || voice.phase === 'transcribing'}
              onClick={voice.toggle}>
              {voice.phase === 'acquiring' || voice.phase === 'transcribing'
                ? <LoaderCircle className="animate-spin" aria-hidden="true" />
                : voice.phase === 'recording' ? <Square aria-hidden="true" /> : <Mic aria-hidden="true" />}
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
                disabled={blocked || voice.busy || query.trim() === '' || hydration === 'loading'}
              >
                {hydration === 'loading' ? <LoaderCircle className="animate-spin" /> : <Send />}
              </Button>
            )}
          </div>
          <p role={voiceAlert ? 'alert' : 'status'} aria-live="polite" data-testid="console-voice-status"
            className={voiceAlert || voice.phase === 'recording' ? 'text-destructive mt-2 text-xs' : 'text-muted-foreground mt-2 text-xs'}>
            {voice.phase === 'recording' ? `● 收音中 ${voice.seconds}s / 55s；点击停止后转写并落框编辑。` : voice.message}
          </p>
          {voice.busy ? <Button type="button" variant="ghost" size="xs" data-testid="console-voice-cancel"
            aria-label="取消语音输入" onClick={voice.close}>取消语音</Button> : null}
          <p className={cn('text-muted-foreground mt-2 text-xs', blocked && 'text-destructive')}>
            {blocked ? '总控台只使用当前模组档案中的会话与知识库。' : '回答由本地知识库与已配置模型共同生成。'}
          </p>
        </form>
      </CardContent>
      <ApiAlertDialog />
    </Card>
  )
}