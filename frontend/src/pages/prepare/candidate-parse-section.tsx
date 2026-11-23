import { EmptyState } from '@/components/ui/empty-state'
import { useState } from 'react'
import { Sparkles, X } from 'lucide-react'
import { Link } from 'react-router'
import type { components } from '@/api/schema'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { usePrepareStore } from '@/stores/prepare'
import { usePresetStore } from '@/stores/presets'
import { visiblePresetGroups } from '@/stores/presets-core'
import { useSettingsStore } from '@/stores/settings'
import { NPC_ZERO_ID, PARSE_GUIDE_TEXT, canStartCandidateParse, memoryPointsCanGenerate, assembledCharacterIds, assemblyDisabled } from '@/stores/prepare-core'

import { PresetSelect } from './preset-select'

const STEPS = ['确认角色', '生成记忆点', '确认记忆点', '可装配'] as const

function EvidenceCitation({ source, quote, label }: {
  source?: components['schemas']['SourceLocation'] | null
  quote?: string | null
  label: string
}) {
  return (
    <figure className="text-muted-foreground mt-1 border-l-2 pl-2 text-xs">
      {source && <figcaption className="mb-1 break-all">{[
        source.file,
        source.page == null ? null : `第 ${String(source.page)} 页`,
        `第 ${String(source.paragraph)} 段`,
        source.section,
      ].filter(Boolean).join(' · ')}</figcaption>}
      {quote && <blockquote aria-label={label} className="whitespace-pre-wrap">{quote}</blockquote>}
    </figure>
  )
}

/** 左下区块：候选提取与第二轮记忆点生成、分页确认四步向导。 */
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
  const memoryPointTask = usePrepareStore((state) => state.memoryPointTask)
  const memoryPoints = usePrepareStore((state) => state.memoryPoints)
  const memoryPointsPhase = usePrepareStore((state) => state.memoryPointsPhase)
  const memoryPointsError = usePrepareStore((state) => state.memoryPointsError)
  const removedPointIds = usePrepareStore((state) => state.removedPointIds)
  const memoryPointsSaving = usePrepareStore((state) => state.memoryPointsSaving)
  const generateMemoryPoints = usePrepareStore((state) => state.generateMemoryPoints)
  const cancelMemoryPointTask = usePrepareStore((state) => state.cancelMemoryPointTask)
  const removePoint = usePrepareStore((state) => state.removePoint)
  const confirmMemoryPoints = usePrepareStore((state) => state.confirmMemoryPoints)
  const npcRoster = usePrepareStore((state) => state.npcRoster)
  const assemblyTask = usePrepareStore((state) => state.assemblyTask)
  const presetAssemblyId = usePrepareStore((state) => state.presetAssemblyId)
  const assemblyError = usePrepareStore((state) => state.assemblyError)
  const assembleGenerate = usePrepareStore((state) => state.assembleGenerate)
  const assemblePreset = usePrepareStore((state) => state.assemblePreset)
  const cancelAssemblyTask = usePrepareStore((state) => state.cancelAssemblyTask)
  const clearCandidates = usePrepareStore((state) => state.clearCandidates)
  const candidatesClearing = usePrepareStore((state) => state.candidatesClearing)
  const presetLibrary = usePresetStore((state) => state.library)
  const presetGroups = visiblePresetGroups(presetLibrary?.groups ?? [])
  const presetPhase = usePresetStore((state) => state.phase)
  const presetError = usePresetStore((state) => state.errorMessage)
  const refreshLibrary = usePresetStore((state) => state.refreshLibrary)
  const [chosenPresets, setChosenPresets] = useState<Record<string, string>>({})
  const [page, setPage] = useState(0)
  const [chosenModule, setChosenModule] = useState('')

  const moduleNames = [...new Set(
    files.filter((file) => file.stage === 'archived' && file.moduleName !== null)
      .map((file) => file.moduleName as string),
  )].sort((a, b) => a.localeCompare(b, 'zh-CN'))
  const moduleName = moduleNames.includes(chosenModule) ? chosenModule : moduleNames[0] ?? ''
  const ready = !disabled && canStartCandidateParse(files.length) &&
    moduleName !== '' && task.phase !== 'running' && memoryPointTask.phase !== 'running' && !memoryPointsSaving && !candidatesClearing
  const visibleItems = candidates?.items.filter(
    (item) => item.id === NPC_ZERO_ID || !removedIds.includes(item.id),
  ) ?? []

  const candidatesReady = candidates !== null && task.phase !== 'running' &&
    memoryPointsCanGenerate(candidates.confirmed, candidates.selectedIds, selectedIds, removedIds)
  const memoryRunning = memoryPointTask.phase === 'running'
  const memoryState = candidatesReady && memoryPoints?.moduleName === candidates?.moduleName &&
    memoryPoints.moduleId === candidates?.moduleId && memoryPoints.generatedAt >= (candidates?.confirmedAt ?? '') &&
    !memoryRunning ? memoryPoints : null
  const configuredMemory = useSettingsStore((state) => state.memoryPointsEnabled)
  const manualMemory = candidates ? candidates.memoryPointsEnabled ?? true : configuredMemory
  const steps = manualMemory ? STEPS : ['确认角色', '自动解析', '可装配']
  const currentStep = manualMemory
    ? memoryState?.confirmed ? 3 : memoryState ? 2 : candidatesReady ? 1 : 0
    : memoryState?.confirmed ? 2 : candidatesReady ? 1 : 0
  const pageCount = memoryState?.items.length ?? 0
  const pageIndex = Math.min(page, Math.max(0, pageCount - 1))
  const character = memoryState?.items[pageIndex]
  const assembled = assembledCharacterIds(npcRoster, candidates)
  const assemblyBusy = assemblyTask.phase === 'running' || presetAssemblyId !== null || candidatesClearing
  const parsedItems = visibleItems.filter((item) => item.id === NPC_ZERO_ID || (memoryState?.confirmed && candidates?.selectedIds.includes(item.id)))
    .sort((left, right) => Number(right.id === NPC_ZERO_ID) - Number(left.id === NPC_ZERO_ID))
  const canRetryAutomaticMemory = candidatesReady && !memoryRunning &&
    (!memoryState || memoryState.failedCharacters.length > 0)

  return (
    <Card className="prepare-panel">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle role="heading" aria-level={2}>候选解析区</CardTitle>
          <div className="flex items-center gap-1">
            {candidates ? <Button type="button" size="xs" variant="ghost" disabled={!ready}
              onClick={() => void extractCandidates(moduleName)}>重新解析</Button> : null}
            <Button asChild variant="ghost" size="xs">
              <Link to="/settings" title="在设置中选择记忆点处理方式">记忆点：{manualMemory ? '手动' : '自动'}</Link>
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent role="region" aria-label="候选解析区内容" tabIndex={0}
        className="prepare-panel-content flex flex-col gap-3">
        <ol className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs" aria-label="候选解析向导">
          {steps.map((step, index) => (
            <li
              key={step}
              aria-current={index === currentStep ? 'step' : undefined}
              className={index === currentStep
                ? 'bg-primary/15 rounded px-2 py-1 font-semibold'
                : 'text-muted-foreground'}
            >
              {String(index + 1)}. {step}
            </li>
          ))}
        </ol>

        {!disabled && moduleNames.length === 0
          ? <p className="text-muted-foreground text-sm">{PARSE_GUIDE_TEXT}</p>
          : null}

        {moduleNames.length > 1 ? (
          <label className="flex items-center gap-2 text-sm">
            模组
            <select
              className="rounded-md border px-2 py-1"
              value={moduleName}
              onChange={(event) => setChosenModule(event.target.value)}
              disabled={disabled || task.phase === 'running' || memoryRunning}
            >
              {moduleNames.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        ) : null}

        {!candidates ? <div>
          <Button type="button" size="sm"
            disabled={!ready} aria-describedby={profileMissing ? 'prepare-profile-required' : undefined}
            onClick={() => void extractCandidates(moduleName)}>
            <Sparkles />开始解析
          </Button>
        </div> : null}

        {candidatesPhase === 'loading' ? <p className="text-muted-foreground text-sm">正在读取候选清单…</p> : null}
        {candidatesError ? <p role="alert" className="text-destructive text-sm">{candidatesError}</p> : null}
        {task.phase === 'error' ? (
          <p role="alert" className="text-destructive text-sm">
            {task.errorMessage ?? '候选提取失败'}
          </p>
        ) : null}

        {candidates ? (
          <details open={!candidatesReady} className="border-border/50 border-t pt-2">
            <summary className="cursor-pointer text-sm font-semibold">
              {candidatesReady ? '出场人格已确认' : '确认出场人格'}
            </summary>
            <fieldset disabled={disabled || memoryRunning || memoryPointsSaving || candidatesClearing} className="mt-3 space-y-3">
              <ul className="space-y-2">
                {visibleItems.map((item) => {
                  const pinned = item.id === NPC_ZERO_ID
                  return (
                    <li key={item.id} className="bg-muted/40 flex items-start gap-2 rounded-lg px-3 py-2">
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
                          {item.identity && <span className="text-muted-foreground text-xs">{item.identity}</span>}
                          {item.aliases?.length ? <span className="text-muted-foreground text-xs">别名 {item.aliases.join('、')}</span> : null}
                          {pinned ? <span className="rounded-full border px-2 py-0.5 text-xs">全库全知 · 固定置顶</span> : null}
                        </div>
                        <p className="text-muted-foreground mt-1 text-xs">{item.summary}</p>
                        {item.source && <EvidenceCitation source={item.source} quote={item.sourceQuote} label="候选原文出处" />}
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
                  {manualMemory ? '第一步已完成，可为已确认的目标角色生成记忆点。' : '出场人格已确认，全部有效记忆点将自动接受。'}
                </p>
              ) : null}
            </fieldset>
          </details>
        ) : null}

        {((manualMemory && candidates !== null) || canRetryAutomaticMemory || memoryRunning ||
          memoryPointTask.phase === 'error' || memoryPointsPhase === 'loading' || memoryPointsError ||
          (memoryPointTask.phase === 'idle' && memoryPointTask.stage && !memoryState)) ? (
          <section className="space-y-3" aria-label="生成记忆点">
            {manualMemory || canRetryAutomaticMemory ? <Button type="button" variant={memoryState ? 'outline' : 'default'} disabled={disabled || !candidatesReady || memoryRunning || memoryPointsSaving || candidatesClearing}
              onClick={() => { setPage(0); void generateMemoryPoints(candidates?.moduleName ?? '') }}>
              {manualMemory ? memoryState ? '重新生成全部记忆点' : '生成记忆点' : '重试自动解析记忆点'}
            </Button> : null}
            {!candidatesReady ? <p className="text-muted-foreground text-sm">请先确认出场人格并选择目标角色；有未保存的修改时请重新确认。</p> : null}
            {memoryRunning ? (
              <div className="space-y-2" role="status">
                <p className="text-sm">{memoryPointTask.stage} · {String(memoryPointTask.percent)}%</p>
                <progress className="w-full" value={memoryPointTask.percent} max={100} aria-label="记忆点生成进度" />
                <Button type="button" variant="outline" disabled={memoryPointTask.taskId === null} onClick={() => void cancelMemoryPointTask()}>取消生成</Button>
              </div>
            ) : null}
            {memoryPointTask.phase === 'idle' && memoryPointTask.stage ? <p className="text-muted-foreground text-sm">{memoryPointTask.stage}</p> : null}
            {memoryPointTask.phase === 'error' ? <p role="alert" className="text-destructive text-sm">{memoryPointTask.errorMessage ?? '记忆点生成失败，请重试。'}</p> : null}
            {memoryPointsPhase === 'loading' ? <p className="text-muted-foreground text-sm">正在读取记忆点…</p> : null}
            {memoryPointsError ? <p role="alert" className="text-destructive text-sm">{memoryPointsError}</p> : null}
          </section>
        ) : null}

        {manualMemory && memoryState ? (
          <section className="space-y-3" aria-label="确认记忆点">
            <h3 className="font-medium">确认记忆点</h3>
            {memoryState.truncated ? <p className="text-muted-foreground text-sm">部分角色的证据超过输入上限，请核对记忆点是否完整。</p> : null}
            {memoryState.failedCharacters.length > 0 ? (
              <div role="alert" className="text-destructive rounded-lg border px-3 py-2 text-sm">
                <p>以下角色生成失败；点击「重新生成全部记忆点」可重试，整体覆盖当前结果。</p>
                <ul>{memoryState.failedCharacters.map((failed) => <li key={failed.characterId}>{failed.characterName}：{failed.reason}</li>)}</ul>
              </div>
            ) : null}
            {character ? (
              <>
                <div className="flex items-center justify-between gap-2 text-sm">
                  <Button type="button" variant="outline" disabled={pageIndex === 0} onClick={() => setPage(pageIndex - 1)}>上一页</Button>
                  <span aria-live="polite">{character.characterName} · {String(pageIndex + 1)}/{String(pageCount)}</span>
                  <Button type="button" variant="outline" disabled={pageIndex + 1 >= pageCount} onClick={() => setPage(pageIndex + 1)}>下一页</Button>
                </div>
                <ul className="space-y-2">
                  {character.points.filter((point) => !removedPointIds.includes(point.id)).map((point) => (
                    <li key={point.id} className="flex items-start gap-2 rounded-lg border px-3 py-2">
                      <div className="min-w-0 flex-1">
                        <p className="text-sm">{point.text}</p>
                        <EvidenceCitation source={point.source} quote={point.sourceQuote} label="记忆点原文出处" />
                      </div>
                      {!memoryState.confirmed ? <button type="button" className="text-muted-foreground hover:text-destructive rounded p-1"
                        aria-label={`删除记忆点 ${point.text}`} disabled={disabled || memoryPointsSaving} onClick={() => removePoint(point.id)}><X className="size-4" /></button> : null}
                    </li>
                  ))}
                </ul>
                {character.points.every((point) => removedPointIds.includes(point.id)) ? <EmptyState illustration="candidates">此角色暂无记忆点。</EmptyState> : null}
              </>
            ) : <EmptyState illustration="candidates">暂无成功生成的角色，请重新生成全部记忆点。</EmptyState>}
            {!memoryState.confirmed ? <Button type="button" disabled={disabled || memoryPointsSaving || memoryRunning || pageCount === 0}
              onClick={() => void confirmMemoryPoints()}>{memoryPointsSaving ? '正在定稿' : '确认定稿'}</Button> : null}
            {memoryState.confirmed ? <p role="status" className="text-emerald-700 dark:text-emerald-300 text-sm">
              记忆点已定稿
              {memoryState.confirmedAt ? <time className="text-muted-foreground ml-2 text-xs" dateTime={memoryState.confirmedAt}>
                确认时间：{new Date(memoryState.confirmedAt).toLocaleString('zh-CN')}
              </time> : null}
            </p> : null}
          </section>
        ) : null}
        {!manualMemory && memoryState ? <div role="status" className="text-muted-foreground text-sm">
          <p>已自动接受 {memoryState.items.reduce((total, item) => total + item.points.length, 0)} 个记忆点。</p>
          {memoryState.truncated ? <p>部分角色的证据超过输入上限。</p> : null}
          {memoryState.failedCharacters.length > 0 ? <p role="alert" className="text-destructive">部分人格的记忆点解析失败，可重试自动解析；已解析内容仍可查看。</p> : null}
        </div> : null}
        {candidates && parsedItems.length > 0 ? (
          <section className="space-y-2" aria-label="已解析完毕的候选人格">
            <h3 className="text-base font-semibold">装配 NPC</h3>
            <ul className="space-y-3">
              {parsedItems.map((item) => {
                const pinned = item.id === NPC_ZERO_ID
                const points = pinned ? [] : memoryState?.items.find((row) => row.characterId === item.id)?.points ?? []
                const failed = memoryState?.failedCharacters.find((row) => row.characterId === item.id)
                const locked = assemblyDisabled(item.id, assembled, disabled || memoryRunning || memoryPointsSaving || assemblyBusy)
                const presetId = chosenPresets[item.id] ?? ''
                return (
                  <li key={item.id} className="bg-muted/40 rounded-lg px-3 py-2">
                    <details>
                      <summary className="cursor-pointer text-sm font-medium">
                        {item.name}
                        {pinned ? <span className="text-muted-foreground ml-2 text-xs">全库全知</span> : null}
                        {assembled.has(item.id) ? <span className="ml-2 text-emerald-700 dark:text-emerald-300 text-xs">已装配</span> : null}
                      </summary>
                      <p className="text-muted-foreground mt-2 whitespace-pre-wrap text-sm">{item.summary}</p>
                      {failed ? <p role="alert" className="text-destructive mt-2 text-sm">记忆点生成失败：{failed.reason}；装配时记忆点留空。</p> : null}
                      <ul className="mt-2 space-y-2" aria-label={`${item.name} 的定稿记忆点`}>
                        {points.map((point) => <li key={point.id} className="text-sm">
                          <p>{point.text}</p>
                          <EvidenceCitation source={point.source} quote={point.sourceQuote} label="记忆点原文出处" />
                        </li>)}
                      </ul>
                      {points.length === 0 ? <EmptyState illustration={pinned ? undefined : "candidates"}>{pinned ? '0 号使用全库知识，无记忆点。' : '此角色暂无定稿记忆点，可空知识装配。'}</EmptyState> : null}
                    </details>
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      {manualMemory && !pinned ? <Button type="button" variant="outline" disabled={disabled || memoryRunning || memoryPointsSaving || assemblyBusy}
                        onClick={() => { setPage(0); void generateMemoryPoints(candidates.moduleName, item.id) }}>重新生成记忆点</Button> : null}
                      <Button type="button" size="sm" variant={assembled.has(item.id) ? 'outline' : 'default'}
                        disabled={locked} onClick={() => void assembleGenerate(item.id)}>直接生成 NPC</Button>
                      <PresetSelect
                        label={`为 ${item.name} 选择预设`}
                        groups={presetGroups}
                        value={presetId}
                        disabled={locked}
                        onFocus={() => { if (presetPhase === 'idle') void refreshLibrary() }}
                        onValueChange={(value) => setChosenPresets((current) => ({ ...current, [item.id]: value }))}
                      />
                      <Button type="button" size="sm" variant="outline" disabled={locked || presetId === ''}
                        onClick={() => void assemblePreset(item.id, presetId)}>代入预设</Button>
                    </div>

                  </li>
                )
              })}
            </ul>
            {presetPhase === 'loading' ? <p className="text-muted-foreground text-sm">正在读取预设人格</p> : null}
            {presetError ? <div role="alert" className="text-destructive text-sm">{presetError}
              <Button type="button" variant="outline" onClick={() => void refreshLibrary()}>重新读取预设</Button></div> : null}
          </section>
        ) : null}
        {assemblyTask.phase === 'running' ? <div role="status" className="space-y-2">
          <p className="text-sm">{assemblyTask.stage} · {String(assemblyTask.percent)}%</p>
          <progress className="w-full" value={assemblyTask.percent} max={100} aria-label="NPC 装配进度" />
          <Button type="button" variant="outline" disabled={assemblyTask.taskId === null} onClick={() => void cancelAssemblyTask()}>取消装配</Button>
        </div> : null}
        {assemblyTask.phase === 'done' ? <p role="status" className="text-emerald-700 text-sm">{assemblyTask.name} 已装配，记忆点 {String(assemblyTask.pointCount)} 条。</p> : null}
        {assemblyTask.phase === 'idle' && assemblyTask.stage ? <p className="text-muted-foreground text-sm">{assemblyTask.stage}</p> : null}
        {assemblyTask.phase === 'error' ? <p role="alert" className="text-destructive text-sm">{assemblyTask.errorMessage ?? 'NPC 建卡失败，请重试。'}</p> : null}
        {candidates ? <Button type="button" variant="outline"
          disabled={disabled || task.phase === 'running' || memoryRunning || memoryPointsSaving || assemblyBusy}
          onClick={() => { setPage(0); void clearCandidates() }}>
          {candidatesClearing ? '正在清空候选人格' : '清空候选人格'}
        </Button> : null}
        {assemblyError ? <p role="alert" className="text-destructive text-sm">{assemblyError}</p> : null}
      </CardContent>
    </Card>
  )
}
