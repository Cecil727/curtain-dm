import { apiRequest } from '@/api/client'
import { useSettingsStore } from '@/stores/settings'
import { requireLlmApi } from '@/lib/require-llm-api'
import { NPC_SESSION_SCOPES } from './npc-window-core'
import type { NpcSessionScope } from './npc-window-core'
import type { ArchivePolicy } from './npc-archive-core'
import { createArchiveBatch, waitArchiveTasks } from './npc-archive-core'

export async function readArchivePolicy(fallback?: ArchivePolicy): Promise<ArchivePolicy> {
  const settings = useSettingsStore.getState()
  if (settings.hydration === 'ready') return settings.archivePolicy
  return fallback ?? (await apiRequest('get', '/api/system/config')).archivePolicy
}

export type NpcArchiveTarget = { npcId: string; scope: NpcSessionScope }

export async function pendingArchives(scopes = NPC_SESSION_SCOPES, signal?: AbortSignal): Promise<NpcArchiveTarget[]> {
  const groups = await Promise.all(scopes.map(async (scope) => {
    const pending = await apiRequest('get', '/api/npc/archive-pending', { query: { scope }, signal })
    return pending.items.map(({ npcId }) => ({ npcId, scope }))
  }))
  return groups.flat()
}

export async function createArchive({ npcId, scope }: NpcArchiveTarget, signal?: AbortSignal): Promise<string> {
  const task = await apiRequest('post', '/api/npc/{npcId}/archive', { pathParams: { npcId }, query: { scope }, signal })
  return task.taskId
}

export async function createPendingArchives(targets: NpcArchiveTarget[], signal?: AbortSignal): Promise<string[]> {
  if (targets.length > 0) await requireLlmApi('npc', signal)
  return createArchiveBatch(targets, (target) => createArchive(target, signal))
}

export function waitArchives(tasks: string[], signal?: AbortSignal): Promise<boolean> {
  return waitArchiveTasks(tasks, async (taskId) => {
    signal?.throwIfAborted()
    return (await apiRequest('get', '/api/tasks/{task_id}', { pathParams: { task_id: taskId }, signal })).status
  }, () => new Promise<void>((resolve, reject) => {
    signal?.throwIfAborted()
    const abort = () => { clearTimeout(timer); reject(new Error('归档等待已停止')) }
    const timer = setTimeout(() => { signal?.removeEventListener('abort', abort); resolve() }, 400)
    signal?.addEventListener('abort', abort, { once: true })
  }))
}
