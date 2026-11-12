import { CurtainIcon } from '@/components/ui/curtain-icon'
import { EmptyState } from '@/components/ui/empty-state'
import { useEffect, useRef, useState } from 'react'

import { Mic, Square, LoaderCircle, UserRound } from 'lucide-react'

import { useVoiceInput } from '@/hooks/use-voice-input'
import { apiRequest, connectSse, toApiError } from '@/api/client'
import type { SseConnection } from '@/api/client'
import { apiUrl } from '@/api/base'
import { MessageBubble } from '@/components/console/message-bubble'
import { Button } from '@/components/ui/button'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { streamStateToMessage } from '@/stores/console-core'
import {
  failNpcChat, initialNpcChatState, NPC_CHAT_MODES,
  npcQueryValid, reduceNpcChatEvent, setNpcChatMode, startNpcChat,
} from '@/stores/npc-chat-core'
import type { NpcChatMode, NpcChatState } from '@/stores/npc-chat-core'
import type { components } from '@/api/schema'

type NpcItem = components['schemas']['NpcRosterItem']

/** 每个窗口独立的内存对话，卸载即释放 SSE 与取消任务。 */
export function NpcChatPanel({ item, displayName }: { item: NpcItem; displayName: string }) {
  const [state, setState] = useState(initialNpcChatState)
  const stateRef = useRef(state)
  const [query, setQuery] = useState('')
  const [points, setPoints] = useState(item.points)
  const [pointsOpen, setPointsOpen] = useState(false)
  const [pointText, setPointText] = useState('')
  const [pointsBusy, setPointsBusy] = useState(false)
  const pointsPending = useRef(false)
  const [pointsError, setPointsError] = useState<string | null>(null)
  const pointValid = pointText.trim() !== '' && Array.from(pointText.trim()).length <= 400
  const [taskReady, setTaskReady] = useState(false)
  const [portrait, setPortrait] = useState<string | null>(null)
  const [portraitError, setPortraitError] = useState<string | null>(null)
  const connection = useRef<SseConnection | null>(null)
  const taskId = useRef<string | null>(null)
  const alive = useRef(true)
  const end = useRef<HTMLDivElement>(null)
  const update = (next: NpcChatState): void => {
    stateRef.current = next
    setState(next)
  }

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
      connection.current?.close()
      const activeTask = taskId.current
      if (activeTask !== null) {
        void apiRequest('post', '/api/tasks/{task_id}/cancel', {
          pathParams: { task_id: activeTask },
        }).catch(() => undefined)
      }
    }
  }, [])
  useEffect(() => {
    if (!item.hasPortrait) return
    const controller = new AbortController()
    let objectUrl: string | null = null
    void apiRequest('get', '/api/npc/{npcId}/portrait', {
      pathParams: { npcId: item.npcId },
      query: { bust: String(Date.now()) },
      responseType: 'blob', signal: controller.signal,
    }).then((blob) => {
      if (controller.signal.aborted) return
      objectUrl = URL.createObjectURL(blob)
      setPortrait(objectUrl)
      setPortraitError(null)
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setPortraitError(toApiError(error, 'HTTP_ERROR').message)
    })
    return () => {
      controller.abort()
      if (objectUrl !== null) URL.revokeObjectURL(objectUrl)
    }
  }, [item.npcId, item.hasPortrait])
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'nearest' })
  }, [state.messages, state.stream.content, state.stream.thinking])

  const sendText = async (input: string): Promise<void> => {
    const previous = stateRef.current
    const text = input.trim()
    if (previous.busy || !npcQueryValid(text)) return
    const request = {
      npcId: item.npcId, mode: previous.mode, query: text,
    }
    update(startNpcChat(previous, text))
    setQuery('')
    try {
      const created = await apiRequest('post', '/api/npc/chat', { body: request })
      if (!alive.current) {
        await apiRequest('post', '/api/tasks/{task_id}/cancel', { pathParams: { task_id: created.taskId } })
        return
      }
      taskId.current = created.taskId
      setTaskReady(true)
      connection.current = connectSse(apiUrl(`/api/tasks/${created.taskId}/events`), {
        onEvent: ({ event, data }) => {
          if (!alive.current) return
          const next = reduceNpcChatEvent(stateRef.current, event, data)
          update(next)
          if (!next.busy) {
            connection.current?.close()
            taskId.current = null
            setTaskReady(false)
          }
        },
        onError: (error) => {
          if (!alive.current) return
          if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
            update({ ...stateRef.current, error: error.message })
            return
          }
          connection.current?.close()
          update(failNpcChat(stateRef.current, error.message))
        },
      }, { events: ['thinking', 'token', 'done', 'error'] })
    } catch (error) {
      if (alive.current) update(failNpcChat(stateRef.current, toApiError(error, 'HTTP_ERROR').message))
    }
  }
  const send = (): Promise<void> => sendText(query.trim())
  const voice = useVoiceInput({
    target: { kind: 'npc', npcId: item.npcId }, disabled: state.busy,
    onText: async (text) => {
      if (!npcQueryValid(text)) throw new Error('转写文字最多 4000 字，请缩短收音。')
      await sendText(text)
    },
  })
  const voiceAlert = /不支持|失败|错误|不可用|被拒绝|接管|重启|过大|超时|未识别|无法确认/.test(voice.message)
  const changePoint = async (pointId?: string): Promise<void> => {
    if (pointsPending.current || (!pointId && !pointValid)) return
    pointsPending.current = true
    setPointsBusy(true)
    setPointsError(null)
    try {
      const result = pointId
        ? await apiRequest('delete', '/api/npc/{npcId}/points/{pointId}', {
          pathParams: { npcId: item.npcId, pointId },
        })
        : await apiRequest('post', '/api/npc/{npcId}/points', {
          pathParams: { npcId: item.npcId }, body: { text: pointText.trim() },
        })
      if (alive.current) {
        setPoints(result.points)
        if (!pointId) setPointText('')
      }
    } catch (error) {
      if (alive.current) setPointsError(toApiError(error, 'HTTP_ERROR').message)
    } finally {
      pointsPending.current = false
      if (alive.current) setPointsBusy(false)
    }
  }
  const cancel = async (): Promise<void> => {
    const activeTask = taskId.current
    if (activeTask === null) return
    try {
      await apiRequest('post', '/api/tasks/{task_id}/cancel', { pathParams: { task_id: activeTask } })
    } catch (error) {
      if (alive.current) update({ ...stateRef.current, error: toApiError(error, 'HTTP_ERROR').message })
    }
  }

  return (
    <main className="bg-background flex h-dvh min-h-0 flex-col gap-3 p-4">
      <header aria-label="NPC 身份与立绘" className="flex h-32 shrink-0 items-start gap-3">
        {item.hasPortrait && portrait
          ? <img src={portrait} alt={displayName + '的立绘'} className="h-32 w-28 shrink-0 rounded-md object-contain" onError={() => { setPortrait(null); setPortraitError('立绘加载失败') }} />
          : <div className="art-portrait-lg bg-muted text-muted-foreground flex h-32 w-28 shrink-0 items-center justify-center rounded-md text-xs" aria-label="立绘占位"><span className="art-portrait-caption">暂无立绘</span></div>}
        <div className="min-w-0 flex-1">
          <h1 className="flex items-center gap-2 text-lg font-semibold"><CurtainIcon name="npc-avatar" fallback={UserRound} />{displayName}</h1>
          <p className="text-muted-foreground text-sm">本窗口不显示历史消息；NPC 的记忆经归档卡与近期对话延续</p>
        </div>
      </header>
      {portraitError ? <p role="alert" className="text-destructive text-sm">{portraitError}</p> : null}
      {item.characterId !== 'npc-zero' ? <section className="shrink-0 space-y-2 rounded-md border p-2" aria-label="记忆点编辑">
        <Button type="button" variant="outline" aria-expanded={pointsOpen} aria-controls="npc-memory-points"
          onClick={() => setPointsOpen((open) => !open)}>记忆点（{points.length}）</Button>
        {pointsOpen ? <div id="npc-memory-points" className="space-y-2">
          <ul className="max-h-40 space-y-2 overflow-y-auto">
            {points.map((point) => <li key={point.id} className="flex items-start gap-2 text-sm">
              <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{point.text}</span>
              <Button type="button" variant="outline" disabled={pointsBusy} aria-label={'删除记忆点：' + point.text}
                onClick={() => void changePoint(point.id)}>删除</Button>
            </li>)}
          </ul>
          {points.length === 0 ? <EmptyState illustration="candidates">暂无记忆点</EmptyState> : null}
          <label className="block text-sm">添加记忆点（1..400 字）
            <textarea className="min-h-16 w-full rounded-md border px-3 py-2" value={pointText}
              disabled={pointsBusy} onChange={(event) => setPointText(event.target.value)} />
          </label>
          <Button type="button" disabled={pointsBusy || !pointValid} onClick={() => void changePoint()}>添加</Button>
          {pointText !== '' && !pointValid ? <p role="alert" className="text-destructive text-xs">记忆点不能为空，且最多 400 字。</p> : null}
          <p className="text-muted-foreground text-xs">修改从下一条消息生效。</p>
        </div> : null}
        {pointsError ? <p role="alert" className="text-destructive text-sm">{pointsError}</p> : null}
      </section> : null}
      <div role="log" aria-label="NPC 对话消息" aria-live="polite" className="min-h-0 flex-1 space-y-3 overflow-y-auto">
        {state.messages.map((message, index) => <MessageBubble key={index} message={message} />)}
        {state.busy ? <MessageBubble message={streamStateToMessage(state.stream)} streaming /> : null}
        <div ref={end} />
      </div>
      {state.error ? <p role="alert" className="text-destructive text-sm">{state.error}</p> : null}
      <form className="shrink-0 space-y-3" onSubmit={(event) => { event.preventDefault(); if (!voice.busy) void send() }}>
        <RadioGroup aria-label="对话模式" value={state.mode} className="flex flex-wrap gap-4"
          onValueChange={(value) => {
            if (NPC_CHAT_MODES.some((mode) => mode.value === value)) {
              update(setNpcChatMode(stateRef.current, value as NpcChatMode))
            }
          }}>
          {NPC_CHAT_MODES.map((mode) => <label key={mode.value} className="flex items-center gap-2 text-sm">
            <RadioGroupItem value={mode.value} />{mode.label}
          </label>)}
        </RadioGroup>
        <p className="text-muted-foreground text-xs">切换模式从下一条消息生效，保留当前历史。</p>
        <label className="block space-y-1 text-sm">
          <span>向 NPC 提问</span>
          <textarea data-testid="npc-query" aria-label="向 NPC 提问" className="min-h-20 w-full rounded-md border px-3 py-2" value={voice.busy && voice.preview !== null ? voice.preview : query}
            onChange={(event) => setQuery(event.target.value)} disabled={state.busy || voice.busy} />
        </label>
        {!npcQueryValid(query) && query !== '' ? <p role="alert" className="text-destructive text-xs">问题不能为空，且最多 4000 字。</p> : null}
        <p role={voiceAlert ? 'alert' : 'status'} aria-live="polite" data-testid="npc-voice-status"
            className={voiceAlert || voice.phase === 'recording' ? 'text-destructive text-xs' : 'text-muted-foreground text-xs'}>
          {voice.phase === 'recording' ? `● 收音中 ${voice.seconds}s / 55s；${voice.message} 停止后完成转写并发送。` : voice.message}
        </p>
        <div className="flex justify-end gap-2">
          {voice.busy ? <Button type="button" variant="ghost" data-testid="npc-voice-cancel"
            aria-label="取消语音输入" onClick={voice.close}>取消语音</Button> : null}
          <Button type="button" variant="outline" data-testid="npc-mic"
            aria-label={voice.phase === 'recording' ? '停止收音并发送' : '开启语音输入'}
            aria-pressed={voice.phase === 'recording'} aria-busy={voice.phase === 'acquiring' || voice.phase === 'transcribing'}
            disabled={state.busy || voice.phase === 'acquiring' || voice.phase === 'transcribing'} onClick={voice.toggle}>
            {voice.phase === 'acquiring' || voice.phase === 'transcribing'
              ? <LoaderCircle className="animate-spin" aria-hidden="true" />
              : voice.phase === 'recording' ? <Square aria-hidden="true" /> : <CurtainIcon name="voice-tts" fallback={Mic} />}
            {voice.phase === 'recording' ? '停止收音' : '语音输入'}
          </Button>
          {state.busy ? <Button type="button" variant="outline" disabled={!taskReady} onClick={() => void cancel()}>停止</Button> : null}
          <Button type="submit" disabled={state.busy || voice.busy || !npcQueryValid(query)}>{state.busy ? '正在回答' : '发送'}</Button>
        </div>
      </form>
    </main>
  )
}
