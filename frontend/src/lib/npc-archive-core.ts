export type ArchivePolicy = 'auto' | 'ask' | 'never'
export type ArchiveAction = 'skip' | 'ask' | 'archive'
export const EXIT_ARCHIVE_TIMEOUT_MS = 120_000

/** 浏览器、无激活档案和无待归档消息均豁免。 */
export function archiveAction(tauri: boolean, policy: ArchivePolicy, hasProfile = true, pending = 1): ArchiveAction {
  if (!tauri || !hasProfile || pending === 0 || policy === 'never') return 'skip'
  return policy === 'auto' ? 'archive' : 'ask'
}

export class ArchiveTimeoutError extends Error {
  constructor() { super('归档未完成，仍将退出') }
}

/** 总护栏同时覆盖创建、HTTP 和等待；终止在途请求，防止超时后继续创建任务。 */
export async function withArchiveDeadline<T>(work: (signal: AbortSignal) => Promise<T>, timeoutMs = EXIT_ARCHIVE_TIMEOUT_MS): Promise<T> {
  const controller = new AbortController()
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    return await Promise.race([work(controller.signal), new Promise<never>((_, reject) => {
      timer = setTimeout(() => { controller.abort(); reject(new ArchiveTimeoutError()) }, timeoutMs)
    })])
  } finally {
    clearTimeout(timer)
    controller.abort()
  }
}

export async function createArchiveBatch<T>(ids: readonly T[], create: (id: T) => Promise<string>): Promise<string[]> {
  const tasks: string[] = []
  for (const id of ids) tasks.push(await create(id))
  return tasks
}

export async function waitArchiveTasks(ids: string[], read: (id: string) => Promise<string>,
  pause: () => Promise<void>): Promise<boolean> {
  const pending = new Set(ids)
  let succeeded = true
  while (pending.size > 0) {
    for (const id of pending) {
      const status = await read(id)
      if (['completed', 'cancelled', 'failed'].includes(status)) {
        pending.delete(id)
        succeeded = succeeded && status === 'completed'
      }
    }
    if (pending.size > 0) await pause()
  }
  return succeeded
}
