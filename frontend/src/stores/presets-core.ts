/**
 * 全局预设 NPC 库纯逻辑核心（D5R1，React 无关，Node type stripping 可直载）。
 *
 * 这里只放可独立测试的映射与构造：
 * - 上传前的客户端前置校验（chara_card_v2 形状 / 立绘 mime 与体积）；
 * - data URL → `{mimeType, imageBase64}` 拆分（内容式上传，⛔ 零新依赖）；
 * - 立绘端点 URL 与占位色块参数；
 * - 两新错误码 → 中文文案。
 *
 * ⛔ 本文件不引入 React、Zustand、`@/` 别名或任何运行时依赖
 * （`frontend/scripts/smoke-presets.mjs` 用 Node 原生 type stripping 直载）。
 */

import type { NpcPortraitStyle } from './settings.ts'

/** 三个分组 id（与后端 `core/presets/library.py` 的 GROUP_IDS 同值）。 */
export type PresetGroupId = 'community' | 'races' | 'custom'

/** 分组展示顺序（社区二创 → 经典种族 → 自定义；与后端建库顺序一致）。 */
export const PRESET_GROUP_ORDER: readonly PresetGroupId[] = ['community', 'races', 'custom']

/** 立绘 mimeType 白名单（与后端 MIME_TO_EXT 同源口径）。 */
export const PORTRAIT_MIME_TYPES = ['image/png', 'image/jpeg', 'image/webp'] as const

/** 立绘 mimeType 联合类型。 */
export type PortraitMimeType = (typeof PORTRAIT_MIME_TYPES)[number]

/** 导入 JSON 体积上限（与后端 `MAX_JSON_BYTES` 同值；后端仍是唯一权威）。 */
export const MAX_JSON_BYTES = 1 * 1024 * 1024

/** 立绘体积上限（与后端 `MAX_PORTRAIT_BYTES` 同值；后端仍是唯一权威）。 */
export const MAX_PORTRAIT_BYTES = 5 * 1024 * 1024

/** 后端 `PRESET_INVALID`（422）。 */
export const PRESET_INVALID_CODE = 'PRESET_INVALID'

/** 后端 `PRESET_NOT_FOUND`（404）。 */
export const PRESET_NOT_FOUND_CODE = 'PRESET_NOT_FOUND'

/** 两码中文文案（与 `errors.ts` 码表口径一致，用于就地提示）。 */
export const PRESET_ERROR_TEXT: Readonly<Record<string, string>> = {
  PRESET_INVALID:
    '内容不符合预设人物规范：JSON 损坏 / spec 不符 / 名字为空 / 立绘格式或体积超限。',
  PRESET_NOT_FOUND: '预设人物不存在或已被删除，请刷新列表后重试。',
}

/**
 * 立绘端点路径（含版本号绕过浏览器缓存）。
 *
 * ⛔ 返回的是**相对路径**：调用方用 `apiUrl()` 拼基址（dev 走 Vite 代理、
 * 生产直连本地 sidecar），本文件因此保持零别名依赖。
 */
export function portraitPath(characterId: string, revision: number, style: NpcPortraitStyle): string {
  return `/api/presets/${encodeURIComponent(characterId)}/portrait?v=${String(revision)}&style=${style}`
}

/** 占位色块字符：取名字首字符（支持超出 BMP 的字符）；空名回落 `?`。 */
export function portraitInitial(name: string): string {
  const trimmed = name.trim()
  if (trimmed === '') {
    return '?'
  }
  return Array.from(trimmed)[0] ?? '?'
}

/** 名字 → 稳定色相（0..359）：同一人物每次渲染同色，⛔ 不打包占位图。 */
export function portraitHue(name: string): number {
  let hash = 0
  for (const char of name.trim()) {
    hash = (hash * 31 + (char.codePointAt(0) ?? 0)) % 360
  }
  return hash
}

/** 组头计数文案。 */
export function groupCountLabel(count: number): string {
  return `${String(count)} 位人物`
}

/** 上传前本地校验结果（失败只给中文原因，⛔ 不回显文件内容）。 */
export type UploadRequestResult<T> = { ok: true; body: T } | { ok: false; message: string }

/** 运行时守卫：把 unknown 收窄成普通对象（⛔ 不认数组 / null）。 */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/**
 * 导入请求体构造 + 客户端前置校验（与后端同口径，⛔ 不是权威）。
 *
 * 后端仍会完整复验（spec / name / 1MB / 字段类型），前端这一步只为省一次往返、
 * 并给出更贴近文件的中文提示。
 */
export function buildImportRequest(
  fileName: string,
  fileSize: number,
  text: string,
): UploadRequestResult<{ contentJson: string }> {
  if (!fileName.toLowerCase().endsWith('.json')) {
    return { ok: false, message: '请选择 .json 文件（chara_card_v2 格式）。' }
  }
  if (fileSize > MAX_JSON_BYTES) {
    return { ok: false, message: 'JSON 文件超过 1 MB 上限。' }
  }
  if (text.trim() === '') {
    return { ok: false, message: '文件内容为空，请检查后重试。' }
  }
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return { ok: false, message: 'JSON 解析失败，请检查文件内容。' }
  }
  if (!isRecord(parsed) || parsed.spec !== 'chara_card_v2') {
    return { ok: false, message: '不是 chara_card_v2 文件（spec 字段不符）。' }
  }
  const data = parsed.data
  if (!isRecord(data) || typeof data.name !== 'string' || data.name.trim() === '') {
    return { ok: false, message: 'chara_card_v2 缺少有效的 data.name。' }
  }
  return { ok: true, body: { contentJson: text } }
}

/** data URL → `{mimeType, imageBase64}`；形状不符返回 null。 */
export function splitDataUrl(dataUrl: string): { mimeType: string; imageBase64: string } | null {
  const match = /^data:([^;,]+);base64,(.*)$/s.exec(dataUrl)
  if (match === null) {
    return null
  }
  const mimeType = match[1] ?? ''
  const imageBase64 = (match[2] ?? '').trim()
  if (mimeType === '' || imageBase64 === '') {
    return null
  }
  return { mimeType, imageBase64 }
}

/** 立绘上传请求体构造 + 客户端前置校验（白名单 / 体积 / 非空）。 */
export function buildPortraitRequest(
  fileSize: number,
  mimeType: string,
  imageBase64: string,
): UploadRequestResult<{ imageBase64: string; mimeType: PortraitMimeType }> {
  if (!(PORTRAIT_MIME_TYPES as readonly string[]).includes(mimeType)) {
    return { ok: false, message: '立绘仅支持 png / jpeg / webp 三种格式。' }
  }
  if (fileSize > MAX_PORTRAIT_BYTES) {
    return { ok: false, message: '立绘超过 5 MB 上限。' }
  }
  if (imageBase64.trim() === '') {
    return { ok: false, message: '立绘内容为空，请重新选择文件。' }
  }
  return { ok: true, body: { imageBase64, mimeType: mimeType as PortraitMimeType } }
}

/** 错误码 → 中文文案（无专属码时回落后端 message 或兜底文案）。 */
export function presetErrorText(code: string | null, fallback: string | null): string {
  if (code !== null) {
    const text = PRESET_ERROR_TEXT[code]
    if (text !== undefined) {
      return text
    }
  }
  return fallback ?? '预设库操作失败，请稍后重试。'
}
