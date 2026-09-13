/**
 * 后端 API 基址解析（架构文档 §2.1：sidecar 只监听 127.0.0.1:8756，不对外）。
 *
 * 两种运行形态：
 * - **dev / `tauri dev`**：页面由 Vite dev server（http://localhost:5173）提供，
 *   基址取空串 → 请求走相对路径 `/api/...`，由 `vite.config.ts` 的 proxy 转发到 8756。
 *   这样同源，不需要后端配 CORS。
 * - **生产（Tauri 打包产物）**：页面由 Tauri 内置资产协议提供，没有 Vite 代理，
 *   基址取 `http://127.0.0.1:8756`，直连本地 sidecar。
 *
 * ⛔ 前端只连本地 sidecar，禁止直连任何外部 API（架构文档 §一 红线 #4）。
 */

/** 本地 sidecar 固定地址（端口策略见 src-tauri/tauri.conf.json 与 sidecar.rs）。 */
const BACKEND_ORIGIN = 'http://127.0.0.1:8756'

/** 是否运行在 Tauri 外壳内（Tauri 2 会向 window 注入 `__TAURI_INTERNALS__`）。 */
export function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window
}

/** 当前 API 基址：dev 为空串（相对路径 + Vite 代理），生产为本地 sidecar 绝对地址。 */
export const API_BASE_URL: string = import.meta.env.DEV ? '' : BACKEND_ORIGIN

/** 拼出后端 URL；`path` 为以 `/` 开头的接口路径，如 `/api/health`。 */
export function apiUrl(path: string): string {
  return `${API_BASE_URL}${path}`
}
