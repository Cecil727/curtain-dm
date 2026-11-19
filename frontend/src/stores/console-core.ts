/**
 * 总控台 UI 纯逻辑核心（D4R3）：历史恢复映射 / intent 渲染分支 / SSE 流 reducer。
 *
 * 本文件不依赖 React、Zustand、浏览器或 `@/` 别名，供 `scripts/smoke-console-ui.mjs`
 * 用 Node 24 原生 type stripping 直接加载。
 */

export interface ConsoleReference {
  docId: string
  titlePath: string | null
  score: number
  scope: string
}

export interface ConsoleMessage {
  role: 'user' | 'assistant'
  content: string
  thinking: string | null
  references: ConsoleReference[]
  intent: string | null
  placeholder: boolean
  message: string | null
  finishReason: string | null
  aborted: boolean
  timestamp: string | null
}

/** 可查看及搜索的会话保留 100 轮；模型上下文预算由后端独立控制。 */
export const CONSOLE_MAX_TURNS = 100

export function trimConsoleMessages(messages: readonly ConsoleMessage[]): ConsoleMessage[] {
  const starts = messages.flatMap((message, index) => message.role === 'user' ? [index] : [])
  return messages.slice(starts.length > CONSOLE_MAX_TURNS ? starts[starts.length - CONSOLE_MAX_TURNS] : 0)
}

/** 搜索命中的完整轮，保留原索引以判断刷新按钮归属。 */
export function searchConsoleMessages(messages: readonly ConsoleMessage[], keyword: string) {
  const term = keyword.trim().toLocaleLowerCase()
  const turns: { message: ConsoleMessage; index: number }[][] = []
  for (const [index, message] of messages.entries()) {
    const last = turns.at(-1)
    if (message.role === 'user' || last === undefined) turns.push([{ message, index }])
    else last.push({ message, index })
  }
  return turns.filter((turn) => term === '' || turn.some(({ message }) =>
    displayMessageText(message).toLocaleLowerCase().includes(term))).flat()
}

export function latestConsoleTurn(messages: readonly ConsoleMessage[]) {
  const answer = messages.at(-1)
  const question = messages.at(-2)
  if (answer?.role !== 'assistant' || question?.role !== 'user') return null
  return { query: question.content, timestamp: answer.timestamp, answerIndex: messages.length - 1 }
}

export function latestConsoleAnswer(messages: readonly ConsoleMessage[]) {
  for (let index = messages.length - 1; index > 0; index--) {
    const answer = messages[index]
    if (answer?.role !== 'assistant') continue
    return messages[index - 1]?.role === 'user' && answer.timestamp
      ? { timestamp: answer.timestamp, answerIndex: index } : null
  }
  return null
}

export type IntentRender =
  | { kind: 'references'; references: ConsoleReference[] }
  | { kind: 'none' }
  | { kind: 'placeholder'; message: string }

export type ConsoleStreamPhase = 'idle' | 'thinking' | 'streaming' | 'done' | 'error'

export interface ConsoleStreamState {
  phase: ConsoleStreamPhase
  thinking: string
  content: string
  references: ConsoleReference[]
  intent: string | null
  placeholder: boolean
  message: string | null
  finishReason: string | null
  aborted: boolean
  errorCode: string | null
  errorMessage: string | null
}

/** 触发红色告警弹窗的既有 LLM 码集合（PRD #30：未配置 / 网络不可达）。 */
export const RED_ALERT_CODES: ReadonlySet<string> = new Set([
  'LLM_NOT_CONFIGURED',
  'LLM_NETWORK_ERROR',
])

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

/** 归一 references 四键；形状不符项丢弃。 */
export function normalizeReferences(value: unknown): ConsoleReference[] {
  if (!Array.isArray(value)) {
    return []
  }
  const out: ConsoleReference[] = []
  for (const item of value) {
    if (!isRecord(item) || typeof item.docId !== 'string' || typeof item.scope !== 'string') {
      continue
    }
    out.push({
      docId: item.docId,
      titlePath: typeof item.titlePath === 'string' ? item.titlePath : null,
      score: typeof item.score === 'number' ? item.score : 0,
      scope: item.scope,
    })
  }
  return out
}

/** 把后端 session 数组映射成 UI 气泡数据；非法项丢弃，不中断历史恢复。 */
export function normalizeSessionMessages(raw: readonly unknown[]): ConsoleMessage[] {
  const out: ConsoleMessage[] = []
  for (const item of raw) {
    if (!isRecord(item)) {
      continue
    }
    const role = item.role
    if (role !== 'user' && role !== 'assistant') {
      continue
    }
    out.push({
      role,
      content: asString(item.content) ?? '',
      thinking: asString(item.thinking),
      references: normalizeReferences(item.references),
      intent: asString(item.intent),
      placeholder: item.placeholder === true,
      message: asString(item.message),
      finishReason: asString(item.finishReason),
      aborted: item.aborted === true,
      timestamp: asString(item.timestamp),
    })
  }
  return out
}

/** done.result / session 记录的 intent 渲染分支（D4R2 交接口径）。 */
export function resolveIntentRender(message: ConsoleMessage): IntentRender {
  if (message.placeholder && message.message !== null) {
    return { kind: 'placeholder', message: message.message }
  }
  if (message.intent === 'dictionary' || (message.intent === null && message.references.length > 0)) {
    return message.references.length > 0
      ? { kind: 'references', references: message.references }
      : { kind: 'none' }
  }
  return { kind: 'none' }
}

/** 气泡正文：placeholder 路没有 content 时显示后端 message（普通提示，不是错误态）。 */
export function displayMessageText(message: ConsoleMessage): string {
  const render = resolveIntentRender(message)
  if (render.kind === 'placeholder' && message.content.trim() === '') {
    return render.message
  }
  return message.content
}

export function initialStreamState(): ConsoleStreamState {
  return {
    phase: 'idle',
    thinking: '',
    content: '',
    references: [],
    intent: null,
    placeholder: false,
    message: null,
    finishReason: null,
    aborted: false,
    errorCode: null,
    errorMessage: null,
  }
}

function parseEventData(dataText: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(dataText)
    return isRecord(parsed) ? parsed : null
  } catch {
    return null
  }
}

/** 单条 SSE 事件 → 流状态。未知事件 / 非法 JSON 返回原状态。 */
export function reduceStreamEvent(
  state: ConsoleStreamState,
  eventName: string,
  dataText: string,
): ConsoleStreamState {
  const data = parseEventData(dataText)
  if (data === null) {
    return state
  }
  if (eventName === 'thinking') {
    const delta = asString(data.delta) ?? ''
    return delta === '' ? state : { ...state, phase: 'thinking', thinking: state.thinking + delta }
  }
  if (eventName === 'token') {
    const delta = asString(data.delta) ?? ''
    return delta === '' ? state : { ...state, phase: 'streaming', content: state.content + delta }
  }
  if (eventName === 'done') {
    const result = isRecord(data.result) ? data.result : {}
    const finishReason = asString(data.finishReason)
    return {
      ...state,
      phase: 'done',
      finishReason,
      aborted: finishReason === 'aborted',
      references: normalizeReferences(result.references),
      intent: asString(result.intent),
      placeholder: result.placeholder === true,
      message: asString(result.message),
    }
  }
  if (eventName === 'error') {
    return {
      ...state,
      phase: 'error',
      errorCode: asString(data.errorCode) ?? 'HTTP_ERROR',
      errorMessage: asString(data.message) ?? '未知错误',
    }
  }
  return state
}

/** 终局 done 后把累计流投影成一条历史气泡。 */
export function streamStateToMessage(state: ConsoleStreamState): ConsoleMessage {
  return {
    role: 'assistant',
    content: state.content,
    thinking: state.thinking === '' ? null : state.thinking,
    references: state.references,
    intent: state.intent,
    placeholder: state.placeholder,
    message: state.message,
    finishReason: state.finishReason,
    aborted: state.aborted,
    timestamp: null,
  }
}

/** 是否应由红色告警弹窗处理该错误。 */
export function isRedAlertCode(code: string | null): boolean {
  return code !== null && RED_ALERT_CODES.has(code)
}
