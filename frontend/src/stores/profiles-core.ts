/**
 * 档案选择器纯逻辑（D4R3，React 无关，Node type stripping 可直载）。
 */

import type { ApiError } from '../api/client/errors.ts'

/**
 * 后端既有错误码：无激活档案（409）。幕间包 E 起为前端一等码——
 * `errors.ts` 已接线 `BACKEND_ERROR_CODE_MAP.PROFILE_REQUIRED`，⛔ 不再靠 detail 嗅探。
 */
export const PROFILE_REQUIRED_ERROR_CODE = 'PROFILE_REQUIRED'

type RecentProfile = { name: string; isActive: boolean }

/** 列表由后端按创建时间升序返回，为旧档案补齐最近使用列表。 */
export function recentProfileNames(
  profiles: readonly RecentProfile[],
  history: readonly string[],
  opened?: string,
): string[] {
  const existing = new Set(profiles.map((profile) => profile.name))
  const saved = history.filter((name) => existing.has(name))
  const current = saved.length === 0 ? profiles.find((profile) => profile.isActive)?.name : undefined
  const first = opened ?? current
  const fallback = profiles.map((profile) => profile.name).reverse()
  const ordered = [...saved, ...fallback]
  if (first !== undefined && existing.has(first)) ordered.unshift(first)
  return [...new Set(ordered)].slice(0, 5)
}

/** 删除二次确认解锁条件：输入内容与档案名**完全字面一致**。 */
export function canUnlockDelete(input: string, profileName: string): boolean {
  return input === profileName
}

/** 删除弹窗内展示给用户的可手工备份路径。 */
export function profileBackupHint(name: string): string {
  return `save\\${name}\\`
}

/** 任意后端错误是否代表「无激活档案」（幕间包 E：按一等码判定，非 detail 嗅探）。 */
export function isProfileRequiredError(error: ApiError): boolean {
  return error.code === PROFILE_REQUIRED_ERROR_CODE
}

/** 运行时守卫：把 unknown 收窄成带 message 的对象（测试与 UI 共用）。 */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
