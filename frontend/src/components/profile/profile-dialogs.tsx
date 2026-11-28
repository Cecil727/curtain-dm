import { useEffect, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { AlertTriangle, LoaderCircle, X } from 'lucide-react'

import { isTauri } from '@tauri-apps/api/core'
import { apiRequest, toApiError } from '@/api/client'
import { ArchiveConfirm } from '@/components/npc/archive-confirm'
import { archiveAction } from '@/lib/npc-archive-core'
import { readArchivePolicy, pendingArchives, createPendingArchives } from '@/lib/npc-archive'
import type { NpcArchiveTarget } from '@/lib/npc-archive'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { useProfilesStore } from '@/stores/profiles'
import { canUnlockDelete, profileBackupHint } from '@/stores/profiles-core'

interface ModalShellProps {
  open: boolean
  title: string
  description?: string
  onClose: () => void
  children: ReactNode
  danger?: boolean
}

/** 轻量模态壳：无新增依赖，Esc 可关闭；红色告警弹窗复用。 */
export function ModalShell({
  open,
  title,
  description,
  onClose,
  children,
  danger = false,
}: ModalShellProps) {
  useEffect(() => {
    if (!open) {
      return
    }
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') {
        onClose()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  if (!open) {
    return null
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <div className="bg-background/80 absolute inset-0 backdrop-blur-sm" aria-hidden="true" />
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className={cn(
          'bg-card text-card-foreground relative max-h-full w-full max-w-md overflow-y-auto overscroll-contain rounded-xl p-5 [overflow-wrap:anywhere] shadow-xl ring-1 ring-foreground/10',
          danger && 'ring-destructive/40',
        )}
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 flex-col gap-1">
            <h2 className={cn('font-heading text-base font-semibold', danger && 'text-destructive')}>
              {title}
            </h2>
            {description === undefined ? null : (
              <p className="text-muted-foreground text-sm">{description}</p>
            )}
          </div>
          <Button type="button" variant="ghost" size="icon-sm" onClick={onClose} aria-label="关闭">
            <X />
          </Button>
        </div>
        <div className="mt-4">{children}</div>
      </div>
    </div>
  )
}

export function CreateProfileDialog({
  open,
  onClose,
}: {
  open: boolean
  onClose: () => void
}) {
  const createProfile = useProfilesStore((state) => state.createProfile)
  const errorMessage = useProfilesStore((state) => state.errorMessage)
  const [name, setName] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [archivePrompt, setArchivePrompt] = useState<NpcArchiveTarget[] | null>(null)
  const [archiveError, setArchiveError] = useState<string | null>(null)


  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault()
    const trimmed = name.trim()
    if (trimmed === '' || submitting) {
      return
    }
    setSubmitting(true)
    setArchiveError(null)
    try {
      if (isTauri()) {
        const profiles = await apiRequest('get', '/api/system/profiles')
        if (profiles.some((row) => row.isActive)) {
          const policy = await readArchivePolicy()
          if (policy !== 'never') {
            const targets = await pendingArchives()
            const action = archiveAction(true, policy, true, targets.length)
            if (action === 'ask') { setArchivePrompt(targets); return }
            if (action === 'archive') await createPendingArchives(targets)
          }
        }
      }
      if (await createProfile(trimmed)) onClose()
    } catch (error) {
      setArchiveError(toApiError(error, 'HTTP_ERROR').message)
    } finally { setSubmitting(false) }
  }

  const completeCreate = async (archive: boolean) => {
    if (submitting) return
    setSubmitting(true)
    setArchiveError(null)
    try {
      if (archive) await createPendingArchives(archivePrompt ?? [])
      if (await createProfile(name.trim())) { setArchivePrompt(null); onClose() }
    } catch (error) {
      setArchiveError(toApiError(error, 'HTTP_ERROR').message)
    } finally { setSubmitting(false) }
  }
  return (
    <><ModalShell
      open={open}
      title="创建新的模组档案"
      description="新建档案不会自动切换；创建后请在左上角选择器中自行切换。"
      onClose={() => { if (!submitting) { setArchivePrompt(null); onClose() } }}
    >
      <form className="flex flex-col gap-3" onSubmit={submit}>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">档案名</span>
          <input
            value={name}
            autoFocus
            maxLength={50}
            onChange={(event) => setName(event.target.value)}
            placeholder="例如：龙后的宝山-第一车"
            className="border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-9 rounded-lg border px-3 outline-none focus-visible:ring-3"
          />
        </label>
        {archiveError ? <p role="alert" className="text-destructive text-sm">{archiveError}</p> : null}
        {errorMessage === null ? null : (
          <p role="alert" className="text-destructive text-sm">
            {errorMessage}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button type="submit" disabled={name.trim() === '' || submitting}>
            {submitting ? <LoaderCircle className="animate-spin" /> : null}
            创建
          </Button>
        </div>
      </form>
    </ModalShell>
    {open && archivePrompt !== null ? <ArchiveConfirm title="归档当前档案的 NPC 会话？" busy={submitting}
      error={archiveError} archiveLabel="归档并创建" directLabel="直接创建"
      onArchive={() => { void completeCreate(true) }} onDirect={() => { void completeCreate(false) }} /> : null}</>
  )
}

export function DeleteProfileDialog({
  profile,
  onClose,
}: {
  profile: string | null
  onClose: () => void
}) {
  const deleteProfile = useProfilesStore((state) => state.deleteProfile)
  const errorMessage = useProfilesStore((state) => state.errorMessage)
  const [input, setInput] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (profile !== null) inputRef.current?.focus({ preventScroll: true })
  }, [profile])

  const unlocked = profile !== null && canUnlockDelete(input, profile)
  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault()
    if (profile === null || !unlocked || submitting) {
      return
    }
    setSubmitting(true)
    const ok = await deleteProfile(profile)
    setSubmitting(false)
    if (ok) {
      onClose()
    }
  }

  return (
    <ModalShell
      open={profile !== null}
      title="删除模组档案"
      description="此操作不可恢复；档案文件夹会被物理删除，不做回收站。"
      onClose={onClose}
      danger
    >
      <form className="flex flex-col gap-3" onSubmit={submit}>
        <div className="border-destructive/30 bg-destructive/5 text-destructive flex gap-2 rounded-lg border p-3 text-sm">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <span className="min-w-0">
            删除前可先手动拷贝备份{' '}
            <code className="font-mono">{profile === null ? '' : profileBackupHint(profile)}</code>{' '}
            文件夹。
          </span>
        </div>
        <label className="flex flex-col gap-1.5 text-sm">
          <span>
            请输入档案名 <strong>{profile}</strong> 完全匹配以解锁删除：
          </span>
          <input
            ref={inputRef}
            value={input}
            onChange={(event) => setInput(event.target.value)}
            className="border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-9 rounded-lg border px-3 outline-none focus-visible:ring-3"
          />
        </label>
        {errorMessage === null ? null : (
          <p role="alert" className="text-destructive text-sm">
            {errorMessage}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button type="submit" variant="destructive" disabled={!unlocked || submitting}>
            {submitting ? <LoaderCircle className="animate-spin" /> : null}
            确认删除
          </Button>
        </div>
      </form>
    </ModalShell>
  )
}
