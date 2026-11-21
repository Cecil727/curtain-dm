import { CurtainIcon } from '@/components/ui/curtain-icon'
import { EmptyState } from '@/components/ui/empty-state'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'

import { Mic, Square, LoaderCircle } from 'lucide-react'

import { useVoiceInput } from '@/hooks/use-voice-input'
import { apiRequest, connectSse, toApiError } from '@/api/client'
import type { SseConnection } from '@/api/client'
import { apiUrl } from '@/api/base'
import { MessageBubble } from '@/components/console/message-bubble'
import { MessageActions } from '@/components/console/message-actions'
import { Button } from '@/components/ui/button'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { requireLlmApi } from '@/lib/require-llm-api'
import { submitOnEnter } from '@/lib/submit-on-enter'
import { useChatDisplay } from '@/lib/chat-display'
import type { NpcSessionScope } from '@/lib/npc-window-core'
import { NpcArchivePanel } from './npc-archive-panel'
import { streamStateToMessage } from '@/stores/console-core'
import {
  failNpcChat, initialNpcChatState, latestNpcAnswer, NPC_CHAT_MODES,
  npcQueryValid, reduceNpcChatEvent, setNpcChatMode, startNpcChat,
} from '@/stores/npc-chat-core'
import type { NpcChatMode, NpcChatState, NpcSessionMessage } from '@/stores/npc-chat-core'
import type { NpcPortraitStyle } from '@/stores/settings'
import type { components } from '@/api/schema'

type NpcItem = components['schemas']['NpcRosterItem']

/** 以数据库会话初始化窗口，后续消息实时追加，卸载时释放 SSE 与任务。 */
export function NpcChatPanel({ item, displayName, profile, savedMessages, portraitStyle, scope }: {
  item: NpcItem; displayName: string; profile: string; savedMessages: readonly NpcSessionMessage[]
  portraitStyle: NpcPortraitStyle
  scope: NpcSessionScope
}) {
  const [state, setState] = useState(() => initialNpcChatState(savedMessages))
  const stateRef = useRef(state)
  const [query, setQuery] = useState('')
  const [archiveOpen, setArchiveOpen] = useState(false)
  const canEditPoints = scope === 'prepare' && item.characterId !== 'npc-zero'
  const [points, setPoints] = useState(item.points)
  const [pointsOpen, setPointsOpen] = useState(false)
  const [pointText, setPointText] = useState('')
  const [pointsBusy, setPointsBusy] = useState(false)
  const pointsPending = useRef(false)
  const [pointsError, setPointsError] = useState<string | null>(null)
  const pointValid = pointText.trim() !== '' && Array.from(pointText.trim()).length <= 400
  const [taskReady, setTaskReady] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const deletePending = useRef(false)
  const checkingApi = useRef(false)
  const [portrait, setPortrait] = useState<string | null>(null)
  const [portraitError, setPortraitError] = useState<string | null>(null)
  const connection = useRef<SseConnection | null>(null)
  const taskId = useRef<string | null>(null)
  const alive = useRef(true)
  const messageLog = useRef<HTMLDivElement>(null)
  const followLatest = useRef(true)
  const update = useCallback((next: NpcChatState): void => {
    stateRef.current = next
    setState(next)
  }, [])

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
      query: { bust: String(Date.now()), style: portraitStyle },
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
  }, [item.npcId, item.hasPortrait, portraitStyle])
  useLayoutEffect(() => {
    const log = messageLog.current
    if (log !== null && followLatest.current) log.scrollTop = log.scrollHeight
  }, [state.messages, state.stream.content, state.stream.thinking])

  const sendText = useCallback(async (input: string, retryOf?: string): Promise<void> => {
    const text = retryOf === undefined ? input.trim() : input
    if (stateRef.current.busy || checkingApi.current || deletePending.current || !npcQueryValid(text)) return
    if (retryOf !== undefined && latestNpcAnswer(stateRef.current.messages, true)?.taskId !== retryOf) return
    checkingApi.current = true
    try {
      await requireLlmApi('npc')
    } catch (error) {
      if (alive.current) update(failNpcChat(stateRef.current, toApiError(error, 'HTTP_ERROR').message))
      return
    } finally {
      checkingApi.current = false
    }
    if (!alive.current || deletePending.current) return
    const previous = stateRef.current
    const request = {
      npcId: item.npcId, mode: previous.mode, scope, query: text,
      ...(retryOf === undefined ? {} : { retryOf }),
    }
    followLatest.current = true
    update(startNpcChat(previous, text, retryOf))
    if (retryOf === undefined) setQuery('')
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
          if (!alive.current || taskId.current !== created.taskId) return
          const next = reduceNpcChatEvent(stateRef.current, event, data, created.taskId)
          update(next)
          if (!next.busy) {
            connection.current?.close()
            taskId.current = null
            setTaskReady(false)
          }
        },
        onError: (error) => {
          if (!alive.current || taskId.current !== created.taskId) return
          if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
            update({ ...stateRef.current, error: error.message })
            return
          }
          connection.current?.close()
          setTaskReady(false)
          update(failNpcChat(stateRef.current, error.message))
        },
      }, { events: ['thinking', 'token', 'done', 'error'] })
    } catch (error) {
      if (alive.current) update(failNpcChat(stateRef.current, toApiError(error, 'HTTP_ERROR').message))
    }
  }, [item.npcId, scope, update])
  const send = (): Promise<void> => sendText(query.trim())
  const voice = useVoiceInput({
    target: { kind: 'npc', npcId: item.npcId, scope }, disabled: state.busy || deleting,
    onText: async (text) => {
      if (!npcQueryValid(text)) throw new Error('转写文字最多 4000 字，请缩短收音。')
      await sendText(text)
    },
  })
  const deleteLatest = useCallback(async (targetTaskId: string) => {
    const previous = stateRef.current
    if (previous.busy || checkingApi.current || deletePending.current ||
      latestNpcAnswer(previous.messages)?.taskId !== targetTaskId) {
      throw new Error('会话已更新或正在回答，请重新确认删除。')
    }
    deletePending.current = true
    setDeleting(true)
    try {
      await apiRequest('delete', '/api/npc/{npcId}/session/latest', {
        pathParams: { npcId: item.npcId }, query: { profile, taskId: targetTaskId, scope },
      })
      if (alive.current) {
        const current = stateRef.current
        update({ ...current, messages: current.messages.filter((message) => message.taskId !== targetTaskId), error: null })
      }
    } finally {
      deletePending.current = false
      if (alive.current) setDeleting(false)
    }
  }, [item.npcId, profile, scope, update])
  const actionsDisabled = state.busy || deleting || voice.busy
  const display = useChatDisplay('npc')
  const messageBubbles = useMemo(() => {
    const latest = latestNpcAnswer(state.messages)
    const retry = latest ?? latestNpcAnswer(state.messages, true)
    return state.messages.map((message, index) => (
      <div key={`${message.taskId ?? ''}-${index}-${message.role}`}>
        <MessageBubble message={message} {...display} />
        {message.role === 'assistant' ? <MessageActions message={message}
          onRegenerate={index === retry?.answerIndex ? () => { void sendText(retry.query, retry.taskId) } : undefined}
          onDelete={index === latest?.answerIndex ? () => deleteLatest(latest.taskId) : undefined}
          affectsArchive disabled={actionsDisabled} /> : null}
      </div>
    ))
  }, [state.messages, sendText, deleteLatest, actionsDisabled, display])
  const voiceAlert = /不支持|失败|错误|不可用|被拒绝|接管|重启|过大|超时|未识别|无法确认/.test(voice.message)
  const changePoint = async (pointId?: string): Promise<void> => {
    if (!canEditPoints || pointsPending.current || (!pointId && !pointValid)) return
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
    <main className="bg-background flex h-dvh flex-col gap-2 overflow-y-auto p-3 [@media(max-height:540px)]:gap-1.5 [@media(max-height:540px)]:p-2">
      <header aria-label="NPC 身份与立绘" className="flex shrink-0 flex-col items-center gap-1.5 text-center">
        <div className="flex w-full items-center justify-between gap-2">
          <h1 className="font-heading min-w-0 text-lg font-semibold wrap-anywhere">{displayName}</h1>
          <Button type="button" size="xs" variant="ghost" disabled={actionsDisabled}
            onClick={() => setArchiveOpen(true)}>查看归档</Button>
        </div>
        <div className="flex h-[clamp(9rem,calc(45dvh-5rem),21rem)] w-full items-center justify-center">
          {item.hasPortrait && portrait
            ? <img src={portrait} alt={`${displayName}的立绘`} className="h-full w-full max-w-80 rounded-md object-contain" onError={() => { setPortrait(null); setPortraitError('立绘加载失败') }} />
            : <div className="art-portrait-lg bg-muted text-muted-foreground flex h-full w-full max-w-56 items-center justify-center rounded-md text-xs" aria-label="立绘占位"><span className="art-portrait-caption">暂无立绘</span></div>}
        </div>
        {portraitError ? <p role="alert" className="text-destructive text-sm">{portraitError}</p> : null}
      </header>
      {archiveOpen ? <NpcArchivePanel npcId={item.npcId} name={displayName} scope={scope}
        onClose={() => setArchiveOpen(false)} /> : null}
      {canEditPoints ? <section className={pointsOpen ? 'shrink-0 space-y-2 rounded-md border p-2' : 'shrink-0'} aria-label="记忆点编辑">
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
              disabled={pointsBusy} onChange={(event) => setPointText(event.target.value)}
              onKeyDown={(event) => submitOnEnter(event, () => { void changePoint() })} />
          </label>
          <Button type="button" disabled={pointsBusy || !pointValid} onClick={() => void changePoint()}>添加</Button>
          {pointText !== '' && !pointValid ? <p role="alert" className="text-destructive text-xs">记忆点不能为空，且最多 400 字。</p> : null}
          <p className="text-muted-foreground text-xs">修改从下一条消息生效。</p>
        </div> : null}
        {pointsError ? <p role="alert" className="text-destructive text-sm">{pointsError}</p> : null}
      </section> : null}
      <div ref={messageLog} role="log" aria-label="NPC 对话消息" aria-live="polite" tabIndex={0}
        className="min-h-10 flex-1 space-y-3 overflow-y-auto [@media(max-height:540px)]:min-h-6"
        onScroll={({ currentTarget: log }) => {
          followLatest.current = log.scrollHeight - log.clientHeight - log.scrollTop <= 24
        }}>
        {messageBubbles}
        {state.busy ? <MessageBubble message={streamStateToMessage(state.stream)} streaming {...display} /> : null}
      </div>
      {state.error ? <p role="alert" className="text-destructive text-sm">{state.error}</p> : null}
      <form className="shrink-0 space-y-2 [@media(max-height:540px)]:space-y-1" onSubmit={(event) => { event.preventDefault(); if (!voice.busy) void send() }}>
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
          <textarea data-testid="npc-query" aria-label="向 NPC 提问" className="min-h-16 w-full rounded-md border px-3 py-2 [@media(max-height:540px)]:min-h-12" value={voice.busy && voice.preview !== null ? voice.preview : query}
            onChange={(event) => setQuery(event.target.value)} disabled={state.busy || voice.busy}
            placeholder="Enter 发送，Shift+Enter 换行"
            onKeyDown={(event) => submitOnEnter(event, () => event.currentTarget.form?.requestSubmit())} />
        </label>
        {!npcQueryValid(query) && query !== '' ? <p role="alert" className="text-destructive text-xs">问题不能为空，且最多 4000 字。</p> : null}
        <p role={voiceAlert ? 'alert' : 'status'} aria-live="polite" data-testid="npc-voice-status"
            className={voiceAlert || voice.phase === 'recording' ? 'text-destructive text-xs' : 'text-muted-foreground text-xs empty:mb-0!'}>
          {voice.phase === 'recording' ? `● 收音中 ${voice.seconds}s / 55s；${voice.message} 停止后完成转写并发送。` : voice.message}
        </p>
        <div className="flex justify-end gap-2">
          {voice.busy ? <Button type="button" variant="ghost" data-testid="npc-voice-cancel"
            aria-label="取消语音输入" onClick={voice.close}>取消语音</Button> : null}
          <Button type="button" variant="outline" data-testid="npc-mic"
            aria-label={voice.phase === 'recording' ? '停止收音并发送' : '开启语音输入'}
            aria-pressed={voice.phase === 'recording'} aria-busy={voice.phase === 'acquiring' || voice.phase === 'transcribing'}
            disabled={state.busy || deleting || voice.phase === 'acquiring' || voice.phase === 'transcribing'} onClick={voice.toggle}>
            {voice.phase === 'acquiring' || voice.phase === 'transcribing'
              ? <LoaderCircle className="animate-spin" aria-hidden="true" />
              : voice.phase === 'recording' ? <Square aria-hidden="true" /> : <CurtainIcon name="voice-tts" fallback={Mic} />}
            {voice.phase === 'recording' ? '停止收音' : '语音输入'}
          </Button>
          {state.busy ? <Button type="button" variant="outline" disabled={!taskReady} onClick={() => void cancel()}>停止</Button> : null}
          <Button type="submit" disabled={state.busy || deleting || voice.busy || !npcQueryValid(query)}>{state.busy ? '正在回答' : '发送'}</Button>
        </div>
      </form>
    </main>
  )
}
