import { CurtainIcon } from '@/components/ui/curtain-icon'
import { useRef } from 'react'
import { FileText, LoaderCircle, RefreshCw, Upload } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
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

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const busy = uploading || taskIsActive(task)

  return (
    <Card className="prepare-panel">
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <CurtainIcon name="upload" fallback={Upload} />
          原始模组文件
        </CardTitle>
        <CardDescription>
          上传模组并建立知识库。支持 {UPLOAD_EXTENSIONS.join(' / ')}，单文件 ≤{' '}
          {formatBytes(MAX_UPLOAD_BYTES)}。
        </CardDescription>
      </CardHeader>
      <CardContent role="region" aria-label="原始模组文件内容" tabIndex={0}
        className="prepare-panel-content flex flex-col gap-4">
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
            onClick={() => fileInputRef.current?.click()}
          >
            {busy ? <LoaderCircle className="animate-spin" /> : <CurtainIcon name="upload" fallback={Upload} />}
            上传模组
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={disabled || filesPhase === 'loading'}
            onClick={() => void refreshFiles()}
          >
            <RefreshCw className={filesPhase === 'loading' ? 'animate-spin' : undefined} />
            刷新
          </Button>
          <span className="text-muted-foreground text-xs">
            「待归档」= 尚在 inbox 中转；「已归档」= 已落入该模组的归档目录。
          </span>
        </div>

        {profileMissing ? (
          <p className="text-muted-foreground text-sm">
            尚未选择模组档案，请先在左上角选择或创建档案后再上传模组。
          </p>
        ) : null}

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

        {filesErrorMessage === null ? null : (
          <p role="alert" className="text-destructive text-sm">{filesErrorMessage}</p>
        )}

        {filesPhase === 'loading' ? (
          <p className="text-muted-foreground text-sm">正在读取模组文件清单…</p>
        ) : files.length === 0 ? (
          <p className="text-muted-foreground text-sm">
            尚未上传模组文件；上传后在此按卡片陈列。
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {files.map((file) => (
              <li
                key={`${file.stage}-${file.moduleName ?? ''}-${file.name}`}
                className="flex items-start gap-3 rounded-xl border px-3 py-2.5"
              >
                <FileText className="text-muted-foreground size-4 shrink-0" aria-hidden="true" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium break-all">{file.name}</span>
                    <span className="text-muted-foreground rounded-full border px-2 py-0.5 text-2xs">
                      {stageLabel(file.stage)}
                    </span>
                  </div>
                  <p className="text-muted-foreground mt-1 text-xs">
                    {formatBytes(file.sizeBytes)}
                    {file.moduleName === null ? '' : ` · 所属模组：${file.moduleName}`}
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