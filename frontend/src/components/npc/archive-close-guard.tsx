import { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { invoke, isTauri } from '@tauri-apps/api/core'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { apiRequest, toApiError } from '@/api/client'
import { ArchiveConfirm } from './archive-confirm'
import { archiveAction, ArchiveTimeoutError, withArchiveDeadline } from '@/lib/npc-archive-core'
import type { ArchivePolicy } from '@/lib/npc-archive-core'
import { createPendingArchives, pendingArchives, readArchivePolicy, waitArchives } from '@/lib/npc-archive'
import type { NpcArchiveTarget } from '@/lib/npc-archive'
import type { NpcSessionScope } from '@/lib/npc-window-core'
import { EXIT_REQUESTED_EVENT, useDesktopWindowStore } from '@/stores/desktop-window'

type Prompt = { targets: NpcArchiveTarget[]; busy: boolean; error: string | null }

/** 每个窗口只挂一个；NPC 关窗只等创建，主窗退出必须等全部终局。 */
export function ArchiveCloseGuard(props: {
  npcId: string; profile: string; scope: NpcSessionScope; policy: ArchivePolicy
} | { npcId?: never; profile?: never; scope?: never; policy?: never }) {
  const { npcId, profile, scope, policy } = props
  const [prompt, setPrompt] = useState<Prompt | null>(null)
  const busy = useRef(false)
  const alive = useRef(true)
  const finish = useCallback(() => npcId ? getCurrentWindow().destroy() : invoke('exit_app'), [npcId])
  const archive = async (targets: NpcArchiveTarget[]) => {
    busy.current = true
    setPrompt({ targets, busy: true, error: null })
    try {
      if (npcId) {
        await createPendingArchives(targets)
      } else {
        const ok = await withArchiveDeadline(async (signal) => {
          const tasks = await createPendingArchives(targets, signal)
          return waitArchives(tasks, signal)
        })
        if (!ok) {
          setPrompt({ targets, busy: true, error: '部分归档失败，仍将退出' })
          await new Promise((resolve) => setTimeout(resolve, 1500))
        }
      }
      await finish()
    } catch (error) {
      if (!alive.current) return
      if (error instanceof ArchiveTimeoutError) {
        setPrompt({ targets, busy: true, error: error.message })
        await new Promise((resolve) => setTimeout(resolve, 1500))
        await finish()
      } else {
        busy.current = false
        setPrompt({ targets, busy: false, error: toApiError(error, 'HTTP_ERROR').message })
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
    const window = getCurrentWindow()
    const requestClose = () => {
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
          const pending = await pendingArchives(scope ? [scope] : undefined, controller.signal)
          const targets = npcId ? pending.filter((target) => target.npcId === npcId) : pending
          const action = archiveAction(true, selected, true, targets.length)
          if (action === 'skip') { await finish(); return }
          if (disposed) return
          if (action === 'ask') setPrompt({ targets, busy: false, error: null })
          else await runArchive.current(targets)
        } catch (error) {
          if (!disposed) {
            busy.current = false
            setPrompt({ targets: [], busy: false, error: toApiError(error, 'HTTP_ERROR').message })
          }
        }
      })()
    }
    const listener = npcId ? window.onCloseRequested((event) => {
      event.preventDefault()
      requestClose()
    }) : window.listen(EXIT_REQUESTED_EVENT, requestClose)
    void listener.then(async (stop) => {
      if (disposed) { stop(); return }
      unlisten = stop
      if (!npcId) {
        await invoke('set_close_to_tray', { enabled: useDesktopWindowStore.getState().closeToTray })
      }
    }).catch((error: unknown) => {
      if (!disposed) setPrompt({ targets: [], busy: false, error: toApiError(error, 'HTTP_ERROR').message })
    })
    return () => { disposed = true; alive.current = false; controller.abort(); unlisten?.() }
  }, [npcId, profile, scope, policy, finish])
  if (!prompt) return null
  const dialog = <ArchiveConfirm title={prompt.busy && !npcId ? `正在归档 ${String(prompt.targets.length)} 个会话` : scope === 'prepare' ? '归档备团测试会话？' : npcId ? '归档开团会话？' : '归档待处理的 NPC 会话？'}
    busy={prompt.busy} error={prompt.error} archiveLabel={npcId ? '归档并关闭' : '归档并退出'}
    directLabel={npcId ? '直接关闭' : '直接退出'}
    onArchive={() => { void runArchive.current(prompt.targets) }}
    onDirect={() => { void finish().catch((error: unknown) => {
      busy.current = false
      setPrompt({ ...prompt, error: toApiError(error, 'HTTP_ERROR').message })
    }) }} />
  // 显式退出时，即使主界面仍处于开屏或 API 引导，归档确认也可操作。
  return npcId ? dialog : createPortal(<div className="fixed inset-0 z-[110]">{dialog}</div>, document.body)
}
