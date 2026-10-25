import { ChevronRight, LoaderCircle } from 'lucide-react'

import { cn } from '@/lib/utils'
import { displayMessageText, resolveIntentRender } from '@/stores/console-core'
import type { ConsoleMessage } from '@/stores/console-core'

import { MarkdownBody } from './markdown-body'

function ReferencePanel({ message }: { message: ConsoleMessage }) {
  const render = resolveIntentRender(message)
  if (render.kind !== 'references') {
    return null
  }
  return (
    <details className="border-border bg-muted/30 mt-2 rounded-lg border px-3 py-2 text-xs">
      <summary className="text-muted-foreground cursor-pointer select-none">
        知识库依据（{render.references.length}）
      </summary>
      <ul className="mt-2 flex flex-col gap-1.5">
        {render.references.map((reference, index) => (
          <li key={`${reference.scope}-${reference.docId}-${String(index)}`} className="flex gap-2">
            <span className="text-muted-foreground shrink-0 tabular-nums">
              {reference.score.toFixed(3)}
            </span>
            <span className="min-w-0 break-all">
              {reference.titlePath ?? reference.docId}
              <span className="text-muted-foreground"> · {reference.scope}</span>
            </span>
          </li>
        ))}
      </ul>
    </details>
  )
}

function ThinkingBlock({
  message,
  streaming,
}: {
  message: ConsoleMessage
  streaming: boolean
}) {
  if (message.thinking === null || message.thinking === '') {
    return null
  }
  return (
    <details className="border-border bg-muted/30 mb-2 rounded-lg border px-3 py-2 text-xs">
      <summary className="text-muted-foreground flex cursor-pointer list-none items-center gap-1.5 select-none">
        <ChevronRight className="size-3 transition-transform [details[open]_&]:rotate-90" />
        {streaming && message.content === '' ? (
          <>
            <LoaderCircle className="size-3 animate-spin" />
            思考中…
          </>
        ) : (
          '思维链'
        )}
      </summary>
      <p className="text-muted-foreground mt-2 whitespace-pre-wrap">{message.thinking}</p>
    </details>
  )
}

export function MessageBubble({
  message,
  streaming = false,
}: {
  message: ConsoleMessage
  streaming?: boolean
}) {
  const isUser = message.role === 'user'
  return (
    <div className={cn('flex', isUser ? 'justify-end' : 'justify-start')}>
      <div
        className={cn(
          'min-w-0 max-w-(--message-max-width) rounded-2xl px-4 py-3 text-sm leading-6',
          isUser
            ? 'bg-primary text-primary-foreground rounded-br-sm'
            : 'bg-muted text-foreground rounded-bl-sm',
        )}
      >
        {streaming && (message.thinking === null || message.thinking === '') ? (
          <div className="text-muted-foreground flex items-center gap-1.5 text-xs">
            <LoaderCircle className="size-3 animate-spin" />
            思考中…
          </div>
        ) : (
          <ThinkingBlock message={message} streaming={streaming} />
        )}
        {isUser ? (
          <p className="whitespace-pre-wrap">{displayMessageText(message)}</p>
        ) : (
          <MarkdownBody>{displayMessageText(message)}</MarkdownBody>
        )}
        {message.aborted ? (
          <p className="text-muted-foreground mt-2 text-xs">本轮回答已停止，已保留生成的部分。</p>
        ) : null}
        <ReferencePanel message={message} />
      </div>
    </div>
  )
}