/**
 * 档案选择器纯逻辑（D4R3，React 无关，Node type stripping 可直载）。
 */

import type { ApiError } from '../api/client/errors.ts'

/** 后端既有错误码：无激活档案（409）。前端未新增码，经 detail 识别。 */
export const PROFILE_REQUIRED_ERROR_CODE = 'PROFILE_REQUIRED'

/** 删除二次确认解锁条件：输入内容与档案名**完全字面一致**。 */
export function canUnlockDelete(input: string, profileName: string): boolean {
  return input === profileName
}

/** 删除弹窗内展示给用户的可手工备份路径。 */
export function profileBackupHint(name: string): string {
  return `save\\${name}\\`
}

/** 任意后端错误是否代表「无激活档案」。 */
export function isProfileRequiredError(error: ApiError): boolean {
  return error.detail === PROFILE_REQUIRED_ERROR_CODE
}

/** 运行时守卫：把 unknown 收窄成带 message 的对象（测试与 UI 共用）。 */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}