import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { invoke, isTauri } from '@tauri-apps/api/core'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { ChevronDown, FolderOpen, LoaderCircle, Plus, Trash2 } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { useBackendStore } from '@/stores/backend'
import { selectBackendPhase } from '@/stores/backend-core'
import { TRAY_PROFILE_EVENT } from '@/stores/desktop-window'
import { useProfilesStore } from '@/stores/profiles'
import { CreateProfileDialog, DeleteProfileDialog } from './profile-dialogs'

/** 左上角模组档案选择器（PRD §1.6 L79/L81；D4R3）。 */
export function ProfileSelector({ onTrayAction }: { onTrayAction: () => void }) {
  const phase = useBackendStore((state) => selectBackendPhase(state.snapshot))
  const profiles = useProfilesStore((state) => state.profiles)
  const recentProfiles = useProfilesStore((state) => state.recentProfiles)
  const activeProfile = useProfilesStore((state) => state.activeProfile)
  const hydration = useProfilesStore((state) => state.hydration)
  const errorMessage = useProfilesStore((state) => state.errorMessage)
  const notice = useProfilesStore((state) => state.notice)
  const hydrate = useProfilesStore((state) => state.hydrate)
  const switchProfile = useProfilesStore((state) => state.switchProfile)
  const clearNotice = useProfilesStore((state) => state.clearNotice)

  const [open, setOpen] = useState(false)
  const [createOpen, setCreateOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<string | null>(null)
  const rootRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (phase === 'ready' && hydration === 'idle') {
      void hydrate()
    }
  }, [phase, hydration, hydrate])

  useEffect(() => {
    if (!isTauri() || hydration !== 'ready') return
    void invoke('set_tray_profiles', { names: recentProfiles }).catch(console.error)
  }, [hydration, recentProfiles])

  useEffect(() => {
    if (!isTauri()) return
    let disposed = false
    let unlisten: (() => void) | undefined
    void getCurrentWindow().listen<string | null>(TRAY_PROFILE_EVENT, ({ payload: name }) => {
      if (disposed) return
      onTrayAction()
      setOpen(false)
      setDeleteTarget(null)
      if (name === null) {
        setCreateOpen(true)
      } else {
        setCreateOpen(false)
        if (useProfilesStore.getState().activeProfile !== name) {
          void switchProfile(name).then((ok) => { if (!ok && !disposed) setOpen(true) })
        }
      }
    }).then((stop) => { if (disposed) stop(); else unlisten = stop }).catch(console.error)
    return () => { disposed = true; unlisten?.() }
  }, [onTrayAction, switchProfile])

  useEffect(() => {
    if (!open) {
      return
    }
    const onPointerDown = (event: PointerEvent): void => {
      if (!rootRef.current?.contains(event.target as Node)) {
        setOpen(false)
      }
    }
    window.addEventListener('pointerdown', onPointerDown)
    return () => window.removeEventListener('pointerdown', onPointerDown)
  }, [open])

  return (
    <div ref={rootRef} className="relative flex items-center gap-2">
      <Button
        type="button"
        variant="outline"
        size="sm"
        className="max-w-52 justify-between"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => {
          setOpen((value) => !value)
          if (phase === 'ready') {
            void hydrate()
          }
        }}
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <FolderOpen className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="truncate">{activeProfile ?? '未选择档案'}</span>
        </span>
        <ChevronDown className="size-3.5 shrink-0" aria-hidden="true" />
      </Button>

      {open ? (
        <div
          role="menu"
          className="bg-popover text-popover-foreground absolute top-(--profile-popover-top) left-0 z-40 w-72 rounded-xl p-2 shadow-xl ring-1 ring-foreground/10"
        >
          <div className="text-muted-foreground px-2 py-1 text-xs font-medium">模组档案</div>
          <div className="flex max-h-72 flex-col gap-0.5 overflow-y-auto">
            {profiles.length === 0 ? (
              <p className="text-muted-foreground px-2 py-3 text-sm">还没有档案。</p>
            ) : (
              profiles.map((item) => (
                <div
                  key={item.name}
                  className={cn(
                    'hover:bg-muted/70 flex items-center gap-1 rounded-lg px-1.5 py-1',
                    item.isActive && 'bg-muted',
                  )}
                >
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 items-center gap-2 rounded-md px-1.5 py-1 text-left text-sm"
                    onClick={() => {
                      void switchProfile(item.name).then((ok) => {
                        if (ok) {
                          setOpen(false)
                        }
                      })
                    }}
                  >
                    <span
                      className={cn(
                        'size-1.5 shrink-0 rounded-full',
                        item.isActive ? 'bg-emerald-500' : 'bg-muted-foreground/30',
                      )}
                      aria-hidden="true"
                    />
                    <span className="truncate">{item.name}</span>
                    {item.isActive ? (
                      <span className="text-muted-foreground ml-auto text-xs">当前</span>
                    ) : null}
                  </button>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-xs"
                    aria-label={`删除档案 ${item.name}`}
                    onClick={() => {
                      setDeleteTarget(item.name)
                      setOpen(false)
                    }}
                  >
                    <Trash2 />
                  </Button>
                </div>
              ))
            )}
          </div>

          {errorMessage === null ? null : (
            <p role="alert" className="text-destructive px-2 py-1 text-xs">
              {errorMessage}
            </p>
          )}

          <div className="bg-border my-1 h-px" />
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="w-full justify-start"
            onClick={() => {
              setCreateOpen(true)
              setOpen(false)
            }}
          >
            <Plus />
            创建新的模组档案
          </Button>
          {hydration === 'loading' ? (
            <div className="text-muted-foreground flex items-center gap-1.5 px-2 py-1 text-xs">
              <LoaderCircle className="size-3 animate-spin" />
              正在读取档案…
            </div>
          ) : null}
        </div>
      ) : null}

      {notice === null ? null : (
        <button
          type="button"
          className="bg-muted text-muted-foreground absolute top-(--profile-popover-top) left-0 z-30 w-72 rounded-lg px-3 py-2 text-left text-xs shadow"
          onClick={clearNotice}
        >
          {notice}
        </button>
      )}

      {createOpen || deleteTarget !== null ? createPortal(
        <>
          {createOpen ? <CreateProfileDialog open onClose={() => setCreateOpen(false)} /> : null}
          {deleteTarget !== null ? (
            <DeleteProfileDialog profile={deleteTarget} onClose={() => setDeleteTarget(null)} />
          ) : null}
        </>,
        document.body,
      ) : null}
    </div>
  )
}
