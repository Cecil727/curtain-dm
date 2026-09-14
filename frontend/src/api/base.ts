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

/**
 * 读取 Vite 注入的 dev 标记。
 *
 * - 浏览器 / WebView：`import.meta.env.DEV` 被 Vite **静态替换**为 `true`/`false`（构建产物同理）；
 * - Node（`scripts/smoke-*.mjs` 直接加载本模块做冒烟）：没有 `import.meta.env`，
 *   属性访问会抛 TypeError，兜底按「非 dev」处理（即直连 8756，正是脚本想要的行为）。
 */
function detectDevRuntime(): boolean {
  try {
    return import.meta.env.DEV
  } catch {
    return false
  }
}

/** 当前 API 基址：dev 为空串（相对路径 + Vite 代理），生产为本地 sidecar 绝对地址。 */
export const API_BASE_URL: string = detectDevRuntime() ? '' : BACKEND_ORIGIN

/** 非浏览器宿主显式指定的基址覆盖（见 `setApiBaseUrlOverride`）。 */
let apiBaseUrlOverride: string | null = null

/** 只允许覆盖为本地回环地址（前端禁止直连任何外部 API，架构文档 §一 红线 #3/#4）。 */
const LOOPBACK_BASE_URL = /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(:\d{1,5})?$/

/**
 * 覆盖 API 基址——**仅给非浏览器宿主**（Node 冒烟脚本要显式指定 Vite dev 服务器
 * 或直连 sidecar，因为 Node 的 fetch 不接受相对路径）。浏览器/WebView 不调用本函数。
 *
 * 传 `null` 恢复默认；非回环地址直接抛错（守住「前端只连本地」红线）。
 *
 * @param baseUrl 形如 `http://localhost:5173`、`http://127.0.0.1:8756`，或 `null`
 */
export function setApiBaseUrlOverride(baseUrl: string | null): void {
  if (baseUrl !== null && !LOOPBACK_BASE_URL.test(baseUrl)) {
    throw new Error(`API 基址只允许指向本地回环地址（收到：${baseUrl}）`)
  }
  apiBaseUrlOverride = baseUrl
}

/** 拼出后端 URL；`path` 为以 `/` 开头的接口路径，如 `/api/health`。 */
export function apiUrl(path: string): string {
  return `${apiBaseUrlOverride ?? API_BASE_URL}${path}`
}
