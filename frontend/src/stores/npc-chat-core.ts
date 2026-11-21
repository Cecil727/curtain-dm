/** NPC 对话内存状态与 SSE reducer；不依赖 React、Zustand 或浏览器。 */
import { initialStreamState, reduceStreamEvent, streamStateToMessage } from './console-core.ts'
import type { ConsoleMessage, ConsoleStreamState } from './console-core.ts'
import type { components } from '../api/schema'

export type NpcChatMode = 'normal' | 'prophecy' | 'soup'
export type NpcSessionMessage = components['schemas']['NpcSessionMessage']
type NpcChatMessage = ConsoleMessage & { taskId?: string }
export const NPC_CHAT_MODES: readonly { value: NpcChatMode; label: string }[] = [
  { value: 'normal', label: '常态' },
  { value: 'prophecy', label: '预言' },
  { value: 'soup', label: '通神' },
]
export interface NpcChatState {
  mode: NpcChatMode
  messages: NpcChatMessage[]
  stream: ConsoleStreamState
  busy: boolean
  error: string | null
  retryOf: string | null
}
export function initialNpcChatState(savedMessages: readonly NpcSessionMessage[] = []): NpcChatState {
  const messages = savedMessages.map(({ role, content, createdAt, taskId }): NpcChatMessage => ({
    role, content, thinking: null, references: [], intent: null, placeholder: false,
    message: null, finishReason: null, aborted: false, timestamp: createdAt, taskId,
  }))
  return { mode: 'normal', messages, stream: initialStreamState(), busy: false, error: null, retryOf: null }
}
export function setNpcChatMode(state: NpcChatState, mode: NpcChatMode): NpcChatState {
  return { ...state, mode }
}
export function npcQueryValid(query: string): boolean {
  return query.trim() !== '' && Array.from(query).length <= 4000
}
export function startNpcChat(state: NpcChatState, query: string, retryOf?: string): NpcChatState {
  if (state.busy || !npcQueryValid(query)) return state
  const user: ConsoleMessage = {
    role: 'user', content: query, thinking: null, references: [], intent: null,
    placeholder: false, message: null, finishReason: null, aborted: false, timestamp: null,
  }
  return {
    ...state, messages: retryOf ? state.messages : [...state.messages, user],
    busy: true, error: null, retryOf: retryOf ?? null,
    stream: { ...initialStreamState(), phase: 'thinking' },
  }
}
export function failNpcChat(state: NpcChatState, message: string): NpcChatState {
  return { ...state, busy: false, error: message, retryOf: null, stream: initialStreamState() }
}
export function latestNpcAnswer(messages: readonly NpcChatMessage[], skipUnpersisted = false) {
  for (let index = messages.length - 1; index >= 0; index--) {
    const answer = messages[index]
    if (answer?.role !== 'assistant') continue
    if (answer.taskId) {
      const question = messages.find((message) => message.role === 'user' && message.taskId === answer.taskId)
      if (question) return { taskId: answer.taskId, answerIndex: index, query: question.content }
    }
    if (!skipUnpersisted) return null
  }
  return null
}

export function reduceNpcChatEvent(state: NpcChatState, event: string, data: string, taskId?: string): NpcChatState {
  if (!state.busy) return state
  const stream = reduceStreamEvent(state.stream, event, data)
  if (stream === state.stream) return state
  if (stream.phase === 'error') return failNpcChat(state, stream.errorMessage ?? '对话失败')
  if (stream.phase === 'done') {
    const answer = streamStateToMessage(stream)
    const question = state.messages.at(-1)
    const persisted = answer.finishReason === 'stop' || answer.finishReason === 'length'
    let messages = state.messages
    if (state.retryOf !== null) {
      if (taskId && persisted) {
        messages = messages.map((message) => {
          if (message.taskId !== state.retryOf) return message
          return message.role === 'user' ? { ...message, taskId } : { ...answer, taskId }
        })
      }
    } else if (taskId && persisted && question?.role === 'user') {
      messages = [...messages.slice(0, -1), { ...question, taskId }, { ...answer, taskId }]
    } else {
      messages = [...messages, answer]
    }
    return {
      ...state, busy: false, messages, retryOf: null, stream: initialStreamState(),
    }
  }
  return { ...state, stream }
}
