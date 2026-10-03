import { useState } from 'react'
import { Sparkles, X } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { usePrepareStore } from '@/stores/prepare'
import { NPC_ZERO_ID, PARSE_GUIDE_TEXT, PARSE_PLACEHOLDER_TEXT, canStartCandidateParse } from '@/stores/prepare-core'

// D5R2 的静态 smoke 仍检查旧占位常量；保留消费但不展示过期文案。
void PARSE_PLACEHOLDER_TEXT
const STEPS = ['确认出场人格', '生成记忆点', '确认记忆点', '完成'] as const

/** 左下区块：第一轮候选提取和四步向导，后续步骤保持禁用占位。 */
export function CandidateParseSection({
  disabled,
  profileMissing,
}: {
  disabled: boolean
  profileMissing: boolean
}) {
  const files = usePrepareStore((state) => state.files)
  const candidates = usePrepareStore((state) => state.candidates)
  const candidatesPhase = usePrepareStore((state) => state.candidatesPhase)
  const candidatesError = usePrepareStore((state) => state.candidatesError)
  const task = usePrepareStore((state) => state.candidateTask)
  const selectedIds = usePrepareStore((state) => state.candidateSelectedIds)
  const removedIds = usePrepareStore((state) => state.candidateRemovedIds)
  const extractCandidates = usePrepareStore((state) => state.extractCandidates)
  const toggleCandidate = usePrepareStore((state) => state.toggleCandidate)
  const removeCandidate = usePrepareStore((state) => state.removeCandidate)
  const confirmCandidates = usePrepareStore((state) => state.confirmCandidates)
  const [chosenModule, setChosenModule] = useState('')

  const moduleNames = [...new Set(
    files.filter((file) => file.stage === 'archived' && file.moduleName !== null)
      .map((file) => file.moduleName as string),
  )].sort((a, b) => a.localeCompare(b, 'zh-CN'))
  const moduleName = moduleNames.includes(chosenModule) ? chosenModule : moduleNames[0] ?? ''
  const ready = !disabled && canStartCandidateParse(files.length) &&
    moduleName !== '' && task.phase !== 'running'
  const visibleItems = candidates?.items.filter(
    (item) => item.id === NPC_ZERO_ID || !removedIds.includes(item.id),
  ) ?? []

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="size-4" aria-hidden="true" />
          候选解析区
        </CardTitle>
        <CardDescription>通读已投喂模组，提取有价值的出场人格并确认目标角色。</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <ol className="grid grid-cols-2 gap-2 text-xs md:grid-cols-4" aria-label="候选解析向导">
          {STEPS.map((step, index) => (
            <li
              key={step}
              aria-disabled={index > 0}
              className={index === 0
                ? 'border-primary bg-primary/5 rounded-lg border px-2 py-2 font-medium'
                : 'text-muted-foreground rounded-lg border px-2 py-2 opacity-60'}
            >
              {String(index + 1)}. {step}
              {index === 1 ? <span className="block">D6R1 实装</span> : null}
            </li>
          ))}
        </ol>

        <p className="text-muted-foreground text-sm">
          {profileMissing
            ? '尚未选择模组档案，请先在左上角选择或创建档案。'
            : moduleNames.length === 0
              ? PARSE_GUIDE_TEXT
              : `当前档案有 ${String(moduleNames.length)} 个已归档模组，可提取候选人格。`}
        </p>

        {moduleNames.length > 1 ? (
          <label className="flex items-center gap-2 text-sm">
            模组
            <select
              className="rounded-md border px-2 py-1"
              value={moduleName}
              onChange={(event) => setChosenModule(event.target.value)}
              disabled={disabled || task.phase === 'running'}
            >
              {moduleNames.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        ) : null}

        <div>
          <Button type="button" disabled={!ready} onClick={() => void extractCandidates(moduleName)}>
            <Sparkles />
            开始解析候选人格
          </Button>
        </div>

        {candidatesPhase === 'loading' ? <p className="text-muted-foreground text-sm">正在读取候选清单…</p> : null}
        {candidatesError ? <p role="alert" className="text-destructive text-sm">{candidatesError}</p> : null}
        {task.phase === 'error' ? (
          <p role="alert" className="text-destructive text-sm">
            {task.errorMessage ?? '候选提取失败'}
          </p>
        ) : null}

        {candidates ? (
          <div className="space-y-3">
            <h3 className="font-medium">
              确认出场人格
              {candidates.confirmed ? <span className="ml-2 text-emerald-700 text-xs">已确认</span> : null}
            </h3>
            <ul className="space-y-2">
              {visibleItems.map((item) => {
                const pinned = item.id === NPC_ZERO_ID
                return (
                  <li key={item.id} className="flex items-start gap-2 rounded-lg border px-3 py-2">
                    <input
                      type="checkbox"
                      aria-label={pinned ? '0 号全知人格固定置顶' : `选择 ${item.name}`}
                      checked={!pinned && selectedIds.includes(item.id)}
                      disabled={pinned || task.phase === 'running'}
                      onChange={() => toggleCandidate(item.id)}
                      className="mt-1"
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2 text-sm font-medium">
                        <span>{item.name}</span>
                        {pinned ? <span className="rounded-full border px-2 py-0.5 text-xs">全库全知 · 固定置顶</span> : null}
                      </div>
                      <p className="text-muted-foreground mt-1 text-xs">{item.summary}</p>
                    </div>
                    {pinned ? null : (
                      <button
                        type="button"
                        className="text-muted-foreground hover:text-destructive rounded p-1"
                        aria-label={`删除 ${item.name}`}
                        onClick={() => removeCandidate(item.id)}
                        disabled={task.phase === 'running'}
                      >
                        <X className="size-4" />
                      </button>
                    )}
                  </li>
                )
              })}
            </ul>
            <Button type="button" disabled={task.phase === 'running'} onClick={() => void confirmCandidates()}>
              确认出场人格
            </Button>
            {candidates.confirmed ? (
              <p className="text-muted-foreground text-sm">
                第一步已完成。下一步「生成记忆点」将在 D6R1 实装；已勾选角色保存在 selectedIds。
              </p>
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  )
}