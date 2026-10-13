import { useEffect, useRef, useState } from 'react'

import { apiRequest, connectSse, toApiError } from '@/api/client'
import type { SseConnection } from '@/api/client'
import { apiUrl } from '@/api/base'
import { MessageBubble } from '@/components/console/message-bubble'
import { Button } from '@/components/ui/button'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { streamStateToMessage } from '@/stores/console-core'
import {
  boundedHistory, failNpcChat, initialNpcChatState, NPC_CHAT_MODES,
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

  const send = async (): Promise<void> => {
    const previous = stateRef.current
    if (previous.busy || !npcQueryValid(query)) return
    const text = query.trim()
    const request = {
      npcId: item.npcId, mode: previous.mode, query: text,
      history: boundedHistory(previous.messages),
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
      <header className="flex h-32 shrink-0 items-start gap-3">
        {item.hasPortrait && portrait
          ? <img src={portrait} alt={displayName + '的立绘'} className="h-32 w-28 shrink-0 rounded-md object-contain" onError={() => { setPortrait(null); setPortraitError('立绘加载失败') }} />
          : <div className="bg-muted text-muted-foreground flex h-32 w-28 shrink-0 items-center justify-center rounded-md text-xs" aria-label="立绘占位">暂无立绘</div>}
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold">{displayName}</h1>
          <p className="text-muted-foreground text-sm">关闭窗口后清空本次对话</p>
        </div>
      </header>
      {portraitError ? <p role="alert" className="text-destructive text-sm">{portraitError}</p> : null}
      <div role="log" aria-label="NPC 对话消息" aria-live="polite" className="min-h-0 flex-1 space-y-3 overflow-y-auto">
        {state.messages.map((message, index) => <MessageBubble key={index} message={message} />)}
        {state.busy ? <MessageBubble message={streamStateToMessage(state.stream)} streaming /> : null}
        <div ref={end} />
      </div>
      {state.error ? <p role="alert" className="text-destructive text-sm">{state.error}</p> : null}
      <form className="shrink-0 space-y-3" onSubmit={(event) => { event.preventDefault(); void send() }}>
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
          <textarea className="min-h-20 w-full rounded-md border px-3 py-2" value={query}
            onChange={(event) => setQuery(event.target.value)} disabled={state.busy} />
        </label>
        {!npcQueryValid(query) && query !== '' ? <p className="text-destructive text-xs">问题不能为空，且最多 4000 字。</p> : null}
        <div className="flex justify-end gap-2">
          {state.busy ? <Button type="button" variant="outline" disabled={!taskReady} onClick={() => void cancel()}>停止</Button> : null}
          <Button type="submit" disabled={state.busy || !npcQueryValid(query)}>{state.busy ? '正在回答' : '发送'}</Button>
        </div>
      </form>
    </main>
  )
}
