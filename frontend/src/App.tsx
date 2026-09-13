import { useCallback, useEffect, useState } from 'react'

import { fetchHealthRaw } from '@/api/health'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'

/** 请求结果：成功或失败，互斥且穷尽（进行中 = 尚无与当前 attempt 匹配的结果）。 */
type HealthResult =
  | { kind: 'ok'; raw: string }
  | { kind: 'error'; message: string }

interface SettledHealth {
  attempt: number
  result: HealthResult
}

function App() {
  const [attempt, setAttempt] = useState(0)
  const [settled, setSettled] = useState<SettledHealth | null>(null)

  useEffect(() => {
    const controller = new AbortController()

    fetchHealthRaw(controller.signal)
      .then((raw) => {
        setSettled({ attempt, result: { kind: 'ok', raw } })
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) {
          return
        }
        setSettled({
          attempt,
          result: {
            kind: 'error',
            message: error instanceof Error ? error.message : String(error),
          },
        })
      })

    return () => {
      controller.abort()
    }
  }, [attempt])

  const state: HealthResult | null =
    settled !== null && settled.attempt === attempt ? settled.result : null

  const reload = useCallback(() => {
    setAttempt((value) => value + 1)
  }, [])

  return (
    <main className="mx-auto flex min-h-svh max-w-3xl flex-col justify-center gap-6 p-8">
      <h1 className="font-heading text-2xl font-semibold">帷幕 Curtain</h1>

      <Card>
        <CardHeader>
          <CardTitle>后端连通自检</CardTitle>
          <CardDescription>
            页面加载时请求 <code>GET /api/health</code>
            ，经 Vite 代理转发到后端 127.0.0.1:8756，下方为响应原文。
          </CardDescription>
          <CardAction>
            <Button variant="outline" size="sm" onClick={reload}>
              重新请求
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent className="flex flex-col gap-2">
          <p className="text-muted-foreground text-sm">
            状态：
            {state === null ? '请求中…' : null}
            {state?.kind === 'ok' ? '已连通' : null}
            {state?.kind === 'error' ? '请求失败' : null}
          </p>
          <pre className="bg-muted overflow-x-auto rounded-md p-3 font-mono text-xs whitespace-pre-wrap">
            {state === null ? '…' : null}
            {state?.kind === 'ok' ? state.raw : null}
            {state?.kind === 'error' ? state.message : null}
          </pre>
        </CardContent>
      </Card>
    </main>
  )
}

export default App
