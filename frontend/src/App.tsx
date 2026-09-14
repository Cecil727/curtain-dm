import { useCallback, useEffect, useState } from 'react'

import { pollUntilReady } from '@/api/client'
import type { ApiError } from '@/api/client'
import { fetchHealth } from '@/api/health'
import type { HealthResponse } from '@/api/health'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'

/** 轮询总时限：sidecar 冷启动约 1s，30s 是「绝不误判」的宽松上限。 */
const POLL_TIMEOUT_MS = 30_000

/** 单次尝试超时：远小于总时限，避免某一次卡死吃满整个轮询窗口。 */
const ATTEMPT_TIMEOUT_MS = 3_000

/**
 * 自检页状态机（互斥且穷尽）。
 *
 * 关键点：**没有「一次性失败」态**。首帧必然是 `connecting`——启动期后端可能还没监听，
 * 把 ECONNREFUSED 当错误呈现就是 R2 遗留竞态；只有轮满 30s 才允许出现失败态。
 */
type HealthPhase =
  | { kind: 'connecting'; attempts: number; elapsedMs: number }
  | { kind: 'ready'; data: HealthResponse; attempts: number }
  | { kind: 'timeout'; attempts: number; lastError: ApiError | null }

function App() {
  /** 重试计数：变化即重启一轮轮询。 */
  const [round, setRound] = useState(0)
  const [phase, setPhase] = useState<HealthPhase>({
    kind: 'connecting',
    attempts: 0,
    elapsedMs: 0,
  })

  useEffect(() => {
    const controller = new AbortController()

    // 首帧立即回到 loading 态：不残留上一轮的错误态
    setPhase({ kind: 'connecting', attempts: 0, elapsedMs: 0 })

    void pollUntilReady({
      attempt: (signal) => fetchHealth({ signal, timeoutMs: ATTEMPT_TIMEOUT_MS }),
      timeoutMs: POLL_TIMEOUT_MS,
      onRetry: ({ attempt, elapsedMs }) => {
        setPhase({ kind: 'connecting', attempts: attempt, elapsedMs })
      },
      signal: controller.signal,
    }).then((outcome) => {
      if (outcome.kind === 'ready') {
        setPhase({ kind: 'ready', data: outcome.value, attempts: outcome.attempts })
        return
      }
      if (outcome.kind === 'timeout') {
        setPhase({
          kind: 'timeout',
          attempts: outcome.attempts,
          lastError: outcome.lastError,
        })
      }
      // kind === 'aborted'：组件卸载或切换重试轮次，不写状态（避免旧轮次覆盖新轮次）
    })

    return () => {
      controller.abort()
    }
  }, [round])

  const reload = useCallback(() => {
    setRound((value) => value + 1)
  }, [])

  const elapsedSeconds = (phase.kind === 'connecting' ? phase.elapsedMs : 0) / 1000

  return (
    <main className="mx-auto flex min-h-svh max-w-3xl flex-col justify-center gap-6 p-8">
      <h1 className="font-heading text-2xl font-semibold">帷幕 Curtain</h1>

      <Card>
        <CardHeader>
          <CardTitle>后端连通自检</CardTitle>
          <CardDescription>
            页面加载后轮询 <code>GET /api/health</code>
            （间隔约 500ms、最长 {POLL_TIMEOUT_MS / 1000}
            秒），直到本地 sidecar（127.0.0.1:8756）就绪。响应字段由 OpenAPI
            契约生成，样例见下。
          </CardDescription>
          <CardAction>
            <Button
              variant={phase.kind === 'timeout' ? 'default' : 'outline'}
              size="sm"
              onClick={reload}
              disabled={phase.kind === 'connecting'}
            >
              {phase.kind === 'timeout' ? '重试' : '重新检测'}
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          <p className="text-muted-foreground text-sm">
            状态：
            {phase.kind === 'connecting'
              ? `正在等待后端就绪…（已尝试 ${phase.attempts} 次${
                  phase.attempts > 0 ? `，已等待 ${elapsedSeconds.toFixed(1)}s` : ''
                }）`
              : null}
            {phase.kind === 'ready' ? `已连通（第 ${phase.attempts} 次尝试）` : null}
            {phase.kind === 'timeout' ? `等待超时（已尝试 ${phase.attempts} 次）` : null}
          </p>

          {phase.kind === 'connecting' ? (
            <p className="text-muted-foreground text-sm">
              后端可能仍在冷启动（sidecar 拉起约 1s），此阶段不会显示失败。
            </p>
          ) : null}

          {phase.kind === 'ready' ? (
            <dl className="bg-muted grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 rounded-md p-3 font-mono text-xs">
              <dt className="text-muted-foreground">status</dt>
              <dd>{phase.data.status}</dd>
              <dt className="text-muted-foreground">service</dt>
              <dd>{phase.data.service}</dd>
              <dt className="text-muted-foreground">version</dt>
              <dd>{phase.data.version}</dd>
            </dl>
          ) : null}

          {phase.kind === 'timeout' ? (
            <pre className="bg-muted overflow-x-auto rounded-md p-3 font-mono text-xs whitespace-pre-wrap">
              {`${phase.lastError?.code ?? 'UNKNOWN'}：${
                phase.lastError?.message ?? '未知错误'
              }${
                phase.lastError?.detail ? `\n${phase.lastError.detail}` : ''
              }\n请确认后端已启动：cd backend && uv run uvicorn app.main:app --host 127.0.0.1 --port 8756`}
            </pre>
          ) : null}
        </CardContent>
      </Card>
    </main>
  )
}

export default App
