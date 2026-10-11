import { useEffect, useRef, useState } from 'react'
import { Dialog } from 'radix-ui'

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
import type { NpcRoster } from '@/stores/prepare'
import { usePrepareStore } from '@/stores/prepare'
import { useProfilesStore } from '@/stores/profiles'

type NpcItem = NpcRoster['items'][number]

/** 只在打开时挂载；关闭/切档案卸载即丢弃消息，不创建 session。 */
export function NpcChatDialog({ item, displayName, onClose }: {
  item: NpcItem
  displayName: string
  onClose: () => void
}) {
  const [state, setState] = useState(initialNpcChatState)
  const stateRef = useRef(state)
  const [query, setQuery] = useState('')
  const [taskReady, setTaskReady] = useState(false)
  const [portrait, setPortrait] = useState<string | null>(null)
  const [portraitError, setPortraitError] = useState<string | null>(null)
  const revision = usePrepareStore((value) => value.portraitRevision[item.npcId] ?? 0)
  const epoch = useProfilesStore((value) => value.epoch)
  const openedEpoch = useRef(epoch)
  const connection = useRef<SseConnection | null>(null)
  const taskId = useRef<string | null>(null)
  const alive = useRef(true)
  const end = useRef<HTMLDivElement>(null)
  const update = (next: NpcChatState): void => {
    stateRef.current = next
    setState(next)
  }

  useEffect(() => {
    if (epoch !== openedEpoch.current) onClose()
  }, [epoch, onClose])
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
      query: { bust: String(Date.now()) + '-' + String(revision) },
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
  }, [item.npcId, item.hasPortrait, revision])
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
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose() }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50" />
        <Dialog.Content className="bg-background fixed top-1/2 left-1/2 z-50 flex max-h-[90vh] w-[min(48rem,94vw)] -translate-x-1/2 -translate-y-1/2 flex-col gap-4 rounded-xl border p-5 shadow-xl">
          <div className="flex items-start gap-3">
            {item.hasPortrait && portrait
              ? <img src={portrait} alt={displayName + '的立绘'} className="size-16 rounded-md object-cover" />
              : <div className="bg-muted text-muted-foreground flex size-16 shrink-0 items-center justify-center rounded-md text-xs" aria-label="立绘占位">暂无立绘</div>}
            <div className="min-w-0 flex-1">
              <Dialog.Title className="text-lg font-semibold">{displayName}</Dialog.Title>
              <Dialog.Description className="text-muted-foreground text-sm">0 号全知人格 · 关闭窗口后清空本次对话</Dialog.Description>
            </div>
            <Dialog.Close asChild><Button type="button" variant="outline" size="sm">关闭</Button></Dialog.Close>
          </div>
          {portraitError ? <p role="alert" className="text-destructive text-sm">{portraitError}</p> : null}
          <div role="log" aria-label="NPC 对话消息" aria-live="polite" className="min-h-32 flex-1 space-y-3 overflow-y-auto">
            {state.messages.map((message, index) => <MessageBubble key={index} message={message} />)}
            {state.busy ? <MessageBubble message={streamStateToMessage(state.stream)} streaming /> : null}
            <div ref={end} />
          </div>
          {state.error ? <p role="alert" className="text-destructive text-sm">{state.error}</p> : null}
          <form className="space-y-3" onSubmit={(event) => { event.preventDefault(); void send() }}>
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
              <span>向全知人格提问</span>
              <textarea className="min-h-20 w-full rounded-md border px-3 py-2" value={query}
                onChange={(event) => setQuery(event.target.value)} disabled={state.busy} />
            </label>
            {!npcQueryValid(query) && query !== '' ? <p className="text-destructive text-xs">问题不能为空，且最多 4000 字。</p> : null}
            <div className="flex justify-end gap-2">
              {state.busy ? <Button type="button" variant="outline" disabled={!taskReady} onClick={() => void cancel()}>停止</Button> : null}
              <Button type="submit" disabled={state.busy || !npcQueryValid(query)}>{state.busy ? '正在回答' : '发送'}</Button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
