import { CurtainIcon } from '@/components/ui/curtain-icon'
import { EmptyState } from '@/components/ui/empty-state'
import { LoaderCircle, Search } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { useVaultStore } from '@/stores/vault'
import type { RetrievalScope } from '@/stores/vault-core'

const SCOPE_OPTIONS = [
  { value: 'global', label: '全局知识库', hint: '随包《5E不全书》规则库' },
  { value: 'module', label: '当前模组库', hint: '需要左上角先选择档案' },
  { value: 'npc', label: 'NPC 记忆点', hint: 'NPC 记忆点库建成后实装（D7）' },
] as const

/** 检索调试区：查询框 + Top-N 命中列表，用于自证前端检索链路可用。 */
export function RetrievalSection({
  disabled,
  activeProfile,
}: {
  disabled: boolean
  activeProfile: string | null
}) {
  const retrieval = useVaultStore((state) => state.retrieval)
  const setQuery = useVaultStore((state) => state.setRetrievalQuery)
  const setTopK = useVaultStore((state) => state.setRetrievalTopK)
  const setScope = useVaultStore((state) => state.setRetrievalScope)
  const runRetrieval = useVaultStore((state) => state.runRetrieval)

  const loading = retrieval.phase === 'loading'
  const canSubmit = !disabled && !loading && retrieval.query.trim() !== ''

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <CurtainIcon name="search" fallback={Search} />
          检索调试区
        </CardTitle>
        <CardDescription>
          查询本地知识库并查看 titlePath / score / channel；输入「火球术」可自证 M2 检索可用。
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {disabled ? (
          <p className="text-muted-foreground text-sm">后端未就绪，暂不能发起检索。</p>
        ) : (
          <>
            <form
              className="flex flex-col gap-3"
              onSubmit={(event) => {
                event.preventDefault()
                if (canSubmit) {
                  void runRetrieval(activeProfile)
                }
              }}
            >
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  value={retrieval.query}
                  disabled={loading}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="输入检索问题，例如：火球术"
                  className="border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-10 min-w-0 flex-1 rounded-lg border px-3 text-sm outline-none focus-visible:ring-3 disabled:opacity-60"
                />
                <Button type="submit" disabled={!canSubmit}>
                  {loading ? <LoaderCircle className="animate-spin" /> : <CurtainIcon name="search" fallback={Search} />}
                  检索
                </Button>
              </div>

              <div className="flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
                <fieldset className="min-w-0">
                  <legend className="mb-2 text-sm font-medium">检索范围</legend>
                  <RadioGroup
                    value={retrieval.scope}
                    disabled={loading}
                    onValueChange={(next) => {
                      if (next === 'global' || next === 'module' || next === 'npc') {
                        setScope(next satisfies RetrievalScope)
                      }
                    }}
                    className="gap-2 sm:flex sm:flex-wrap"
                  >
                    {SCOPE_OPTIONS.map((option) => (
                      <label
                        key={option.value}
                        htmlFor={`retrieval-scope-${option.value}`}
                        className="hover:bg-muted/60 flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2 transition-colors"
                      >
                        <RadioGroupItem
                          value={option.value}
                          id={`retrieval-scope-${option.value}`}
                          className="mt-0.5"
                        />
                        <span className="flex flex-col gap-0.5">
                          <span className="text-sm font-medium">{option.label}</span>
                          <span className="text-muted-foreground text-xs">{option.hint}</span>
                        </span>
                      </label>
                    ))}
                  </RadioGroup>
                </fieldset>

                <label className="flex items-center gap-2 text-sm">
                  <span className="whitespace-nowrap">Top-N</span>
                  <select
                    value={String(retrieval.topK)}
                    disabled={loading}
                    onChange={(event) => setTopK(Number(event.target.value))}
                    className="border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-9 rounded-lg border px-2 text-sm outline-none focus-visible:ring-3 disabled:opacity-60"
                  >
                    {Array.from({ length: 20 }, (_, index) => index + 1).map((value) => (
                      <option key={value} value={value}>
                        {value}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            </form>

            <RetrievalResult
              phase={retrieval.phase}
              hits={retrieval.hits}
              notice={retrieval.notice}
              errorCode={retrieval.errorCode}
              errorMessage={retrieval.errorMessage}
              scope={retrieval.scope}
            />
          </>
        )}
      </CardContent>
    </Card>
  )
}

function RetrievalResult({
  phase,
  hits,
  notice,
  errorCode,
  errorMessage,
  scope,
}: {
  phase: string
  hits: readonly {
    docId: string
    titlePath?: string | null
    score: number
    channel: string
    scope: string
  }[]
  notice: string | null
  errorCode: string | null
  errorMessage: string | null
  scope: RetrievalScope
}) {
  if (phase === 'idle') {
    return (
      <p className="text-muted-foreground text-sm">
        输入问题后检索；结果会展示标题路径、分数与命中通道。当前范围：{scopeLabel(scope)}。
      </p>
    )
  }
  if (phase === 'loading') {
    return (
      <p className="text-muted-foreground flex items-center gap-2 text-sm">
        <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
        正在检索…
      </p>
    )
  }
  if (phase === 'notice' || phase === 'empty') {
    return (
      <EmptyState illustration={phase === 'empty' ? 'retrieval' : undefined}>
        {notice ?? '暂无结果。'}
      </EmptyState>
    )
  }
  if (phase === 'error') {
    return (
      <div
        role="alert"
        className="border-destructive/40 bg-destructive/10 text-destructive rounded-lg border px-4 py-3 text-sm"
      >
        <p className="font-medium">检索失败</p>
        <p className="mt-1 break-all">{errorMessage ?? '未知错误'}</p>
        {errorCode === null ? null : <p className="mt-1 text-xs opacity-80">错误码：{errorCode}</p>}
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-2" data-testid="retrieval-hit-list">
      <p className="text-muted-foreground text-xs">命中 {hits.length} 条</p>
      <ol className="flex flex-col gap-2">
        {hits.map((hit, index) => (
          <li key={`${hit.scope}-${hit.docId}-${String(index)}`} className="rounded-xl border px-3 py-2.5">
            <div className="flex items-start gap-3">
              <span className="text-muted-foreground w-6 shrink-0 text-right text-xs tabular-nums">
                {index + 1}
              </span>
              <div className="min-w-0 flex-1">
                <p className="break-all text-sm font-medium">{hit.titlePath ?? hit.docId}</p>
                <p className="text-muted-foreground mt-1 break-all text-xs">{hit.docId}</p>
                <div className="text-muted-foreground mt-2 flex flex-wrap items-center gap-2 text-xs">
                  <span className="rounded-full border px-2 py-0.5 tabular-nums">
                    score {hit.score.toFixed(4)}
                  </span>
                  <span className="rounded-full border px-2 py-0.5">channel {hit.channel}</span>
                  <span className="rounded-full border px-2 py-0.5">scope {hit.scope}</span>
                </div>
              </div>
            </div>
          </li>
        ))}
      </ol>
    </div>
  )
}

function scopeLabel(scope: RetrievalScope): string {
  if (scope === 'module') {
    return '当前模组库'
  }
  if (scope === 'npc') {
    return 'NPC 记忆点'
  }
  return '全局知识库'
}
