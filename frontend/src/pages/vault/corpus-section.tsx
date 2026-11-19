import { LoaderCircle, RefreshCw } from 'lucide-react'
import { Link } from 'react-router'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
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
        <div className="flex items-center justify-between gap-2">
          <CardTitle role="heading" aria-level={2}>全局知识库</CardTitle>
          <span className="text-muted-foreground text-xs">随应用更新 · 只读</span>
        </div>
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
            <dl className="grid gap-4 sm:grid-cols-2">
              <MetadataItem label="文档条目数" value={view.docCountText} />
              <MetadataItem label="切块数" value={view.chunkCountText} />
            </dl>

            <details className="border-border/50 border-t pt-3">
              <summary className="w-fit cursor-pointer text-sm font-medium">版本详情</summary>
              <dl className="bg-muted/50 mt-3 grid gap-3 rounded-lg p-3 sm:grid-cols-2">
                <MetadataItem label="语料版本" value={view.corpusVersion} mono />
                <MetadataItem label="构建时间" value={view.builtAtText} />
                {view.counters.map((item) => <MetadataItem key={item.label} label={item.label} value={item.value} />)}
              </dl>
            </details>

            <details className="text-sm">
              <summary className="w-fit cursor-pointer font-medium">来源与合规 · 5E不全书（GPL-3.0）</summary>
              <p className="text-muted-foreground my-2 text-xs leading-5 wrap-anywhere">{view.sourceStatement}</p>
              <Link to="/about" className="text-primary text-xs underline underline-offset-2">查看来源链接与完整声明</Link>
            </details>
          </>
        )}
      </CardContent>
    </Card>
  )
}

function MetadataItem({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-muted-foreground text-xs">{label}</dt>
      <dd className={mono ? 'mt-1 font-mono text-xs wrap-anywhere' : 'mt-1 font-semibold tabular-nums'}>
        {value}
      </dd>
    </div>
  )
}
