/**
 * 备团页纯逻辑核心（D5R2，React 无关，Node type stripping 可直载）。
 *
 * 这里只放可独立测试的映射与构造：
 * - 上传前的客户端前置校验（扩展名白名单 / 体积 / 非空）与请求体构造；
 * - ArrayBuffer → base64（内容式上传，⛔ 零新依赖、⛔ 不用 Buffer / btoa）；
 * - module_ingest 任务 SSE 事件（progress / done / error）的流 reducer；
 * - 终局 done 的八类失败清单摘要映射；
 * - 四区块的占位 / 引导文案常量；
 * - 新增错误码 MODULE_UPLOAD_INVALID 的中文文案。
 *
 * ⛔ 本文件不引入 React、Zustand、`@/` 别名或任何运行时依赖
 * （`frontend/scripts/smoke-prepare.mjs` 用 Node 原生 type stripping 直载）。
 */

/** 上传扩展名白名单（与后端 `core/ingest.SUPPORTED_EXTENSIONS` 同口径；后端仍是唯一权威）。 */
export const UPLOAD_EXTENSIONS = ['.txt', '.docx', '.pdf'] as const

/** `<input type="file">` 的 accept 属性值（与白名单同源，⛔ 不手抄第二份）。 */
export const UPLOAD_ACCEPT_ATTR = UPLOAD_EXTENSIONS.join(',')

/** 单文件体积上限（与后端 `MAX_UPLOAD_BYTES` 同值，50MB）。 */
export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024

/** 单文件体积下限（1 字节；0 字节 = 空文件，后端同样拒绝）。 */
export const MIN_UPLOAD_BYTES = 1

/** 后端 `MODULE_UPLOAD_INVALID`（422，D5R2 唯一新增码）。 */
export const MODULE_UPLOAD_INVALID_CODE = 'MODULE_UPLOAD_INVALID'

/** 新增码中文文案（与 `errors.ts` 码表口径一致，用于就地提示）。 */
export const MODULE_ERROR_TEXT: Readonly<Record<string, string>> = {
  MODULE_UPLOAD_INVALID:
    '模组文件不符合上传要求：仅支持 .txt / .docx / .pdf，解码后体积须在 1B ~ 50MB 之间。',
}

/** 错误码 → 中文文案（无专属码时回落后端 message 或兜底文案）。 */
export function moduleErrorText(code: string | null, fallback: string | null): string {
  if (code !== null) {
    const text = MODULE_ERROR_TEXT[code]
    if (text !== undefined) {
      return text
    }
  }
  return fallback ?? '模组文件操作失败，请稍后重试。'
}

/** 文件名是否落在白名单内（大小写不敏感）。 */
export function hasSupportedExtension(fileName: string): boolean {
  const lower = fileName.trim().toLowerCase()
  return UPLOAD_EXTENSIONS.some((extension) => lower.endsWith(extension))
}

/** 上传请求体（与后端 `ModuleUploadRequest` 同形）。 */
export interface ModuleUploadBody {
  fileName: string
  contentBase64: string
  moduleName?: string
}

/** 上传前本地校验结果（失败只给中文原因，⛔ 不回显文件内容）。 */
export type UploadRequestResult<T> = { ok: true; body: T } | { ok: false; message: string }

/**
 * 上传请求体构造 + 客户端前置校验（与后端同口径，⛔ 不是权威）。
 *
 * `moduleName` 省略 / 空白 = 不传该字段（⛔ 不在前端自行推导；管线按主文件名默认）。
 */
export function buildUploadRequest(
  fileName: string,
  fileSize: number,
  contentBase64: string,
  moduleName?: string,
): UploadRequestResult<ModuleUploadBody> {
  const name = fileName.trim()
  if (name === '') {
    return { ok: false, message: '请选择模组文件。' }
  }
  if (!hasSupportedExtension(name)) {
    return { ok: false, message: '仅支持 .txt / .docx / .pdf 三种格式。' }
  }
  if (!Number.isFinite(fileSize) || fileSize < MIN_UPLOAD_BYTES) {
    return { ok: false, message: '文件内容为空，请重新选择。' }
  }
  if (fileSize > MAX_UPLOAD_BYTES) {
    return { ok: false, message: '文件超过 50 MB 上限。' }
  }
  if (contentBase64.trim() === '') {
    return { ok: false, message: '文件读取失败，请重新选择。' }
  }
  const body: ModuleUploadBody = { fileName: name, contentBase64 }
  const module = (moduleName ?? '').trim()
  if (module !== '') {
    body.moduleName = module
  }
  return { ok: true, body }
}

/** 标准 base64 字母表（⛔ 不依赖 Buffer / btoa，Node 与浏览器同码）。 */
const BASE64_ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'

/** 字节序列 → base64 文本（分块拼接，长文件不产生平方级字符串复制）。 */
export function bytesToBase64(bytes: Uint8Array): string {
  const parts: string[] = []
  let block = ''
  for (let index = 0; index < bytes.length; index += 3) {
    const b0 = bytes[index] ?? 0
    const b1 = bytes[index + 1]
    const b2 = bytes[index + 2]
    block += BASE64_ALPHABET.charAt(b0 >> 2)
    block += BASE64_ALPHABET.charAt(((b0 & 0x03) << 4) | ((b1 ?? 0) >> 4))
    block += b1 === undefined ? '=' : BASE64_ALPHABET.charAt(((b1 & 0x0f) << 2) | ((b2 ?? 0) >> 6))
    block += b2 === undefined ? '=' : BASE64_ALPHABET.charAt(b2 & 0x3f)
    if (block.length >= 8192) {
      parts.push(block)
      block = ''
    }
  }
  if (block !== '') {
    parts.push(block)
  }
  return parts.join('')
}

/** ArrayBuffer → base64（浏览器 `File.arrayBuffer()` 的直通口）。 */
export function arrayBufferToBase64(buffer: ArrayBuffer): string {
  return bytesToBase64(new Uint8Array(buffer))
}

/** 字节数 → 展示文案（B / KB / MB）。 */
export function formatBytes(size: number): string {
  const safe = Number.isFinite(size) && size > 0 ? Math.trunc(size) : 0
  if (safe < 1024) {
    return `${String(safe)} B`
  }
  if (safe < 1024 * 1024) {
    return `${(safe / 1024).toFixed(1)} KB`
  }
  return `${(safe / (1024 * 1024)).toFixed(2)} MB`
}

/** 文件阶段 → 徽标文案（inbox = 待归档；archived = 已归档）。 */
export function stageLabel(stage: string): string {
  if (stage === 'inbox') {
    return '待归档'
  }
  if (stage === 'archived') {
    return '已归档'
  }
  return stage
}

/** module_ingest 任务在备团页的展示相位。 */
export type ModuleTaskPhase = 'idle' | 'uploading' | 'running' | 'done' | 'cancelled' | 'error'

/** 单条失败明细（done.result.failed[category] 的元素）。 */
export interface ModuleFailureItem {
  file: string
  reason: string | null
}

/** 一类失败（八类之一）的展示行。 */
export interface ModuleFailureRow {
  key: string
  label: string
  count: number
  items: ModuleFailureItem[]
}

/** 备团页任务区状态（单任务；⛔ 不做历史回放）。 */
export interface ModuleTaskState {
  phase: ModuleTaskPhase
  fileName: string | null
  taskId: string | null
  percent: number
  stage: string
  moduleName: string | null
  errorCode: string | null
  errorMessage: string | null
  total: number
  ingested: number
  skipped: number
  chunkTotal: number
  failedTotal: number
  failures: ModuleFailureRow[]
  cancelling: boolean
  pending: number
}

/** 八类失败清单的中文标签（顺序 = 展示顺序；键与后端 done.result.failed 一一对应）。 */
export const FAILURE_LABELS: readonly { key: string; label: string }[] = [
  { key: 'missing', label: '文件缺失' },
  { key: 'unsupportedExt', label: '扩展名不在白名单' },
  { key: 'decodeFailed', label: '解码失败' },
  { key: 'parseFailed', label: '解析失败' },
  { key: 'emptyShell', label: '空壳（正文为空）' },
  { key: 'duplicateInput', label: '批次内重复输入' },
  { key: 'relPathConflict', label: '相对路径冲突' },
  { key: 'sourceConflict', label: '归档区同名异内容' },
]

export function initialModuleTaskState(): ModuleTaskState {
  return {
    phase: 'idle',
    fileName: null,
    taskId: null,
    percent: 0,
    stage: '',
    moduleName: null,
    errorCode: null,
    errorMessage: null,
    total: 0,
    ingested: 0,
    skipped: 0,
    chunkTotal: 0,
    failedTotal: 0,
    failures: [],
    cancelling: false,
    pending: 0,
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function asString(value: unknown): string | null {
  return typeof value === 'string' ? value : null
}

function asInt(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? Math.trunc(value) : 0
}

function parseEventData(dataText: string): Record<string, unknown> | null {
  try {
    const parsed: unknown = JSON.parse(dataText)
    return isRecord(parsed) ? parsed : null
  } catch {
    return null
  }
}

/** done.result.failed（camelCase 八键）→ 展示行（只列非空类别）。 */
export function failureRows(failed: unknown): ModuleFailureRow[] {
  if (!isRecord(failed)) {
    return []
  }
  const rows: ModuleFailureRow[] = []
  for (const { key, label } of FAILURE_LABELS) {
    const raw = failed[key]
    if (!Array.isArray(raw) || raw.length === 0) {
      continue
    }
    const items: ModuleFailureItem[] = []
    for (const entry of raw) {
      if (!isRecord(entry)) {
        continue
      }
      const file = asString(entry.file)
      if (file === null) {
        continue
      }
      items.push({ file, reason: asString(entry.reason) })
    }
    rows.push({ key, label, count: items.length, items })
  }
  return rows
}

/** 单条 SSE 事件 → 任务状态。未知事件 / 非法 JSON 返回原状态。 */
export function reduceModuleTaskEvent(
  state: ModuleTaskState,
  eventName: string,
  dataText: string,
): ModuleTaskState {
  const data = parseEventData(dataText)
  if (data === null) {
    return state
  }
  if (eventName === 'progress') {
    const percent = asInt(data.percent)
    return {
      ...state,
      phase: 'running',
      percent: Math.min(100, Math.max(0, percent)),
      stage: asString(data.stage) ?? state.stage,
    }
  }
  if (eventName === 'done') {
    const result = isRecord(data.result) ? data.result : {}
    const cancelled = data.finishReason === 'aborted'
    return {
      ...state,
      phase: cancelled ? 'cancelled' : 'done',
      percent: cancelled ? state.percent : 100,
      stage: cancelled ? '已取消' : '完成',
      cancelling: false,
      pending: asInt(result.pending),
      moduleName: asString(result.moduleName) ?? state.moduleName,
      total: asInt(result.total),
      ingested: asInt(result.ingested),
      skipped: asInt(result.skipped),
      chunkTotal: asInt(result.chunkTotal),
      failedTotal: asInt(result.failedTotal),
      failures: failureRows(result.failed),
      errorCode: null,
      errorMessage: null,
    }
  }
  if (eventName === 'error') {
    return {
      ...state,
      phase: 'error',
      cancelling: false,
      errorCode: asString(data.errorCode) ?? 'HTTP_ERROR',
      errorMessage: asString(data.message) ?? '未知错误',
    }
  }
  return state
}

/** 任务是否在推进（上传中 / 运行中）。 */
export function taskIsActive(state: ModuleTaskState): boolean {
  return state.phase === 'uploading' || state.phase === 'running'
}

/** 终局成功摘要（入库 / 跳过 / 新增知识块）。 */
export function ingestSummaryText(state: ModuleTaskState): string {
  return (
    `入库 ${String(state.ingested)} 篇 / 跳过 ${String(state.skipped)} 篇` +
    ` / 新增知识块 ${String(state.chunkTotal)} 个`
  )
}

/** 候选解析区按钮可用条件：档案内已有模组文件（上传后可用）。 */
export function canStartCandidateParse(fileCount: number): boolean {
  return fileCount > 0
}

/** 线② NPC 候选提取任务（与投喂线①独立）。 */
export type CandidateTaskPhase = 'idle' | 'running' | 'done' | 'error'

export interface CandidateTaskState {
  phase: CandidateTaskPhase
  taskId: string | null
  moduleName: string | null
  percent: number
  stage: string
  itemCount: number
  errorCode: string | null
  errorMessage: string | null
}

export function initialCandidateTaskState(): CandidateTaskState {
  return {
    phase: 'idle',
    taskId: null,
    moduleName: null,
    percent: 0,
    stage: '',
    itemCount: 0,
    errorCode: null,
    errorMessage: null,
  }
}

/** SSE 第二任务槽 reducer：仅处理既有 progress / done / error 三事件。 */
export function reduceCandidateTaskEvent(
  state: CandidateTaskState,
  eventName: string,
  dataText: string,
): CandidateTaskState {
  const data = parseEventData(dataText)
  if (data === null) return state
  if (eventName === 'progress') {
    return {
      ...state,
      phase: 'running',
      percent: Math.max(state.percent, Math.min(95, Math.max(5, asInt(data.percent)))),
      stage: asString(data.stage) ?? state.stage,
    }
  }
  if (eventName === 'done') {
    if (data.finishReason === 'aborted') {
      return { ...state, phase: 'idle', stage: '已取消' }
    }
    const result = isRecord(data.result) ? data.result : {}
    return {
      ...state,
      phase: 'done',
      percent: 100,
      stage: '候选提取完成',
      itemCount: asInt(result.itemCount),
      moduleName: asString(result.moduleName) ?? state.moduleName,
    }
  }
  if (eventName === 'error') {
    return {
      ...state,
      phase: 'error',
      errorCode: asString(data.errorCode) ?? 'HTTP_ERROR',
      errorMessage: asString(data.message) ?? '候选提取失败',
    }
  }
  return state
}

/** 线③独立记忆点任务，沿用同款事件解析与单调进度。 */
export interface MemoryPointTaskState extends CandidateTaskState {
  characterCount: number
  failedCount: number
  truncated: boolean
}

export function initialMemoryPointTaskState(): MemoryPointTaskState {
  return { ...initialCandidateTaskState(), characterCount: 0, failedCount: 0, truncated: false }
}

export function reduceMemoryPointTaskEvent(
  state: MemoryPointTaskState,
  eventName: string,
  dataText: string,
): MemoryPointTaskState {
  const next = reduceCandidateTaskEvent(state, eventName, dataText)
  if (next === state) return state
  const data = parseEventData(dataText)
  if (eventName === 'done' && next.phase === 'done' && data !== null) {
    const result = isRecord(data.result) ? data.result : {}
    return {
      ...state, ...next, stage: '记忆点生成完成',
      characterCount: asInt(result.characterCount), failedCount: asInt(result.failedCount),
      truncated: result.truncated === true,
    }
  }
  return { ...state, ...next }
}

/** 第一轮有未保存的本地改动时，需要重新确认。 */
export function memoryPointsCanGenerate(
  confirmed: boolean, savedIds: readonly string[], selectedIds: readonly string[], removedIds: readonly string[],
): boolean {
  return confirmed && savedIds.some((id) => id !== NPC_ZERO_ID) && removedIds.length === 0 &&
    savedIds.length === selectedIds.length && savedIds.every((id, index) => id === selectedIds[index])
}

/** 0 号置顶行的固定 id，与后端 ZERO_ITEM 同源契约。 */
export const NPC_ZERO_ID = 'npc-zero'
// ---------------------------------------------------------------------------
// 备团页引导文案
// ---------------------------------------------------------------------------

/** 候选解析区：无模组时的上传引导。 */
export const PARSE_GUIDE_TEXT =
  '上传模组文件后即可开始解析。'

/** 模组 NPC 库空态。 */
export const MODULE_NPC_EMPTY_TEXT = '暂无已装配的 NPC。'

/** 预设 NPC 库使用侧只读说明。 */
export const PRESET_READONLY_TEXT =
  '这里的预设只读。新增人物、上传立绘和删除请前往仓库管理。'

/** 第四任务槽：单角色装配，独立于前三槽。 */
export interface AssemblyTaskState extends CandidateTaskState {
  characterId: string | null
  npcId: string | null
  name: string | null
  origin: 'generated' | null
  pointCount: number
}

export function initialAssemblyTaskState(): AssemblyTaskState {
  return { ...initialCandidateTaskState(), characterId: null, npcId: null, name: null, origin: null, pointCount: 0 }
}

export function reduceAssemblyTaskEvent(
  state: AssemblyTaskState, eventName: string, dataText: string,
): AssemblyTaskState {
  const next = reduceCandidateTaskEvent(state, eventName, dataText)
  if (next === state) return state
  const data = parseEventData(dataText)
  if (eventName === 'done' && next.phase === 'done' && data !== null) {
    const result = isRecord(data.result) ? data.result : {}
    return {
      ...state, ...next, stage: 'NPC 装配完成',
      npcId: asString(result.npcId), characterId: asString(result.characterId) ?? state.characterId,
      name: asString(result.name), origin: result.origin === 'generated' ? 'generated' : null,
      pointCount: asInt(result.pointCount),
    }
  }
  return { ...state, ...next }
}

/** 已装配徽标只消费当前模组 roster。 */
export function assembledCharacterIds(
  roster: { moduleName: string; moduleId: string; items: readonly { characterId: string }[] } | null,
  module: { moduleName: string; moduleId: string } | null,
): ReadonlySet<string> {
  return new Set(roster && module && roster.moduleName === module.moduleName && roster.moduleId === module.moduleId
    ? roster.items.map((item) => item.characterId) : [])
}

export function assemblyDisabled(characterId: string, assembled: ReadonlySet<string>, busy: boolean): boolean {
  void assembled
  void characterId
  return busy
}

/** 0 号对玩家不露内部代号（2026-10-14 拍板）：直接生成时恒显此名。 */
export const NPC_ZERO_DISPLAY_NAME = '世界意志'

/** D7 对话窗也复用此显示层组合；card 与 roster.name 不回写。
 *  0 号特例：预设代入恒显预设名（不拼原模组名后缀，避免带出「0 号」代号）；否则恒显「世界意志」。 */
export function npcDisplayName(
  item: { characterId?: string; origin: 'generated' | 'preset'; name: string; card: Record<string, unknown> },
  showOriginalModuleName: boolean,
): string {
  if (item.characterId === NPC_ZERO_ID) {
    return item.origin === 'preset' && typeof item.card.name === 'string' && item.card.name !== ''
      ? item.card.name
      : NPC_ZERO_DISPLAY_NAME
  }
  if (item.origin === 'generated') return item.name
  const presetName = typeof item.card.name === 'string' ? item.card.name : item.name
  return showOriginalModuleName ? presetName + '（' + item.name + '）' : presetName
}

export function npcDeleteDescription(displayName: string): string {
  return '确认删除「' + displayName + '」？立绘将一并删除；删除后可回候选列表重新装配。'
}
