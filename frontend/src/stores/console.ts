/** 档案级总控台：历史恢复、100 轮保留、流式生成与最新回答重试。 */
import { create } from 'zustand'

import { apiRequest, connectSse, toApiError } from '@/api/client'
import { apiUrl } from '@/api/base'
import type { SseConnection } from '@/api/client'
import { requireLlmApi } from '@/lib/require-llm-api'
import {
  displayMessageText, initialStreamState, isRedAlertCode, latestConsoleAnswer, latestConsoleTurn,
  normalizeSessionMessages, reduceStreamEvent, streamStateToMessage, trimConsoleMessages,
} from './console-core.ts'
import type { ConsoleMessage, ConsoleStreamState } from './console-core.ts'
import { isProfileRequiredError } from './profiles-core.ts'

export interface ConsoleError { code: string; message: string }
export type ConsoleHydration = 'idle' | 'loading' | 'ready' | 'error'
export interface ConsoleStore {
  profile: string | null
  messages: ConsoleMessage[]
  hydration: ConsoleHydration
  profileRequired: boolean
  stream: ConsoleStreamState
  taskId: string | null
  deleting: boolean
  error: ConsoleError | null
  alertOpen: boolean
  alertMessage: string
  ensureProfile: (profile: string | null, epoch: number) => void
  refreshSession: () => Promise<void>
  send: (query: string, retryOf?: string) => Promise<boolean>
  regenerate: () => Promise<void>
  deleteLatest: (timestamp: string) => Promise<void>
  cancel: () => Promise<void>
  reset: () => void
  dismissError: () => void
  dismissAlert: () => void
}

let activeScope: string | null = null
let requestVersion = 0
let connection: SseConnection | null = null
let cancelStreamPublish: (() => void) | null = null
function closeConnection(): void {
  cancelStreamPublish?.()
  cancelStreamPublish = null
  connection?.close()
  connection = null
}
function errorOf(error: unknown): ConsoleError {
  const parsed = toApiError(error, 'HTTP_ERROR')
  return { code: parsed.code, message: parsed.message }
}

export const useConsoleStore = create<ConsoleStore>()((set, get) => ({
  profile: null, messages: [], hydration: 'idle', profileRequired: false,
  stream: initialStreamState(), taskId: null, deleting: false, error: null, alertOpen: false,
  alertMessage: 'API配置不可用，请前往仓库管理页面检查',

  ensureProfile: (profile, epoch) => {
    const nextScope = profile === null ? null : `${profile}\u0000${epoch}`
    if (nextScope === activeScope) return
    activeScope = nextScope
    requestVersion += 1
    closeConnection()
    set({ profile, messages: [], hydration: profile === null ? 'idle' : 'loading',
      profileRequired: false, stream: initialStreamState(), taskId: null, deleting: false,
      error: null, alertOpen: false })
    if (profile !== null) void get().refreshSession()
  },

  refreshSession: async () => {
    if (get().deleting) return
    const scope = activeScope
    const version = requestVersion
    if (get().profile === null) {
      set({ messages: [], hydration: 'idle', profileRequired: true })
      return
    }
    set({ hydration: 'loading' })
    try {
      const raw = await apiRequest('get', '/api/console/session')
      if (scope !== activeScope || version !== requestVersion) return
      set({ messages: trimConsoleMessages(normalizeSessionMessages(raw)), hydration: 'ready',
        profileRequired: false, error: null })
    } catch (error) {
      if (scope !== activeScope || version !== requestVersion) return
      const parsed = toApiError(error, 'HTTP_ERROR')
      if (isProfileRequiredError(parsed)) {
        set({ messages: [], hydration: 'ready', profileRequired: true, error: null })
      } else { set({ hydration: 'error', error: errorOf(parsed) }) }
    }
  },

  send: async (query, retryOf) => {
    const text = query.trim()
    if (text === '' || get().profile === null || get().hydration !== 'ready' || get().deleting ||
      get().taskId !== null || ['thinking', 'streaming'].includes(get().stream.phase)) return false
    const previousMessages = get().messages
    const latest = latestConsoleTurn(previousMessages)
    if (retryOf !== undefined && (latest?.timestamp !== retryOf || latest.query !== text)) return false
    const scope = activeScope
    const version = ++requestVersion
    const current = () => scope === activeScope && version === requestVersion
    const userMessage: ConsoleMessage = {
      role: 'user', content: text, thinking: null, references: [], intent: null,
      placeholder: false, message: null, finishReason: null, aborted: false,
      timestamp: new Date().toISOString(),
    }
    const baseMessages = retryOf === undefined
      ? trimConsoleMessages([...previousMessages, userMessage]) : previousMessages.slice(0, -1)
    const fail = (error: unknown) => {
      if (!current()) return
      closeConnection()
      const parsed = errorOf(error)
      set({ ...(retryOf === undefined ? {} : { messages: previousMessages }),
        stream: initialStreamState(), taskId: null, error: parsed,
        alertOpen: isRedAlertCode(parsed.code) })
    }
    let submitted = false
    set({ stream: { ...initialStreamState(), phase: 'thinking' },
      taskId: null, error: null, alertOpen: false })
    try {
      await requireLlmApi('play')
      if (!current()) return false
      set({ messages: baseMessages })
      submitted = true
      const created = await apiRequest('post', '/api/console/chat', {
        body: { query: text, topK: 8, ...(retryOf === undefined ? {} : { retryOf }) },
      })
      if (!current()) return submitted
      set({ taskId: created.taskId })
      closeConnection()
      // 每个 delta 仍完整归约，但最多每 80ms 通知一次 React。终局不等待定时器。
      let accumulated = get().stream
      let publishTimer: ReturnType<typeof setTimeout> | null = null
      let terminal = false
      cancelStreamPublish = () => {
        terminal = true
        if (publishTimer !== null) clearTimeout(publishTimer)
        publishTimer = null
      }
      connection = connectSse(apiUrl(`/api/tasks/${created.taskId}/events`), {
        onOpen: () => { if (current()) set({ error: null }) },
        onEvent: ({ event, data }) => {
          if (!current() || terminal) return
          const next = reduceStreamEvent(accumulated, event, data)
          accumulated = next
          if (event === 'done') {
            closeConnection()
            set({ messages: retryOf !== undefined && next.aborted ? previousMessages
              : trimConsoleMessages([...baseMessages, streamStateToMessage(next)]),
              stream: initialStreamState(), taskId: null, hydration: 'loading' })
            // 回读 canonical 历史，获取后端 timestamp，避免过期刷新覆盖新轮次。
            void get().refreshSession()
          } else if (event === 'error') {
            fail({ errorCode: next.errorCode ?? 'HTTP_ERROR', message: next.errorMessage ?? '未知错误' })
          } else if (publishTimer === null) {
            publishTimer = setTimeout(() => {
              publishTimer = null
              if (current() && !terminal) set({ stream: accumulated })
            }, 80)
          }
        },
        onError: (error) => {
          if (!current()) return
          if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
            set({ error: errorOf(error) })
          } else { fail(error) }
        },
      }, { events: ['thinking', 'token', 'done', 'error'] })
    } catch (error) {
      if (!current()) return submitted
      const parsed = toApiError(error, 'HTTP_ERROR')
      if (isProfileRequiredError(parsed)) {
        set({ messages: previousMessages, stream: initialStreamState(), taskId: null,
          profileRequired: true, error: null })
      } else { fail(parsed) }
    }
    return submitted
  },

  regenerate: async () => {
    const latest = latestConsoleTurn(get().messages)
    if (latest?.timestamp) await get().send(latest.query, latest.timestamp)
  },

  deleteLatest: async (timestamp) => {
    const { profile, messages, hydration, taskId, stream, deleting } = get()
    const latest = latestConsoleAnswer(messages)
    if (!profile || hydration !== 'ready' || taskId !== null || deleting ||
      ['thinking', 'streaming'].includes(stream.phase) || latest?.timestamp !== timestamp) {
      throw new Error('会话已更新或正在回答，请重新确认删除。')
    }
    const scope = activeScope
    const version = ++requestVersion
    set({ deleting: true })
    try {
      await apiRequest('delete', '/api/console/session/latest', { query: { profile, timestamp } })
      if (scope === activeScope && version === requestVersion) {
        const index = latest.answerIndex
        set({ messages: [...messages.slice(0, index - 1), ...messages.slice(index + 1)], error: null })
      }
    } finally {
      if (scope === activeScope && version === requestVersion) set({ deleting: false })
    }
  },

  cancel: async () => {
    const taskId = get().taskId
    const scope = activeScope
    const version = requestVersion
    if (taskId === null) return
    try {
      await apiRequest('post', '/api/tasks/{task_id}/cancel', { pathParams: { task_id: taskId } })
    } catch (error) {
      if (scope === activeScope && version === requestVersion) set({ error: errorOf(error) })
    }
  },

  reset: () => {
    activeScope = null
    requestVersion += 1
    closeConnection()
    set({ profile: null, messages: [], hydration: 'idle', profileRequired: false,
      stream: initialStreamState(), taskId: null, deleting: false, error: null, alertOpen: false })
  },
  dismissError: () => set({ error: null }),
  dismissAlert: () => set({ alertOpen: false }),
}))

export function messageText(message: ConsoleMessage): string { return displayMessageText(message) }
