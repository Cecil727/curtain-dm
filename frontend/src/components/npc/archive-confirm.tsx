import { LoaderCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'

/** 与 profile-dialogs 一致的手写 overlay；避免循环依赖。 */
export function ArchiveConfirm({ title, busy = false, error, archiveLabel, directLabel, onArchive, onDirect }: {
  title: string; busy?: boolean; error?: string | null; archiveLabel?: string; directLabel?: string
  onArchive?: () => void; onDirect?: () => void
}) {
  return <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
    <section role="dialog" aria-modal="true" aria-label={title} className="bg-card w-full max-w-md rounded-xl p-5 shadow-xl">
      <h2 className="font-heading text-base font-semibold">{title}</h2>
      {busy ? <LoaderCircle role="status" aria-label="正在归档" className="mt-4 animate-spin" /> : null}
      {error ? <p role="alert" className="text-destructive mt-3 text-sm">{error}</p> : null}
      <div className="mt-4 flex justify-end gap-2">
        {onDirect ? <Button variant="outline" disabled={busy} onClick={onDirect}>{directLabel}</Button> : null}
        {onArchive ? <Button disabled={busy} onClick={onArchive}>{archiveLabel}</Button> : null}
      </div>
    </section>
  </div>
}
