import { useRef, useState } from 'react'
import { Check, Copy, RotateCw, Trash2 } from 'lucide-react'
import { AlertDialog } from 'radix-ui'

import { Button } from '@/components/ui/button'
import { displayMessageText } from '@/stores/console-core'
import type { ConsoleMessage } from '@/stores/console-core'

/** 已完成回答的操作栏。 */
export function MessageActions({ message, onRegenerate, onDelete, affectsArchive = false, disabled = false }: {
  message: ConsoleMessage
  onRegenerate?: () => void
  onDelete?: () => Promise<void>
  affectsArchive?: boolean
  disabled?: boolean
}) {
  const [status, setStatus] = useState('')
  const [open, setOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [error, setError] = useState('')
  const pending = useRef(false)
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(displayMessageText(message))
      setStatus('已复制')
    } catch { setStatus('复制失败，请手动选择文本复制。') }
  }
  const confirmDelete = async () => {
    if (pending.current || disabled || !onDelete) return
    pending.current = true
    setDeleting(true)
    setError('')
    try {
      await onDelete()
      setOpen(false)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '删除失败，请重试。')
    } finally {
      pending.current = false
      setDeleting(false)
    }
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
    {onDelete ? <AlertDialog.Root open={open} onOpenChange={(next) => {
      if (!pending.current) { setError(''); setOpen(next) }
    }}>
      <AlertDialog.Trigger asChild>
        <Button type="button" size="icon-xs" variant="ghost" aria-label="删除最新一轮问答"
          title="删除最新一轮问答" disabled={disabled}>
          <Trash2 aria-hidden="true" />
        </Button>
      </AlertDialog.Trigger>
      <AlertDialog.Portal>
        <AlertDialog.Overlay className="bg-background/80 fixed inset-0 z-50 backdrop-blur-sm" />
        <AlertDialog.Content className="bg-card text-card-foreground border-destructive/40 fixed top-1/2 left-1/2 z-50 w-[calc(100%-2rem)] max-w-md -translate-1/2 space-y-4 rounded-xl border p-5 shadow-xl">
          <AlertDialog.Title className="font-heading text-base font-semibold">删除最新一轮问答？</AlertDialog.Title>
          <AlertDialog.Description className="text-muted-foreground text-sm">
            这条回答及同一轮的问题会一起永久删除，之后也不会作为模型的前情。
            {affectsArchive ? '如果该轮已写入 NPC 归档摘要，该摘要也会失效，可用剩余会话重新归档。' : null}
          </AlertDialog.Description>
          {error ? <p role="alert" className="text-destructive text-sm">{error}</p> : null}
          <div className="flex justify-end gap-2">
            <AlertDialog.Cancel asChild><Button type="button" variant="outline" disabled={deleting}>取消</Button></AlertDialog.Cancel>
            <Button type="button" variant="destructive" disabled={deleting || disabled} onClick={() => void confirmDelete()}>
              {deleting ? '正在删除…' : '确认删除'}
            </Button>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root> : null}
    <span role="status" className="text-xs">{status}</span>
  </div>
}
