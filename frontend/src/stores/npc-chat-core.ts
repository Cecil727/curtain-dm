/** NPC 对话内存状态与 SSE reducer；不依赖 React、Zustand 或浏览器。 */
import { initialStreamState, reduceStreamEvent, streamStateToMessage } from './console-core.ts'
import type { ConsoleMessage, ConsoleStreamState } from './console-core.ts'

export type NpcChatMode = 'normal' | 'prophecy' | 'soup'
export const NPC_CHAT_MODES: readonly { value: NpcChatMode; label: string }[] = [
  { value: 'normal', label: '常态' },
  { value: 'prophecy', label: '预言' },
  { value: 'soup', label: '海龟汤' },
]
export const HISTORY_MAX_MESSAGES = 20
export const HISTORY_MAX_CHARS = 8000
export interface NpcChatState {
  mode: NpcChatMode
  messages: ConsoleMessage[]
  stream: ConsoleStreamState
  busy: boolean
  error: string | null
}
export interface NpcHistoryMessage {
  role: 'user' | 'assistant'
  content: string
}
export function initialNpcChatState(): NpcChatState {
  return { mode: 'normal', messages: [], stream: initialStreamState(), busy: false, error: null }
}
export function setNpcChatMode(state: NpcChatState, mode: NpcChatMode): NpcChatState {
  return { ...state, mode }
}
export function npcQueryValid(query: string): boolean {
  return query.trim() !== '' && Array.from(query).length <= 4000
}
/** 只发正文，按 Unicode 字符计数；保留最新历史，超长单条仅保留尾部。 */
export function boundedHistory(messages: readonly ConsoleMessage[]): NpcHistoryMessage[] {
  const history: NpcHistoryMessage[] = []
  let room = HISTORY_MAX_CHARS
  for (const row of messages.slice(-HISTORY_MAX_MESSAGES).reverse()) {
    const chars = Array.from(row.content)
    if (chars.length === 0) continue
    if (room === 0) break
    const content = chars.slice(-room).join('')
    history.unshift({ role: row.role, content })
    room -= Array.from(content).length
  }
  return history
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
export function reduceNpcChatEvent(state: NpcChatState, event: string, data: string): NpcChatState {
  if (!state.busy) return state
  const stream = reduceStreamEvent(state.stream, event, data)
  if (stream === state.stream) return state
  if (stream.phase === 'error') return failNpcChat(state, stream.errorMessage ?? '对话失败')
  if (stream.phase === 'done') {
    return {
      ...state, busy: false, messages: [...state.messages, streamStateToMessage(stream)],
      stream: initialStreamState(),
    }
  }
  return { ...state, stream }
}
