import { BookOpen, LoaderCircle, RefreshCw, ShieldCheck } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useVaultStore } from '@/stores/vault'

/** 全局知识库只读信息区：版本 / 条目数 / 构建时间 / 来源声明；无任何写入口。 */
export function CorpusSection({ disabled }: { disabled: boolean }) {
  const phase = useVaultStore((state) => state.corpusPhase)
  const view = useVaultStore((state) => state.corpusView)
  const errorCode = useVaultStore((state) => state.corpusErrorCode)
  const errorMessage = useVaultStore((state) => state.corpusErrorMessage)
  const refresh = useVaultStore((state) => state.refreshCorpus)

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <BookOpen className="size-4" aria-hidden="true" />
          全局知识库（只读）
        </CardTitle>
        <CardDescription>
          《5E不全书》语料随应用随包内置，装完即用；更新随《帷幕》新版本发布。
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {disabled ? (
          <p className="text-muted-foreground text-sm">后端未就绪，暂不能读取知识库信息。</p>
        ) : phase === 'idle' || phase === 'loading' ? (
          <p className="text-muted-foreground flex items-center gap-2 text-sm">
            <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
            正在读取知识库信息…
          </p>
        ) : phase === 'error' ? (
          <div
            role="alert"
            className="border-destructive/40 bg-destructive/10 text-destructive flex flex-col gap-2 rounded-lg border px-4 py-3 text-sm"
          >
            <span className="font-medium">
              {errorCode === 'CORPUS_NOT_FOUND' ? '知识库不可用' : '知识库信息读取失败'}
            </span>
            <span className="break-all">{errorMessage ?? '未知错误'}</span>
            <span className="text-xs opacity-80">
              {errorCode === 'CORPUS_NOT_FOUND'
                ? '请重新安装应用；本页不会提供上传、替换或删除入口。'
                : '可稍后重试；本页仅执行只读读取。'}
            </span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="self-start"
              onClick={() => void refresh()}
            >
              <RefreshCw className="size-3.5" aria-hidden="true" />
              重新读取
            </Button>
          </div>
        ) : view === null ? (
          <p className="text-muted-foreground text-sm">知识库信息为空。</p>
        ) : (
          <>
            <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <MetadataItem label="语料版本" value={view.corpusVersion} mono />
              <MetadataItem label="文档条目数" value={view.docCountText} />
              <MetadataItem label="切块数" value={view.chunkCountText} />
              <MetadataItem label="构建时间" value={view.builtAtText} />
            </dl>

            <div className="grid gap-2 rounded-xl border bg-muted/30 px-4 py-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
              {view.counters.map((item) => (
                <div key={item.label} className="flex items-center justify-between gap-3">
                  <dt className="text-muted-foreground">{item.label}</dt>
                  <dd className="font-medium tabular-nums">{item.value}</dd>
                </div>
              ))}
            </div>

            <div className="border-border bg-muted/20 rounded-xl border px-4 py-3 text-sm">
              <p className="flex items-center gap-2 font-medium">
                <ShieldCheck className="size-4" aria-hidden="true" />
                来源与合规声明
              </p>
              <ul className="text-muted-foreground mt-2 list-disc space-y-1.5 pl-5 text-xs leading-5">
                <li>
                  规则知识库来源：开源项目《5E不全书》（GPL-3.0，
                  https://github.com/DND5eChm/DND5e_chm）。
                </li>
                <li>
                  预设人格之社区二创角色设定：真言社组织贡献（中文社区二创，非威世智官设）。
                </li>
                <li>
                  不提供原文浏览 / 检索 UI；需要完整原文时请访问上游源仓库。本页仅只读展示随包语料元数据。
                </li>
              </ul>
              <p className="text-muted-foreground mt-2 text-xs leading-5">{view.sourceStatement}</p>
            </div>
          </>
        )}
      </CardContent>
    </Card>
  )
}

function MetadataItem({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="rounded-xl border bg-muted/20 px-3 py-2">
      <dt className="text-muted-foreground text-xs">{label}</dt>
      <dd className={mono ? 'mt-1 break-all font-mono text-xs' : 'mt-1 break-all text-sm font-medium'}>
        {value}
      </dd>
    </div>
  )
}
