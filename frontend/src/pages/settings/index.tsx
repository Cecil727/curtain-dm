import { useCallback, useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Link } from 'react-router'
import { setTheme, useTheme } from '@/lib/theme'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Slider } from '@/components/ui/slider'
import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'
import { useSettingsStore } from '@/stores/settings'
import type { ArchivePolicy } from '@/stores/settings'

/**
 * 设置页（PRD §7.4 归档策略 + v2.10 单次回复长度上限）。
 *
 * 三段：
 * ① 归档策略单选三档（自动归档 / 询问我 / 不归档；默认选中服务端值）；
 * ② 高级区「单次回复长度上限」双滑杆（主控台 / NPC 对话窗口；最右档 = 不限制 = `null`）；
 * ③ ASR / 数据目录占位 + 「API 管理请前往仓库管理页」指引。
 *
 * 就绪门控（验收口径 ④）：后端 health 三态非 `ready`、或 hydrate / 写操作失败时，
 * **全部控件 disabled** + 内联错误 + 「重试」按钮。页面只消费全局 store 三态，
 * ⛔ 不自行轮询（R4 约定）。
 *
 * ⚠️ API 管理（LLM 端点 / Key / 模型 + 测试连接）不在本页——PRD v2.4 定案归**仓库管理页**
 * （7.3），随 vault 页 Day 3 实装。
 */

/** 长度上限滑杆的量程（PRD v2.10；最右档 = 不限制）。 */
const TOKEN_LIMIT_MIN = 256
const TOKEN_LIMIT_MAX = 16384
const TOKEN_LIMIT_STEP = 256

/** 归档策略三档（文案与提示；值 = 后端 `archivePolicy` 枚举）。 */
const ARCHIVE_POLICY_OPTIONS = [
  { value: 'auto', label: '自动归档', hint: 'NPC 会话结束即自动归档，不再询问' },
  { value: 'ask', label: '询问我', hint: '每次会话结束时询问是否归档（默认）' },
  { value: 'never', label: '不归档', hint: '只保留当前内容，不做额外归档' },
] as const satisfies readonly { value: ArchivePolicy; label: string; hint: string }[]

/** 运行时守卫：把 Radix 回调的 `string` 收窄成 `ArchivePolicy`。 */
function isArchivePolicy(value: string): value is ArchivePolicy {
  return ARCHIVE_POLICY_OPTIONS.some((option) => option.value === value)
}

/** 滑杆档位 → 契约值（最右档 = 不限制 = `null`）。 */
function tokenLimitFromSlider(sliderValue: number): number | null {
  return sliderValue >= TOKEN_LIMIT_MAX ? null : sliderValue
}

/**
 * 契约值 → 滑杆档位。
 *
 * `null`（不限制）与**超出量程的存量值**（例如经 API 直接写了 20000）都落到最右档；
 * 其余值夹到 `[min, max]`（⛔ 不改写服务端值，只决定 UI 呈现）。
 */
function sliderValueFromTokenLimit(limit: number | null): number {
  if (limit === null || limit >= TOKEN_LIMIT_MAX) {
    return TOKEN_LIMIT_MAX
  }
  return Math.max(TOKEN_LIMIT_MIN, limit)
}

/**
 * 双滑杆里的一把（受控 + 草稿态：拖动只改本地显示，松手才落服务端）。
 *
 * 草稿初值来自服务端值；服务端值变化时父组件用 `key` 重挂载本组件再取一次初值
 * （比在 effect 里 setState 更直白，也避免「级联渲染」告警）。
 */
function TokenLimitSlider({
  id,
  label,
  hint,
  value,
  disabled,
  onCommit,
}: {
  id: string
  label: string
  hint: string
  value: number | null
  disabled: boolean
  onCommit: (value: number | null) => void
}) {
  const [draft, setDraft] = useState<number>(() => sliderValueFromTokenLimit(value))

  const display = draft === TOKEN_LIMIT_MAX ? '不限制' : String(draft)

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <label className="text-sm font-medium" htmlFor={id}>
          {label}
        </label>
        <span className="text-muted-foreground text-xs tabular-nums" data-testid={`${id}-value`}>
          {display}
        </span>
      </div>
      <Slider
        id={id}
        aria-label={label}
        min={TOKEN_LIMIT_MIN}
        max={TOKEN_LIMIT_MAX}
        step={TOKEN_LIMIT_STEP}
        value={[draft]}
        disabled={disabled}
        onValueChange={(next) => {
          setDraft(next[0] ?? TOKEN_LIMIT_MIN)
        }}
        onValueCommit={(next) => {
          onCommit(tokenLimitFromSlider(next[0] ?? TOKEN_LIMIT_MAX))
        }}
      />
      <p className="text-muted-foreground text-xs">{hint}</p>
    </div>
  )
}

export default function SettingsPage() {
  const theme = useTheme()
  const snapshot = useBackendStore((state) => state.snapshot)
  const retryBackend = useBackendStore((state) => state.retry)
  const phase = selectBackendPhase(snapshot)
  const backendReady = phase === 'ready'

  const archivePolicy = useSettingsStore((state) => state.archivePolicy)
  const memoryPointsEnabled = useSettingsStore((state) => state.memoryPointsEnabled)
  const setMemoryPointsEnabled = useSettingsStore((state) => state.setMemoryPointsEnabled)
  const generation = useSettingsStore((state) => state.generation)
  const hydration = useSettingsStore((state) => state.hydration)
  const errorMessage = useSettingsStore((state) => state.errorMessage)
  const hydrateFromBackend = useSettingsStore((state) => state.hydrateFromBackend)
  const setArchivePolicy = useSettingsStore((state) => state.setArchivePolicy)
  const setGeneration = useSettingsStore((state) => state.setGeneration)

  const ready = backendReady && hydration === 'ready'
  const disabled = !ready

  // 后端就绪后自动 hydrate 一次（hydration 变 error 后不会自动重试 → 交给「重试」按钮）
  useEffect(() => {
    if (backendReady && hydration === 'idle') {
      void hydrateFromBackend()
    }
  }, [backendReady, hydration, hydrateFromBackend])

  const handleRetry = useCallback(() => {
    if (!backendReady) {
      retryBackend()
      return
    }
    void hydrateFromBackend()
  }, [backendReady, retryBackend, hydrateFromBackend])

  const showBackendGate = phase !== 'ready' || hydration === 'error'

  return (
    <section className="art-page art-bg-settings mx-auto flex w-full max-w-4xl flex-col gap-4">
      <header className="flex flex-col gap-1">
        <h1 className="font-heading text-xl font-semibold">设置</h1>
        <p className="text-muted-foreground text-sm">
          全局配置：NPC 会话归档策略、单次回复长度上限、ASR 与数据目录。
        </p>
      </header>

      <Card>
        <CardHeader><CardTitle>界面风格</CardTitle></CardHeader>
        <CardContent className="flex flex-wrap items-center gap-4">
          <div role="group" aria-label="界面风格" className="flex gap-2">
            <Button type="button" aria-pressed={theme === 'classical'} onClick={() => setTheme('classical')}>西欧古典风</Button>
            <Button type="button" aria-pressed={theme === 'modern'} onClick={() => setTheme('modern')}>简洁现代风</Button>
          </div>
          <Link to="/about" className="text-primary underline">关于/数据来源</Link>
        </CardContent>
      </Card>

      {showBackendGate ? (
        <div
          role="alert"
          className="border-destructive/40 bg-destructive/10 text-destructive flex flex-col gap-2 rounded-xl border px-4 py-3 text-sm"
        >
          <span>
            {backendReady
              ? '读取 / 保存配置失败，控件已停用。'
              : `后端未就绪（${BACKEND_PHASE_LABEL[phase]}），控件已停用。`}
          </span>
          {errorMessage === null ? null : <span className="break-all">{errorMessage}</span>}
          <span className="text-xs opacity-80">
            改动不会被保存：控件只在配置成功读回后开放（不做乐观更新）。
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="self-start"
            onClick={handleRetry}
          >
            重试
          </Button>
        </div>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>记忆点功能</CardTitle>
          <CardDescription>可选择开启记忆点的手动生成与逐条确认，默认关闭。</CardDescription>
        </CardHeader>
        <CardContent className="space-y-2">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" role="switch" aria-label="记忆点功能" checked={memoryPointsEnabled}
              disabled={disabled} onChange={(event) => void setMemoryPointsEnabled(event.target.checked)} />
            开启记忆点功能
          </label>
          <p className="text-muted-foreground text-sm">关闭时，确认出场人格后自动解析并接受全部记忆点，无需逐条取舍。</p>
          <p className="text-muted-foreground text-xs">修改全局设置不会删除或改变已有记忆点；仅在下一次点击「解析候选人格」时生效。</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>一键 NPC 会话归档</CardTitle>
          <CardDescription>
            全局唯一生效（PRD §7.4）；默认选中服务端当前值，修改后立即写回后端并回读确认。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <RadioGroup
            value={archivePolicy}
            disabled={disabled}
            onValueChange={(next) => {
              if (isArchivePolicy(next)) {
                void setArchivePolicy(next)
              }
            }}
            className="gap-2"
          >
            {ARCHIVE_POLICY_OPTIONS.map((option) => (
              <label
                key={option.value}
                htmlFor={`archive-policy-${option.value}`}
                className="hover:bg-muted/60 flex cursor-pointer items-start gap-3 rounded-lg px-2 py-1.5 transition-colors"
              >
                <RadioGroupItem
                  value={option.value}
                  id={`archive-policy-${option.value}`}
                  className="mt-0.5"
                />
                <span className="flex flex-col gap-0.5">
                  <span className="text-sm font-medium">{option.label}</span>
                  <span className="text-muted-foreground text-xs">{option.hint}</span>
                </span>
              </label>
            ))}
          </RadioGroup>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>高级：单次回复长度上限</CardTitle>
          <CardDescription>
            仅影响对话生成场景；内部工具性调用（知识归档 / 记忆点 / 模组解析）按场景预设，
            不受此设置影响。滑到最右档 = 不限制（不向上游发送 max_tokens）。
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-6">
          <TokenLimitSlider
            key={`console-${String(generation.consoleMaxTokens)}`}
            id="console-max-tokens"
            label="主控台"
            hint="总控台对话生成上限（本轮已生效）。"
            value={generation.consoleMaxTokens}
            disabled={disabled}
            onCommit={(value) => {
              void setGeneration({ consoleMaxTokens: value })
            }}
          />
          <TokenLimitSlider
            key={`npc-${String(generation.npcMaxTokens)}`}
            id="npc-max-tokens"
            label="NPC 对话窗口"
            hint="全体 NPC 对话窗口共用，下一次生成时生效。"
            value={generation.npcMaxTokens}
            disabled={disabled}
            onCommit={(value) => {
              void setGeneration({ npcMaxTokens: value })
            }}
          />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>其它</CardTitle>
          <CardDescription>语音输入与数据位置说明。</CardDescription>
        </CardHeader>
        <CardContent className="text-muted-foreground flex flex-col gap-2 text-sm">
          <p>· 语音输入已在总控台与 NPC 对话窗口开放；全局同一时刻仅一个窗口收音。</p>
          <p>· 数据目录由应用管理，位置设置将在后续版本开放。</p>
          <p>· API 管理（LLM 接入 / 测试连接）请前往仓库管理页。</p>
        </CardContent>
      </Card>
    </section>
  )
}
