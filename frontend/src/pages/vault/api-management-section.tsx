import { CheckCircle2, KeyRound, LoaderCircle, RefreshCw, XCircle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { cn } from '@/lib/utils'
import { useVaultStore } from '@/stores/vault'
import { endpointDirty } from '@/stores/vault-core'
import type { VaultPageKey } from '@/stores/vault-core'

const MODE_OPTIONS = [
  { value: 'global', label: '启用全局API', hint: '所有页面统一使用同一套 Base URL、模型与 Key。' },
  { value: 'per_page', label: '分页面配置API', hint: '开团页、备团页与 NPC 对话各自独立配置；未配置页面不回退全局。' },
] as const

/** API 管理区：双模式切换 + 端点表单 + per-key 测试探活。 */
export function ApiManagementSection({ disabled }: { disabled: boolean }) {
  const phase = useVaultStore((state) => state.configPhase)
  const errorMessage = useVaultStore((state) => state.configErrorMessage)
  const mode = useVaultStore((state) => state.mode)
  const modeSaving = useVaultStore((state) => state.modeSaving)
  const setMode = useVaultStore((state) => state.setMode)
  const refresh = useVaultStore((state) => state.refreshConfig)

  const controlsDisabled = disabled || phase !== 'ready' || modeSaving

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="size-4" aria-hidden="true" />
          API 管理
        </CardTitle>
        <CardDescription>
          默认 DeepSeek：Base URL + 模型名可一键填入；Key 只写入后端，页面永不回显明文。
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        {disabled ? (
          <p className="text-muted-foreground text-sm">后端未就绪，暂不能读取或保存 API 配置。</p>
        ) : phase === 'idle' || phase === 'loading' ? (
          <p className="text-muted-foreground flex items-center gap-2 text-sm">
            <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
            正在读取 API 配置…
          </p>
        ) : phase === 'error' ? (
          <div
            role="alert"
            className="border-destructive/40 bg-destructive/10 text-destructive flex flex-col gap-2 rounded-lg border px-4 py-3 text-sm"
          >
            <span className="font-medium">API 配置读取失败</span>
            <span className="break-all">{errorMessage ?? '未知错误'}</span>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="self-start"
              onClick={() => void refresh()}
            >
              <RefreshCw className="size-3.5" aria-hidden="true" />
              重试
            </Button>
          </div>
        ) : (
          <>
            {errorMessage === null ? null : (
              <p role="alert" className="text-destructive break-all text-sm">
                {errorMessage}
              </p>
            )}

            <div className="flex flex-col gap-2">
              <p className="text-sm font-medium">配置模式</p>
              <RadioGroup
                value={mode}
                disabled={modeSaving}
                onValueChange={(next) => {
                  if (next === 'global' || next === 'per_page') {
                    void setMode(next)
                  }
                }}
                className="gap-2 sm:grid-cols-2"
              >
                {MODE_OPTIONS.map((option) => (
                  <label
                    key={option.value}
                    htmlFor={`llm-mode-${option.value}`}
                    className="hover:bg-muted/60 flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 transition-colors"
                  >
                    <RadioGroupItem
                      value={option.value}
                      id={`llm-mode-${option.value}`}
                      className="mt-0.5"
                    />
                    <span className="flex flex-col gap-0.5">
                      <span className="text-sm font-medium">{option.label}</span>
                      <span className="text-muted-foreground text-xs leading-5">{option.hint}</span>
                    </span>
                  </label>
                ))}
              </RadioGroup>
              {modeSaving ? (
                <p className="text-muted-foreground flex items-center gap-1.5 text-xs">
                  <LoaderCircle className="size-3 animate-spin" aria-hidden="true" />
                  正在保存模式并回读…
                </p>
              ) : null}
            </div>

            <Guide />

            {mode === 'global' ? (
              <EndpointForm target="global" label="全局 API" disabled={controlsDisabled} />
            ) : (
              <div className="flex flex-col gap-4">
                <EndpointForm target="play" label="开团页（play）" disabled={controlsDisabled} />
                <EndpointForm target="prepare" label="备团页（prepare）" disabled={controlsDisabled} />
                <EndpointForm target="npc" label="NPC 对话" disabled={controlsDisabled} />
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  )
}

function Guide() {
  return (
    <div className="border-border bg-muted/20 rounded-xl border px-4 py-3">
      <p className="text-sm font-medium">申请与启用三步</p>
      <ol className="text-muted-foreground mt-2 grid gap-2 text-xs leading-5 sm:grid-cols-3">
        <li>
          <span className="text-foreground font-medium">1. 去哪申请 Key：</span>
          访问 DeepSeek 开放平台（platform.deepseek.com），注册后在 API Keys 页面创建 Key。
        </li>
        <li>
          <span className="text-foreground font-medium">2. 怎么充值：</span>
          在 DeepSeek 控制台充值余额或购买额度；建议先小额验证。
        </li>
        <li>
          <span className="text-foreground font-medium">3. 填入即用：</span>
          粘贴 Key 后点「测试」；出现绿勾即可用。分页面模式需逐页配置。
        </li>
      </ol>
    </div>
  )
}

function EndpointForm({
  target,
  label,
  disabled,
}: {
  target: VaultPageKey
  label: string
  disabled: boolean
}) {
  const endpoint = useVaultStore((state) => state.endpoints[target])
  const draft = useVaultStore((state) => state.drafts[target])
  const probe = useVaultStore((state) => state.probeStates[target])
  const saving = useVaultStore((state) => state.savingTarget === target)
  const clearing = useVaultStore((state) => state.clearingTarget === target)
  const setDraft = useVaultStore((state) => state.setDraft)
  const applyPreset = useVaultStore((state) => state.applyPreset)
  const saveEndpoint = useVaultStore((state) => state.saveEndpoint)
  const clearEndpointKey = useVaultStore((state) => state.clearEndpointKey)
  const testEndpoint = useVaultStore((state) => state.testEndpoint)

  const busy = disabled || saving || clearing || probe.phase === 'loading'
  const dirty = endpointDirty(endpoint, draft)
  const configured = endpoint?.hasApiKey === true

  return (
    <div className="border-border rounded-xl border p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="font-medium">{label}</p>
          <p className="text-muted-foreground text-xs">
            {configured ? 'API Key 已配置（页面只显示布尔状态，不回显明文）' : 'API Key 尚未配置'}
          </p>
        </div>
        <Button type="button" variant="ghost" size="xs" disabled={busy} onClick={() => applyPreset(target)}>
          一键填入 DeepSeek 默认
        </Button>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">Base URL</span>
          <input
            value={draft.baseUrl}
            disabled={busy}
            spellCheck={false}
            onChange={(event) => setDraft(target, { baseUrl: event.target.value })}
            placeholder="https://api.deepseek.com"
            className="border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-9 rounded-lg border px-3 font-mono text-xs outline-none focus-visible:ring-3 disabled:opacity-60"
          />
        </label>
        <label className="flex flex-col gap-1.5 text-sm">
          <span className="font-medium">模型名</span>
          <input
            value={draft.model}
            disabled={busy}
            spellCheck={false}
            onChange={(event) => setDraft(target, { model: event.target.value })}
            placeholder="deepseek-flash"
            className="border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-9 rounded-lg border px-3 font-mono text-xs outline-none focus-visible:ring-3 disabled:opacity-60"
          />
        </label>
      </div>

      <div className="mt-4 flex items-end gap-2">
        <label className="flex min-w-0 flex-1 flex-col gap-1.5 text-sm">
          <span className="font-medium">API Key</span>
          <input
            type="password"
            value={draft.apiKey}
            disabled={busy}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => setDraft(target, { apiKey: event.target.value })}
            placeholder={configured ? '已配置；留空保持不变' : '粘贴 API Key'}
            className="border-input bg-background focus-visible:border-ring focus-visible:ring-ring/50 h-9 rounded-lg border px-3 text-sm outline-none focus-visible:ring-3 disabled:opacity-60"
          />
        </label>
        <Button
          type="button"
          variant="outline"
          disabled={disabled || saving || clearing || probe.phase === 'loading'}
          onClick={() => void testEndpoint(target)}
        >
          {probe.phase === 'loading' ? <LoaderCircle className="animate-spin" /> : null}
          测试
        </Button>
      </div>

      <ProbeStatus state={probe} />

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          disabled={busy || !dirty}
          onClick={() => void saveEndpoint(target)}
        >
          {saving ? <LoaderCircle className="animate-spin" /> : null}
          保存配置
        </Button>
        {configured ? (
          <Button
            type="button"
            variant="destructive"
            size="sm"
            disabled={busy}
            onClick={() => void clearEndpointKey(target)}
          >
            {clearing ? <LoaderCircle className="animate-spin" /> : null}
            清除 Key
          </Button>
        ) : null}
        <span className="text-muted-foreground text-xs">
          Key 只写入后端；保存 / 测试均以 GET 回读为准。
        </span>
      </div>
    </div>
  )
}

function ProbeStatus({ state }: { state: { phase: string; code: string | null; message: string | null; reasoningModel?: boolean | null } }) {
  if (state.phase === 'idle') {
    return null
  }
  if (state.phase === 'loading') {
    return (
      <p className="text-muted-foreground mt-2 flex items-center gap-1.5 text-xs">
        <LoaderCircle className="size-3 animate-spin" aria-hidden="true" />
        正在测试连接…
      </p>
    )
  }
  const success = state.phase === 'success'
  return (
    <p
      role={success ? 'status' : 'alert'}
      className={cn('mt-2 flex items-start gap-1.5 text-xs', success ? 'text-emerald-600' : 'text-destructive')}
    >
      {success ? (
        <CheckCircle2 className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
      ) : (
        <XCircle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
      )}
      <span>
        {state.message ?? (success ? '连接成功' : '测试失败')}
        {state.code === null ? '' : `（${state.code}）`}
        {state.reasoningModel === true ? (
          <span className="mt-1 block">
            检测到思维链模型，将自动分配思考预算（总输出上限的一半）
          </span>
        ) : null}
      </span>
    </p>
  )
}
