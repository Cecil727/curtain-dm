/** 后端健康检查请求封装（相对路径，经 Vite dev 代理转发到本地 FastAPI sidecar）。 */
export async function fetchHealthRaw(signal?: AbortSignal): Promise<string> {
  const response = await fetch('/api/health', { signal })
  const raw = await response.text()

  if (!response.ok) {
    throw new Error(`HTTP ${response.status} ${response.statusText} — ${raw}`)
  }

  return raw
}
