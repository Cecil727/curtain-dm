import { useCallback, useEffect, useState } from 'react'
import { isTauri } from '@tauri-apps/api/core'
import { Switch } from 'radix-ui'

import { Button } from '@/components/ui/button'
import { Link } from 'react-router'
import { setTheme, useTheme } from '@/lib/theme'
import { setChatDisplay, useChatDisplay } from '@/lib/chat-display'
import type { ChatDisplayOption, ChatSurface } from '@/lib/chat-display'
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Slider } from '@/components/ui/slider'
import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'
import { useDesktopWindowStore } from '@/stores/desktop-window'
import { useSettingsStore } from '@/stores/settings'
import type { ArchivePolicy, NpcPortraitStyle } from '@/stores/settings'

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
  { value: 'auto', label: '自动归档', hint: '会话结束后生成归档摘要' },
  { value: 'ask', label: '询问我', hint: '会话结束时由你决定是否归档' },
  { value: 'never', label: '不归档', hint: '只保留对话原文' },
] as const satisfies readonly { value: ArchivePolicy; label: string; hint: string }[]

const NPC_PORTRAIT_STYLE_OPTIONS = [
  { value: 'official', label: '官方肖像' },
  { value: 'oil', label: 'AI油画肖像' },
] as const satisfies readonly { value: NpcPortraitStyle; label: string }[]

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
  value,
  disabled,
  onCommit,
}: {
  id: string
  label: string
  value: number | null
  disabled: boolean
  onCommit: (value: number | null) => void
}) {
  const [draft, setDraft] = useState<number>(() => sliderValueFromTokenLimit(value))

  const display = draft === TOKEN_LIMIT_MAX ? '不限制' : String(draft)

  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm font-medium" id={`${id}-label`}>
          {label}
        </span>
        <span className="text-muted-foreground text-xs tabular-nums" data-testid={`${id}-value`}>
          {display}
        </span>
      </div>
      <Slider
        id={id}
        thumbLabelledBy={`${id}-label`}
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
    </div>
  )
}

const CHAT_DISPLAY_OPTIONS: readonly { field: ChatDisplayOption; label: string }[] = [
  { field: 'showThinking', label: '显示思维链' },
  { field: 'showReferences', label: '显示知识库依据' },
]

function ChatDisplayControls({ surface, title }: { surface: ChatSurface; title: string }) {
  const display = useChatDisplay(surface)
  return (
    <div role="group" aria-label={title} className="space-y-3">
      <h3 className="text-sm font-semibold">{title}</h3>
      {CHAT_DISPLAY_OPTIONS.map(({ field, label }) => (
        <label key={field} className="flex cursor-pointer items-center justify-between gap-3 text-sm">
          {label}
          <Switch.Root
            aria-label={`${title}${label}`}
            checked={display[field]}
            onCheckedChange={(visible) => setChatDisplay(surface, field, visible)}
            className="bg-muted border-border focus-visible:ring-ring/60 data-[state=checked]:bg-primary flex h-6 w-10 shrink-0 items-center rounded-full border px-1 focus-visible:ring-2"
          >
            <Switch.Thumb className="bg-foreground data-[state=checked]:bg-primary-foreground block size-4 rounded-full transition-transform data-[state=checked]:translate-x-3" />
          </Switch.Root>
        </label>
      ))}
    </div>
  )
}

function WindowCloseSettings() {
  const { closeToTray, saving, errorMessage, setCloseToTray } = useDesktopWindowStore()
  return (
    <Card>
      <CardHeader><CardTitle role="heading" aria-level={2}>关闭窗口时</CardTitle></CardHeader>
      <CardContent>
        <div role="group" aria-label="关闭窗口时" className="flex flex-wrap gap-2">
          <Button type="button" variant={closeToTray ? 'default' : 'outline'}
            aria-pressed={closeToTray} disabled={saving} onClick={() => void setCloseToTray(true)}>
            最小化到系统托盘
          </Button>
          <Button type="button" variant={closeToTray ? 'outline' : 'default'}
            aria-pressed={!closeToTray} disabled={saving} onClick={() => void setCloseToTray(false)}>
            直接退出
          </Button>
        </div>
        {errorMessage && <p role="alert" className="text-destructive mt-2 text-sm">{errorMessage}</p>}
      </CardContent>
    </Card>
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
  const npcPortraitStyle = useSettingsStore((state) => state.npcPortraitStyle)
  const setNpcPortraitStyle = useSettingsStore((state) => state.setNpcPortraitStyle)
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
    <section className="art-page">
      <header>
        <h1 className="font-heading text-xl font-semibold">设置</h1>
      </header>

      <div className="grid gap-[inherit] lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle role="heading" aria-level={2}>界面风格</CardTitle></CardHeader>
          <CardContent className="flex flex-wrap items-center gap-4">
            <div role="group" aria-label="界面风格" className="flex gap-2">
              <Button type="button" variant={theme === 'classical' ? 'default' : 'outline'}
                aria-pressed={theme === 'classical'} onClick={() => setTheme('classical')}>西欧古典风</Button>
              <Button type="button" variant={theme === 'modern' ? 'default' : 'outline'}
                aria-pressed={theme === 'modern'} onClick={() => setTheme('modern')}>简洁现代风</Button>
            </div>
            <Link to="/about" className="text-muted-foreground hover:text-foreground text-xs underline underline-offset-2">关于与数据来源</Link>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <CardTitle id="npc-portrait-style-title" role="heading" aria-level={2}>肖像风格选择</CardTitle>
              <span id="npc-portrait-style-help" className="text-muted-foreground text-xs">列表即时更新 · 会话重开生效</span>
            </div>
          </CardHeader>
          <CardContent>
            <RadioGroup value={npcPortraitStyle} disabled={disabled}
              aria-labelledby="npc-portrait-style-title" aria-describedby="npc-portrait-style-help"
              onValueChange={(value) => {
                const option = NPC_PORTRAIT_STYLE_OPTIONS.find((entry) => entry.value === value)
                if (option) void setNpcPortraitStyle(option.value)
              }}
              className="grid-cols-2 gap-2">
              {NPC_PORTRAIT_STYLE_OPTIONS.map((option) => (
                <label key={option.value}
                  className="hover:bg-muted/60 has-[[data-state=checked]]:bg-muted/60 flex cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors">
                  <RadioGroupItem value={option.value} />
                  {option.label}
                </label>
              ))}
            </RadioGroup>
          </CardContent>
        </Card>
      </div>

      {isTauri() && <WindowCloseSettings />}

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
          <div className="flex items-center justify-between gap-3">
            <CardTitle role="heading" aria-level={2}>记忆点功能</CardTitle>
            <div className="text-muted-foreground flex items-center gap-2 text-xs">
              <span>{memoryPointsEnabled ? '手动' : '自动'}</span>
              <Switch.Root aria-label="手动处理记忆点" aria-describedby="memory-points-mode-help"
                checked={memoryPointsEnabled} disabled={disabled} onCheckedChange={(value) => void setMemoryPointsEnabled(value)}
                className="bg-muted border-border focus-visible:ring-ring/60 data-[state=checked]:bg-primary flex h-6 w-10 items-center rounded-full border px-1 focus-visible:ring-2 disabled:opacity-50">
                <Switch.Thumb className="bg-foreground data-[state=checked]:bg-primary-foreground block size-4 rounded-full transition-transform data-[state=checked]:translate-x-3" />
              </Switch.Root>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <p id="memory-points-mode-help" className="text-muted-foreground text-sm leading-6">
            手动模式支持逐条确认，自动模式会接受解析结果。切换将在下次解析候选时生效。
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle role="heading" aria-level={2}>NPC 会话归档</CardTitle>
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
            aria-label="NPC 会话归档方式" className="gap-3 md:grid-cols-3"
          >
            {ARCHIVE_POLICY_OPTIONS.map((option) => (
              <label
                key={option.value}
                htmlFor={`archive-policy-${option.value}`}
                className="hover:bg-muted/60 has-[[data-state=checked]]:bg-muted/60 flex cursor-pointer items-start gap-3 rounded-lg px-3 py-2 transition-colors"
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
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <CardTitle role="heading" aria-level={2}>回复长度上限</CardTitle>
            <span className="text-muted-foreground text-xs">仅用于对话 · 最右为不限</span>
          </div>
        </CardHeader>
        <CardContent className="grid gap-6 sm:grid-cols-2">
          <TokenLimitSlider
            key={`console-${String(generation.consoleMaxTokens)}`}
            id="console-max-tokens"
            label="总控台"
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
          <CardTitle role="heading" aria-level={2}>对话显示</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-6 sm:grid-cols-2">
          <ChatDisplayControls surface="console" title="总控台" />
          <ChatDisplayControls surface="npc" title="NPC 对话" />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle role="heading" aria-level={2}>语音与数据</CardTitle>
        </CardHeader>
        <CardContent className="text-muted-foreground flex flex-col gap-2 text-sm">
          <p>总控台与 NPC 对话共用麦克风，同一时刻仅有一个窗口收音。</p>
          <p>数据目录由应用管理。</p>
          <Link to="/vault" className="text-primary w-fit text-xs underline underline-offset-2">前往仓库管理配置 API</Link>
        </CardContent>
      </Card>
    </section>
  )
}
