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
}
export function initialNpcChatState(savedMessages: readonly NpcSessionMessage[] = []): NpcChatState {
  const messages = savedMessages.map(({ role, content, createdAt, taskId }): NpcChatMessage => ({
    role, content, thinking: null, references: [], intent: null, placeholder: false,
    message: null, finishReason: null, aborted: false, timestamp: createdAt, taskId,
  }))
  return { mode: 'normal', messages, stream: initialStreamState(), busy: false, error: null }
}
export function setNpcChatMode(state: NpcChatState, mode: NpcChatMode): NpcChatState {
  return { ...state, mode }
}
export function npcQueryValid(query: string): boolean {
  return query.trim() !== '' && Array.from(query).length <= 4000
}
export function startNpcChat(state: NpcChatState, query: string): NpcChatState {
  if (state.busy || !npcQueryValid(query)) return state
  const user: ConsoleMessage = {
    role: 'user', content: query, thinking: null, references: [], intent: null,
    placeholder: false, message: null, finishReason: null, aborted: false, timestamp: null,
  }
  return {
    ...state, messages: [...state.messages, user], busy: true, error: null,
    stream: { ...initialStreamState(), phase: 'thinking' },
  }
}
export function failNpcChat(state: NpcChatState, message: string): NpcChatState {
  return { ...state, busy: false, error: message, stream: initialStreamState() }
}
export function latestNpcAnswer(messages: readonly NpcChatMessage[]) {
  for (let index = messages.length - 1; index >= 0; index--) {
    const answer = messages[index]
    if (answer?.role !== 'assistant') continue
    return answer.taskId && messages.some((message) => message.role === 'user' && message.taskId === answer.taskId)
      ? { taskId: answer.taskId, answerIndex: index } : null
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
    const messages = taskId && persisted && question?.role === 'user'
      ? [...state.messages.slice(0, -1), { ...question, taskId }, { ...answer, taskId }]
      : [...state.messages, answer]
    return {
      ...state, busy: false, messages, stream: initialStreamState(),
    }
  }
  return { ...state, stream }
}
