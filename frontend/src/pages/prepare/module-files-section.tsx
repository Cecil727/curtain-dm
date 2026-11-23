import { CurtainIcon } from '@/components/ui/curtain-icon'
import { useRef } from 'react'
import { FileText, LoaderCircle, RefreshCw, Upload } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { usePrepareStore } from '@/stores/prepare'
import {
  UPLOAD_ACCEPT_ATTR,
  UPLOAD_EXTENSIONS,
  MAX_UPLOAD_BYTES,
  formatBytes,
  stageLabel,
  taskIsActive,
} from '@/stores/prepare-core'

import { ModuleUploadProgress } from './module-upload-progress'

const recoveryName = {
  module_ingest: '模组投喂',
  npc_candidates: 'NPC 候选提取',
  npc_memory_points: '记忆点生成',
  npc_assembly: '人物卡装配',
}

/**
 * 左上区块「原始模组文件」（F-02-4 模组投喂唯一入口）。
 *
 * 结构：上传按钮（内容式，`<input type="file">` → arrayBuffer → base64）+
 * 文件卡片列表（名字 / 体积 / stage 徽标 / 所属模组名）+ 上传中任务进度区。
 */
export function ModuleFilesSection({
  disabled,
  profileMissing,
}: {
  disabled: boolean
  profileMissing: boolean
}) {
  const files = usePrepareStore((state) => state.files)
  const filesPhase = usePrepareStore((state) => state.filesPhase)
  const filesErrorMessage = usePrepareStore((state) => state.filesErrorMessage)
  const uploading = usePrepareStore((state) => state.uploading)
  const task = usePrepareStore((state) => state.task)
  const localError = usePrepareStore((state) => state.localError)
  const refreshFiles = usePrepareStore((state) => state.refreshFiles)
  const uploadModule = usePrepareStore((state) => state.uploadModule)
  const clearLocalError = usePrepareStore((state) => state.clearLocalError)
  const recovery = usePrepareStore((state) => state.recovery)
  const recoveryAction = usePrepareStore((state) => state.recoveryAction)
  const resumeIngest = usePrepareStore((state) => state.resumeIngest)
  const dismissRecovery = usePrepareStore((state) => state.dismissRecovery)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const busy = uploading || taskIsActive(task) || recoveryAction !== null

  return (
    <Card className="prepare-panel">
      <CardHeader>
        <CardTitle role="heading" aria-level={2}>
          模组文件
        </CardTitle>
      </CardHeader>
      <CardContent role="region" aria-label="原始模组文件内容" tabIndex={0}
        className="prepare-panel-content flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={fileInputRef}
            type="file"
            accept={UPLOAD_ACCEPT_ATTR}
            className="sr-only"
            onChange={(event) => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (file !== undefined) {
                void uploadModule(file)
              }
            }}
          />
          <Button
            type="button"
            size="sm"
            disabled={disabled || busy}
            aria-describedby={profileMissing ? 'prepare-profile-required' : undefined}
            onClick={() => fileInputRef.current?.click()}
          >
            {busy ? <LoaderCircle className="animate-spin" /> : <CurtainIcon name="upload" fallback={Upload} />}
            上传模组
          </Button>
          <Button
            type="button"
            size="icon-sm"
            variant="ghost"
            aria-label="刷新模组文件"
            title="刷新模组文件"
            disabled={disabled || filesPhase === 'loading'}
            onClick={() => void refreshFiles()}
          >
            <RefreshCw className={filesPhase === 'loading' ? 'animate-spin' : undefined} />
          </Button>
          <span className="text-muted-foreground text-xs">
            {UPLOAD_EXTENSIONS.join(' / ')} · ≤ {formatBytes(MAX_UPLOAD_BYTES)}
          </span>
        </div>

        {localError === null ? null : (
          <div
            role="alert"
            className="border-destructive/40 bg-destructive/10 text-destructive flex items-start justify-between gap-2 rounded-lg border px-3 py-2 text-sm"
          >
            <span className="break-all">{localError}</span>
            <button
              type="button"
              className="text-xs underline"
              onClick={() => clearLocalError()}
            >
              关闭
            </button>
          </div>
        )}

        <ModuleUploadProgress />

        {recovery.filter((item) => item.status !== 'running').map((item) => (
          <div key={item.id} className="flex flex-col gap-2 rounded-lg border px-3 py-2 text-xs">
            <p className="font-medium">{recoveryName[item.kind]}{item.label ? ` · ${item.label}` : ''}</p>
            <p className="text-muted-foreground">
              {item.status === 'resumable'
                ? `已确认处理 ${item.completedFiles} / ${item.totalFiles} 个文件，可继续剩余工作。`
                : '上次生成中断。请核对已保存的结果，按需重新发起生成。'}
            </p>
            <div className="flex flex-wrap gap-2">
              {item.status === 'resumable' && (
                <Button type="button" size="sm" disabled={disabled || busy}
                  onClick={() => void resumeIngest(item)}>继续投喂</Button>
              )}
              <Button type="button" variant="ghost" size="sm" disabled={disabled || busy}
                onClick={() => void dismissRecovery(item)}>关闭提示</Button>
            </div>
          </div>
        ))}

        {filesErrorMessage === null ? null : (
          <p role="alert" className="text-destructive text-sm">{filesErrorMessage}</p>
        )}

        {profileMissing ? null : filesPhase === 'loading' ? (
          <p className="text-muted-foreground text-sm">正在读取模组文件清单…</p>
        ) : files.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            暂无模组文件
          </p>
        ) : (
          <ul className="divide-border/50 divide-y">
            {files.map((file) => (
              <li
                key={`${file.stage}-${file.moduleName ?? ''}-${file.name}`}
                className="flex items-start gap-3 py-2"
              >
                <FileText className="text-muted-foreground size-4 shrink-0" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <div className="flex items-start justify-between gap-2">
                    <span className="min-w-0 text-sm font-semibold wrap-anywhere">{file.name}</span>
                    <span className="bg-muted text-muted-foreground shrink-0 rounded px-2 py-0.5 text-2xs">
                      {stageLabel(file.stage)}
                    </span>
                  </div>
                  <p className="text-muted-foreground mt-1 text-xs">
                    {formatBytes(file.sizeBytes)}
                    {file.moduleName === null || file.name.replace(/\.[^.]+$/, '') === file.moduleName
                      ? '' : ` · 所属模组：${file.moduleName}`}
                  </p>
                </div>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}
