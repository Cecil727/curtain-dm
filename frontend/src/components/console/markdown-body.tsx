import { memo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import { isPlainLinkClick, openExternalUrl } from '@/lib/external-link'

export const MarkdownBody = memo(function MarkdownBody({ children }: { children: string }) {
  return (
    <div className="markdown-body min-w-0 max-w-full overflow-x-auto break-words [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          p: ({ children }) => <p className="my-2 whitespace-pre-wrap">{children}</p>,
          h1: ({ children }) => <h1 className="mt-4 mb-2 text-lg font-semibold">{children}</h1>,
          h2: ({ children }) => <h2 className="mt-4 mb-2 text-base font-semibold">{children}</h2>,
          h3: ({ children }) => <h3 className="mt-3 mb-1 font-semibold">{children}</h3>,
          ul: ({ children }) => <ul className="my-2 list-disc space-y-1 pl-5">{children}</ul>,
          ol: ({ children }) => <ol className="my-2 list-decimal space-y-1 pl-5">{children}</ol>,
          li: ({ children }) => <li>{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="border-border my-2 border-l-2 pl-3 italic">{children}</blockquote>
          ),
          table: ({ children }) => (
            <table className="my-2 w-max min-w-full border-collapse text-left">{children}</table>
          ),
          th: ({ children }) => (
            <th className="border-border bg-background/50 whitespace-nowrap border px-2 py-1 font-semibold">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-border whitespace-nowrap border px-2 py-1">{children}</td>
          ),
          pre: ({ children }) => (
            <pre className="bg-background/70 my-2 max-w-full overflow-x-auto rounded-md p-3 text-xs leading-5 [&_code]:bg-transparent [&_code]:p-0">
              {children}
            </pre>
          ),
          code: ({ children }) => (
            <code className="bg-background/70 rounded px-1 py-0.5 font-mono text-xs">{children}</code>
          ),
          a: ({ children, href }) => (
            <a className="text-primary underline underline-offset-2" href={href} target="_blank" rel="noreferrer"
              onClick={(event) => {
                if (!href || !/^https?:\/\//i.test(href) || !isPlainLinkClick(event)) return
                event.preventDefault()
                void openExternalUrl(href).catch(async () => {
                  // 流式 Markdown 不追加告警；失败后尽力复制，链接仍可手动复制。
                  try { await navigator.clipboard?.writeText(href) } catch { /* 复制不可用时保留链接 */ }
                })
              }}>
              {children}
            </a>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  )
})
