#!/usr/bin/env node
/** D5R3 候选提取静态与纯计算冒烟，无服务、无网络。 */
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { API_ERROR_CODES, ApiError, mapBackendErrorCode } from '../src/api/client/errors.ts'
import {
  NPC_ZERO_ID,
  initialCandidateTaskState,
  reduceCandidateTaskEvent,
} from '../src/stores/prepare-core.ts'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src')
const source = (part) => fs.readFileSync(path.join(root, part), 'utf8')
let count = 0
function check(name, condition) {
  assert.ok(condition, name)
  count += 1
}

check('MODULE_NOT_FOUND 码表', typeof API_ERROR_CODES.MODULE_NOT_FOUND === 'string')
check('CANDIDATES_INVALID 码表', typeof API_ERROR_CODES.CANDIDATES_INVALID === 'string')
check('MODULE_NOT_FOUND 映射', mapBackendErrorCode('MODULE_NOT_FOUND') === 'MODULE_NOT_FOUND')
check('CANDIDATES_INVALID 映射', mapBackendErrorCode('CANDIDATES_INVALID') === 'CANDIDATES_INVALID')
check('MODULE_NOT_FOUND 不可重试', !new ApiError({ code: 'MODULE_NOT_FOUND' }).retryable)
check('CANDIDATES_INVALID 不可重试', !new ApiError({ code: 'CANDIDATES_INVALID' }).retryable)
check('0 号 id', NPC_ZERO_ID === 'npc-zero')

const initial = initialCandidateTaskState()
check('第二槽初始 idle', initial.phase === 'idle' && initial.percent === 0)
const first = reduceCandidateTaskEvent(initial, 'progress', '{"percent":15,"stage":"取全文"}')
check('第二槽进度', first.phase === 'running' && first.percent === 15 && first.stage === '取全文')
const lower = reduceCandidateTaskEvent(first, 'progress', '{"percent":5,"stage":"读取清单"}')
check('进度单调', lower.percent === 15)
const done = reduceCandidateTaskEvent(first, 'done', '{"finishReason":"stop","result":{"moduleName":"绿龙","itemCount":2}}')
check('done 终态', done.phase === 'done' && done.percent === 100 && done.itemCount === 2)
const error = reduceCandidateTaskEvent(first, 'error', '{"errorCode":"LLM_UPSTREAM_ERROR","message":"解析失败"}')
check('error 终态', error.phase === 'error' && error.errorCode === 'LLM_UPSTREAM_ERROR')
const aborted = reduceCandidateTaskEvent(first, 'done', '{"finishReason":"aborted"}')
check('取消无假完成', aborted.phase === 'idle')
check('非法 JSON 原态', reduceCandidateTaskEvent(first, 'progress', 'oops') === first)

const section = source('pages/prepare/candidate-parse-section.tsx')
for (const label of ['确认出场人格', '生成记忆点', '确认记忆点', '完成', 'D6R1 实装']) {
  check('四步条 ' + label, section.includes(label))
}
check('0 号固定置顶', section.includes('NPC_ZERO_ID') && section.includes("disabled={pinned || task.phase === 'running'}"))
check('逐行可删', section.includes('removeCandidate(item.id)'))
check('确认写入', section.includes('confirmCandidates()'))
const progress = source('pages/prepare/module-upload-progress.tsx')
check('线②真实进度', progress.includes('candidateTask.percent') && progress.includes('candidateTask.stage'))
check('线②终态', progress.includes("candidateTask.phase === 'done'") && progress.includes("candidateTask.phase === 'error'"))
check('线② idle 占位', progress.includes('placeholderRow') && progress.includes('NPC_CANDIDATE_PLACEHOLDER_TEXT'))
const store = source('stores/prepare.ts')
check('第二任务槽', store.includes('candidateTask: CandidateTaskState') && store.includes('candidateConnection'))
check('档案 epoch 失效', store.includes('ensureProfile: (profile, epoch)') && store.includes('closeCandidateConnection()'))
check('候选 GET POST PUT', store.includes("'/api/modules/candidates'") && store.includes("'/api/modules/candidates/extract'"))
check('SSE reducer 接线', store.includes('reduceCandidateTaskEvent'))
check('备团页不直连 fetch', !/\bfetch\s*\(/.test(section + progress + store))

console.log('[smoke-candidates] ' + count + '/' + count + ' 断言通过')