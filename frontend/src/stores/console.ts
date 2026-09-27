/**
 * 总控台 session store（D4R3）：历史恢复 + SSE 单入口消费 + 停止 + 档案切换失效重取。
 *
 * SSE 单入口（D7 交接）：`POST /api/console/chat` → `GET /api/tasks/{taskId}/events`。
 * 本 store 是档案级状态：档案切换 / 删除后由 PlayPage 调 `ensureProfile` 触发全量重置与重取。
 */

import { create } from 'zustand'

import { apiRequest, connectSse, toApiError } from '@/api/client'
import { apiUrl } from '@/api/base'

import {
  displayMessageText,
  initialStreamState,
  isRedAlertCode,
  normalizeSessionMessages,
  reduceStreamEvent,
  streamStateToMessage,
} from './console-core.ts'
import type { ConsoleMessage, ConsoleStreamState } from './console-core.ts'
import { isProfileRequiredError } from './profiles-core.ts'
import type { SseConnection } from '@/api/client'

export interface ConsoleError {
  code: string
  message: string
}

export type ConsoleHydration = 'idle' | 'loading' | 'ready' | 'error'

export interface ConsoleStore {
  profile: string | null
  messages: ConsoleMessage[]
  hydration: ConsoleHydration
  profileRequired: boolean
  stream: ConsoleStreamState
  taskId: string | null
  error: ConsoleError | null
  alertOpen: boolean
  alertMessage: string

  ensureProfile: (profile: string | null, epoch: number) => void
  refreshSession: () => Promise<void>
  send: (query: string) => Promise<void>
  cancel: () => Promise<void>
  reset: () => void
  dismissError: () => void
  dismissAlert: () => void
}

let activeScope: string | null = null
let connection: SseConnection | null = null

function closeConnection(): void {
  connection?.close()
  connection = null
}

function errorOf(error: unknown): ConsoleError {
  const apiError = toApiError(error, 'HTTP_ERROR')
  return { code: apiError.code, message: apiError.message }
}

export const useConsoleStore = create<ConsoleStore>()((set, get) => {
  const finishError = (error: ConsoleError): void => {
    closeConnection()
    set({
      stream: initialStreamState(),
      taskId: null,
      error,
      alertOpen: isRedAlertCode(error.code),
      alertMessage: 'API配置不可用，请前往仓库管理页面检查',
    })
  }

  return {
    profile: null,
    messages: [],
    hydration: 'idle',
    profileRequired: false,
    stream: initialStreamState(),
    taskId: null,
    error: null,
    alertOpen: false,
    alertMessage: 'API配置不可用，请前往仓库管理页面检查',

    ensureProfile: (profile, epoch) => {
      const nextScope = profile === null ? null : `${profile}\u0000${epoch}`
      if (nextScope === activeScope) {
        return
      }
      activeScope = nextScope
      closeConnection()
      set({
        profile,
        messages: [],
        hydration: profile === null ? 'idle' : 'loading',
        profileRequired: false,
        stream: initialStreamState(),
        taskId: null,
        error: null,
        alertOpen: false,
      })
      if (profile !== null) {
        void get().refreshSession()
      }
    },

    refreshSession: async () => {
      const profile = get().profile
      if (profile === null) {
        set({ messages: [], hydration: 'idle', profileRequired: true })
        return
      }
      try {
        const raw = await apiRequest('get', '/api/console/session')
        if (get().profile !== profile) {
          return
        }
        set({
          messages: normalizeSessionMessages(raw),
          hydration: 'ready',
          profileRequired: false,
          error: null,
        })
      } catch (error) {
        const apiError = toApiError(error, 'HTTP_ERROR')
        if (isProfileRequiredError(apiError)) {
          set({
            messages: [],
            hydration: 'ready',
            profileRequired: true,
            error: null,
          })
          return
        }
        set({
          hydration: 'error',
          profileRequired: false,
          error: { code: apiError.code, message: apiError.message },
        })
      }
    },

    send: async (query) => {
      const text = query.trim()
      const profile = get().profile
      if (text === '' || profile === null) {
        return
      }
      const userMessage: ConsoleMessage = {
        role: 'user',
        content: text,
        thinking: null,
        references: [],
        intent: null,
        placeholder: false,
        message: null,
        finishReason: null,
        aborted: false,
        timestamp: new Date().toISOString(),
      }
      const baseMessages = [...get().messages, userMessage]
      set({
        messages: baseMessages,
        stream: { ...initialStreamState(), phase: 'thinking' },
        taskId: null,
        error: null,
        alertOpen: false,
      })

      try {
        const created = await apiRequest('post', '/api/console/chat', { body: { query: text, topK: 8 } })
        if (get().profile !== profile) {
          return
        }
        set({ taskId: created.taskId })
        closeConnection()
        connection = connectSse(
          apiUrl(`/api/tasks/${created.taskId}/events`),
          {
            onOpen: () => {
              if (get().profile === profile) {
                set({ error: null })
              }
            },
            onEvent: ({ event, data }) => {
              if (get().profile !== profile) {
                closeConnection()
                return
              }
              const next = reduceStreamEvent(get().stream, event, data)
              set({ stream: next })
              if (event === 'done') {
                closeConnection()
                set({
                  messages: [...get().messages, streamStateToMessage(next)],
                  stream: initialStreamState(),
                  taskId: null,
                })
              } else if (event === 'error') {
                finishError({
                  code: next.errorCode ?? 'HTTP_ERROR',
                  message: next.errorMessage ?? '未知错误',
                })
              }
            },
            onError: (error) => {
              if (get().profile !== profile) {
                return
              }
              // EventSource 自动重连会携带 Last-Event-ID；非 CLOSED 的断线只提示，不主动收流。
              if (error.code === 'SSE_DISCONNECTED' && !(error.detail ?? '').includes('CLOSED')) {
                set({ error: errorOf(error) })
                return
              }
              finishError(errorOf(error))
            },
          },
          { events: ['thinking', 'token', 'done', 'error'] },
        )
      } catch (error) {
        const apiError = toApiError(error, 'HTTP_ERROR')
        if (isProfileRequiredError(apiError)) {
          set({
            messages: baseMessages.slice(0, -1),
            stream: initialStreamState(),
            taskId: null,
            profileRequired: true,
            error: null,
          })
          return
        }
        finishError({ code: apiError.code, message: apiError.message })
      }
    },

    cancel: async () => {
      const taskId = get().taskId
      if (taskId === null) {
        return
      }
      try {
        await apiRequest('post', '/api/tasks/{task_id}/cancel', {
          pathParams: { task_id: taskId },
        })
      } catch (error) {
        const apiError = toApiError(error, 'HTTP_ERROR')
        finishError({ code: apiError.code, message: apiError.message })
      }
    },

    reset: () => {
      activeScope = null
      closeConnection()
      set({
        profile: null,
        messages: [],
        hydration: 'idle',
        profileRequired: false,
        stream: initialStreamState(),
        taskId: null,
        error: null,
        alertOpen: false,
      })
    },

    dismissError: () => set({ error: null }),
    dismissAlert: () => set({ alertOpen: false }),
  }
})

/** 供组件显示的 placeholder 正文（纯函数转出，避免组件复制分支）。 */
export function messageText(message: ConsoleMessage): string {
  return displayMessageText(message)
}