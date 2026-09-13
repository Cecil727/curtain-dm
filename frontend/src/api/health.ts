import { apiUrl } from '@/api/base'

/**
 * 后端健康检查请求封装。
 *
 * 走 `api/base.ts` 的基址：dev 经 Vite dev 代理，生产直连 `127.0.0.1:8756`。
 * 返回响应原文（供开发自检页展示）；类型化契约（Pydantic → OpenAPI → openapi-typescript）
 * 在 R3 接口契约流水线落地后替换本函数。
 */
export async function fetchHealthRaw(signal?: AbortSignal): Promise<string> {
  const response = await fetch(apiUrl('/api/health'), { signal })
  const raw = await response.text()

  if (!response.ok) {
    throw new Error(`HTTP ${response.status} ${response.statusText} — ${raw}`)
  }

  return raw
}
