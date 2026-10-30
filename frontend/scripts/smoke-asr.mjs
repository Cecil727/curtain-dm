#!/usr/bin/env node
/** ASR 生成客户端契约 smoke；Node 纯计算，无服务、无网络。 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const schema = fs.readFileSync(path.join(root, 'frontend/src/api/schema.d.ts'), 'utf8')
const spec = JSON.parse(fs.readFileSync(path.join(root, 'backend/openapi.json'), 'utf8'))
const checks = []
function check(label, ok) {
  checks.push(Boolean(ok))
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${label}`)
}
const endpoint = spec.paths['/api/asr/transcribe']
const operation = endpoint?.post
const request = spec.components.schemas.AsrTranscribeRequest
const response = spec.components.schemas.AsrTranscribeResponse
const fields = ['text', 'language', 'languageProbability', 'durationMs', 'elapsedMs', 'words', 'hasSpeech', 'speechEndMs']
check('生成客户端包含ASR路径', schema.includes('"/api/asr/transcribe"'))
check('仅POST同步入口', Boolean(operation) && Object.keys(endpoint ?? {}).join() === 'post')
check('JSON请求', Boolean(operation?.requestBody?.content?.['application/json']))
check('请求包含有界术语和探测选项', Object.keys(request?.properties ?? {}).sort().join() === 'audioBase64,detectOnly,language,mimeType,vocabulary,wordTimestamps')
check('两字段必填', request?.required?.slice().sort().join() === 'audioBase64,mimeType')
check('拒绝未知字段', request?.additionalProperties === false)
check('base64上限10MiB', request?.properties.audioBase64.maxLength === 10 * 1024 * 1024)
check('base64非空', request?.properties.audioBase64.minLength === 1)
check('mime含wav及浏览器格式', ['audio/wav', 'audio/webm', 'audio/ogg', 'audio/mp4'].every((mime) => request?.properties.mimeType.enum.includes(mime)))
check('200响应类型', operation?.responses?.['200']?.content?.['application/json']?.schema?.$ref?.endsWith('/AsrTranscribeResponse'))
check('422顶层契约', operation?.responses?.['422']?.content?.['application/json']?.schema?.$ref?.endsWith('/ApiErrorResponse'))
check('500顶层契约', operation?.responses?.['500']?.content?.['application/json']?.schema?.$ref?.endsWith('/ApiErrorResponse'))
check('响应八字段', Object.keys(response?.properties ?? {}).sort().join() === fields.slice().sort().join())
check('响应八字段必填', response?.required?.slice().sort().join() === fields.slice().sort().join())
for (const field of fields) check(`生成客户端字段 ${field}`, schema.includes(`${field}:`))
check('语言概率范围', response?.properties.languageProbability.minimum === 0 && response?.properties.languageProbability.maximum === 1)
check('耗时正数', response?.properties.elapsedMs.exclusiveMinimum === 0)
check('无任务句柄或SSE', !JSON.stringify(operation ?? {}).includes('text/event-stream') && !('taskId' in (response?.properties ?? {})))
check('生成客户端请求类型', schema.includes('AsrTranscribeRequest:'))
check('生成客户端响应类型', schema.includes('AsrTranscribeResponse:'))
const passed = checks.filter(Boolean).length
console.log(`[smoke-asr] ${passed}/${checks.length} 断言通过`)
process.exitCode = passed === checks.length ? 0 : 1