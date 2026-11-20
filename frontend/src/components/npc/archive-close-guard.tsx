import { useEffect, useRef, useState } from 'react'
import { isTauri } from '@tauri-apps/api/core'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { apiRequest, toApiError } from '@/api/client'
import { ArchiveConfirm } from './archive-confirm'
import { archiveAction, ArchiveTimeoutError, withArchiveDeadline } from '@/lib/npc-archive-core'
import type { ArchivePolicy } from '@/lib/npc-archive-core'
import { createPendingArchives, pendingArchiveIds, readArchivePolicy, waitArchives } from '@/lib/npc-archive'

type Prompt = { ids: string[]; busy: boolean; error: string | null; notice?: string }

/** 每个窗口只挂一个；NPC 关窗只等创建，主窗退出必须等全部终局。 */
export function ArchiveCloseGuard({ npcId, profile, policy }: { npcId?: string; profile?: string; policy?: ArchivePolicy }) {
  const [prompt, setPrompt] = useState<Prompt | null>(null)
  const busy = useRef(false)
  const alive = useRef(true)
  const currentWork = useRef<AbortController | null>(null)
  const finish = async () => { await getCurrentWindow().destroy() }
  const archive = async (ids: string[]) => {
    busy.current = true
    setPrompt({ ids, busy: true, error: null })
    try {
      if (npcId) {
        await createPendingArchives(ids)
      } else {
        const ok = await withArchiveDeadline(async (signal) => {
          const tasks = await createPendingArchives(ids, signal)
          return waitArchives(tasks, signal)
        })
        if (!ok) {
          setPrompt({ ids, busy: true, error: '部分归档失败，仍将退出' })
          await new Promise((resolve) => setTimeout(resolve, 1500))
        }
      }
      await finish()
    } catch (error) {
      if (!alive.current) return
      if (error instanceof ArchiveTimeoutError) {
        setPrompt({ ids, busy: true, error: error.message })
        await new Promise((resolve) => setTimeout(resolve, 1500))
        await finish()
      } else {
        busy.current = false
        setPrompt({ ids, busy: false, error: toApiError(error, 'HTTP_ERROR').message })
      }
    }
  }
  // 事件注册只依赖窗口身份；处理器里的配置每次关闭读取。
  const runArchive = useRef(archive)
  useEffect(() => { runArchive.current = archive })
  useEffect(() => {
    if (!isTauri()) return
    alive.current = true
    let disposed = false
    let unlisten: (() => void) | undefined
    const controller = new AbortController()
    currentWork.current = controller
    void getCurrentWindow().onCloseRequested((event) => {
      event.preventDefault()
      if (busy.current) return
      busy.current = true
      void (async () => {
        try {
          const selected = await readArchivePolicy(policy)
          if (selected === 'never') { await finish(); return }
          const profiles = await apiRequest('get', '/api/system/profiles', { signal: controller.signal })
          const active = profiles.find((row) => row.isActive)?.name
          // 已开窗口跨档案时不把原 NPC 请求路由到新档案。
          if (!active || (profile && active !== profile)) { await finish(); return }
          const pending = await pendingArchiveIds(controller.signal)
          const ids = npcId ? pending.filter((id) => id === npcId) : pending
          const action = archiveAction(true, selected, true, ids.length)
          if (action === 'skip') { await finish(); return }
          if (disposed) return
          if (action === 'ask') setPrompt({ ids, busy: false, error: null })
          else await runArchive.current(ids)
        } catch (error) {
          if (!disposed) {
            busy.current = false
            setPrompt({ ids: [], busy: false, error: toApiError(error, 'HTTP_ERROR').message })
          }
        }
      })()
    }).then((stop) => { if (disposed) stop(); else unlisten = stop }).catch((error: unknown) => {
      if (!disposed) setPrompt({ ids: [], busy: false, error: toApiError(error, 'HTTP_ERROR').message })
    })
    return () => { disposed = true; alive.current = false; controller.abort(); unlisten?.() }
  }, [npcId, profile, policy])
  if (!prompt) return null
  return <ArchiveConfirm title={prompt.busy && !npcId ? `正在归档 ${String(prompt.ids.length)} 个会话` : '归档本次会话？'}
    busy={prompt.busy} error={prompt.error} archiveLabel={npcId ? '归档并关闭' : '归档并退出'}
    directLabel={npcId ? '直接关闭' : '直接退出'}
    onArchive={() => { void runArchive.current(prompt.ids) }}
    onDirect={() => { void finish().catch((error: unknown) => {
      busy.current = false
      setPrompt({ ...prompt, error: toApiError(error, 'HTTP_ERROR').message })
    }) }} />
}
