import { apiRequest } from '@/api/client'
import type { components } from '@/api/schema'

/**
 * 后端健康检查（`GET /api/health`）——**类型化契约版**。
 *
 * 类型链路（架构文档 §2.2）：后端 `HealthResponse`（Pydantic）
 *   → `backend/openapi.json`（`scripts/gen-api.ps1` 第一环）
 *   → `frontend/src/api/schema.d.ts`（openapi-typescript 生成物）
 *   → 本文件的 `HealthResponse`。
 *
 * 所以本文件**不手写字段名**：一旦后端改了模型，`pnpm build` 会在用到字段的地方
 * （如 `App.tsx`）编译期报错，而不是运行时才发现数据形状不对。
 */
export type HealthResponse = components['schemas']['HealthResponse']

/**
 * 前端**显式依赖**的 health 字段清单——契约守卫。
 *
 * 它不做运行时工作，只在编译期起作用：后端把字段改名/删掉时，这里会以
 * 「类型不匹配」（`'version' is not assignable to keyof HealthResponse`）当场报错，
 * 顺带把「前端到底用了契约里的哪几个字段」写死在代码里，便于契约 review。
 */
export const HEALTH_REQUIRED_FIELDS = ['status', 'service', 'version'] as const satisfies readonly (keyof HealthResponse)[]

/** `fetchHealth` 的可选项。 */
export interface HealthRequestOptions {
  /** 外部中断信号（组件卸载/重试切换）。 */
  signal?: AbortSignal
  /** 单次请求超时（ms）；轮询场景建议传小值（如 3000），避免一次卡死吃满总时限。 */
  timeoutMs?: number
}

/**
 * 请求一次健康检查。
 *
 * 走 `api/base.ts` 的基址：dev 经 Vite dev 代理（`/api` → 8756），
 * 生产直连 `http://127.0.0.1:8756`。失败一律抛 `ApiError`（错误码见 `api/client/errors.ts`）。
 *
 * @param options 中断信号与单次超时
 * @returns 契约类型 `HealthResponse`（`{ status, service, version }`）
 */
export async function fetchHealth(options: HealthRequestOptions = {}): Promise<HealthResponse> {
  return await apiRequest('get', '/api/health', options)
}
