import { useState } from 'react'
import { Check, Copy, RotateCw } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { displayMessageText } from '@/stores/console-core'
import type { ConsoleMessage } from '@/stores/console-core'

/** 仅总控台已完成回答展示；不复制思维链和知识库内部元数据。 */
export function MessageActions({ message, onRegenerate, disabled = false }: {
  message: ConsoleMessage
  onRegenerate?: () => void
  disabled?: boolean
}) {
  const [status, setStatus] = useState('')
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(displayMessageText(message))
      setStatus('已复制')
    } catch { setStatus('复制失败，请手动选择文本复制。') }
  }
  return <div className="text-muted-foreground flex items-center gap-1">
    <Button type="button" size="icon-xs" variant="ghost" aria-label="复制回答" title="复制回答"
      onClick={() => void copy()}>
      {status === '已复制' ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
    </Button>
    {onRegenerate ? <Button type="button" size="icon-xs" variant="ghost" aria-label="重新生成最新回答"
      title="重新生成最新回答" disabled={disabled} onClick={onRegenerate}>
      <RotateCw aria-hidden="true" />
    </Button> : null}
    <span role="status" className="text-xs">{status}</span>
  </div>
}
