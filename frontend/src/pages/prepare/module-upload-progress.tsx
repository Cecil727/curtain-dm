import { CircleAlert, CircleCheck, LoaderCircle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { usePrepareStore } from '@/stores/prepare'
import {
  ingestSummaryText,
  taskIsActive,
} from '@/stores/prepare-core'
import type { ModuleTaskState } from '@/stores/prepare-core'

/** 任务相位文案（不含进度百分比，百分比单列一行）。 */
function phaseText(task: ModuleTaskState): string {
  if (task.phase === 'uploading') {
    return '正在读取文件并上传…'
  }
  if (task.phase === 'running') {
    if (task.cancelling) return '正在取消，等待当前文件处理结束…'
    return task.stage === '' ? '投喂管线处理中…' : task.stage
  }
  if (task.phase === 'done') {
    return task.pending > 0 ? '投喂尚未收尾' : '投喂完成'
  }
  if (task.phase === 'cancelled') return '投喂已取消'
  return '投喂失败'
}

/**
 * 左上区块的双线任务进度区（模组投喂 + NPC 候选提取）。
 *
 * - 第一行：线①（真实）——progress 百分比 + stage + done / error 终态；
 * - 第二行：有候选提取任务时显示其进度与结果。
 *
 * 持续中的投喂由恢复列表重新订阅进度。
 */
export function ModuleUploadProgress() {
  const task = usePrepareStore((state) => state.task)
  const cancelModuleTask = usePrepareStore((state) => state.cancelModuleTask)
  const candidateTask = usePrepareStore((state) => state.candidateTask)

  const candidateProgress = candidateTask.phase === 'idle' ? null : (
    <div className="flex flex-col gap-1 text-xs" data-slot="candidate-task">
      <div className="flex items-center gap-2">
        {candidateTask.phase === 'error' ? (
          <CircleAlert className="text-destructive size-4" aria-hidden="true" />
        ) : candidateTask.phase === 'done' ? (
          <CircleCheck className="size-4 text-emerald-600" aria-hidden="true" />
        ) : (
          <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
        )}
        <span className="font-medium">NPC 候选提取</span>
        <span className="text-muted-foreground">{candidateTask.stage}</span>
      </div>
      {candidateTask.phase === 'running' ? (
        <div className="flex items-center gap-2">
          <div
            role="progressbar"
            aria-label="NPC 候选提取进度"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={candidateTask.percent}
            className="bg-muted h-1.5 min-w-0 flex-1 overflow-hidden rounded-full"
          >
            <div className="bg-primary h-full rounded-full" style={{ width: `${String(candidateTask.percent)}%` }} />
          </div>
          <span>{candidateTask.percent}%</span>
        </div>
      ) : null}
      {candidateTask.phase === 'done' ? (
        <p>已提取 {candidateTask.itemCount} 位普通候选人格（另含固定的 0 号）。</p>
      ) : null}
      {candidateTask.phase === 'error' ? (
        <p role="alert" className="text-destructive">
          {candidateTask.errorMessage ?? '候选提取失败'}
          {candidateTask.errorCode === null ? null : `（${candidateTask.errorCode}）`}
        </p>
      ) : null}
    </div>
  )
  if (task.phase === 'idle') {
    return candidateProgress
  }

  const running = taskIsActive(task)

  return (
    <div className="flex flex-col gap-2 rounded-xl border px-3 py-2.5" data-slot="module-task">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {task.phase === 'error' || (task.phase === 'done' && task.pending > 0) ? (
          <CircleAlert className="text-destructive size-4" aria-hidden="true" />
        ) : task.phase === 'done' || task.phase === 'cancelled' ? (
          <CircleCheck className="size-4 text-emerald-600" aria-hidden="true" />
        ) : (
          <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
        )}
        <span className="font-medium">{task.fileName ?? '模组文件'}</span>
        <span className="text-muted-foreground text-xs">{phaseText(task)}</span>
        {task.phase === 'running' && task.taskId !== null && (
          <Button type="button" size="sm" variant="outline" disabled={task.cancelling}
            onClick={() => void cancelModuleTask()}>取消投喂</Button>
        )}
      </div>

      {running ? (
        <div className="flex items-center gap-2">
          <div
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={task.percent}
            className="bg-muted h-1.5 min-w-0 flex-1 overflow-hidden rounded-full"
          >
            <div
              className="bg-primary h-full rounded-full transition-width"
              style={{ width: `${String(task.percent)}%` }}
            />
          </div>
          <span className="text-muted-foreground w-10 text-right text-xs">
            {task.percent}%
          </span>
        </div>
      ) : null}

      {task.phase === 'done' || task.phase === 'cancelled' ? (
        <div className="flex flex-col gap-2">
          <p className="text-xs">{ingestSummaryText(task)}</p>
          {task.pending > 0 && <p className="text-muted-foreground text-xs">{task.pending} 个文件尚待处理，可从恢复记录继续。</p>}
          {task.failedTotal === 0 ? (
            <p className="text-muted-foreground text-xs">没有失败 / 拒绝的文件。</p>
          ) : (
            <div role="alert" className="text-destructive flex flex-col gap-1">
              <p className="text-destructive text-xs font-medium">
                失败 / 拒绝清单（共 {task.failedTotal} 条）
              </p>
              {task.failures.map((row) => (
                <details key={row.key} className="rounded-lg border px-3 py-2 text-xs">
                  <summary className="cursor-pointer">
                    {row.label}（{row.count}）
                  </summary>
                  <ul className="text-muted-foreground mt-1 space-y-0.5">
                    {row.items.map((item) => (
                      <li key={`${row.key}-${item.file}`} className="break-all">
                        {item.file}
                        {item.reason === null ? null : `：${item.reason}`}
                      </li>
                    ))}
                  </ul>
                </details>
              ))}
            </div>
          )}
        </div>
      ) : null}

      {task.phase === 'error' ? (
        <div
          role="alert"
          className="border-destructive/40 bg-destructive/10 text-destructive flex flex-col gap-1 rounded-lg border px-3 py-2 text-xs"
        >
          <span className="font-medium">投喂任务失败</span>
          <span className="break-all">{task.errorMessage ?? '未知错误'}</span>
          {task.errorCode === null ? null : (
            <span className="opacity-80">错误码：{task.errorCode}</span>
          )}
        </div>
      ) : null}

      {candidateProgress}
    </div>
  )
}
