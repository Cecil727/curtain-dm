#!/usr/bin/env node
/** 麦克风生成客户端契约 smoke；纯计算，无服务、无网络。 */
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
const models = spec.components.schemas
for (const [action, method, model] of [
  ['status', 'get', 'MicStatusResponse'],
  ['acquire', 'post', 'MicAcquireResponse'],
  ['release', 'post', 'MicStatusResponse'],
]) {
  const url = `/api/mic/${action}`
  const endpoint = spec.paths[url]
  const operation = endpoint?.[method]
  check(`${action} 生成路径`, schema.includes(`"${url}"`))
  check(`${action} 唯一HTTP方法`, Object.keys(endpoint ?? {}).join() === method)
  check(`${action} 200响应类型`, operation?.responses?.['200']?.content?.['application/json']?.schema?.$ref?.endsWith(`/${model}`))
  check(`${action} 无SSE或任务`, !JSON.stringify(operation ?? {}).includes('text/event-stream') && !JSON.stringify(operation ?? {}).includes('taskId'))
  if (method === 'post') {
    const request = operation?.requestBody
    check(`${action} 必填JSON请求`, request?.required === true && Boolean(request?.content?.['application/json']))
    const variants = request?.content?.['application/json']?.schema
    check(`${action} console与npc两种目标`, (variants?.oneOf ?? variants?.anyOf ?? []).map((x) => x.$ref?.split('/').at(-1)).sort().join() === 'MicConsoleTarget,MicNpcTarget')
    check(`${action} 422统一错误体`, operation?.responses?.['422']?.content?.['application/json']?.schema?.$ref?.endsWith('/ApiErrorResponse'))
  }
}
for (const [name, fields] of [
  ['MicConsoleTarget', ['kind']], ['MicNpcTarget', ['kind', 'npcId']],
  ['MicStatusResponse', ['holder', 'revision']], ['MicAcquireResponse', ['holder', 'revision', 'evicted']],
]) {
  const model = models[name]
  const properties = name === 'MicNpcTarget' ? [...fields, 'scope'] : fields
  check(`${name} 生成客户端类型`, schema.includes(`${name}:`))
  check(`${name} 精确字段`, Object.keys(model?.properties ?? {}).sort().join() === properties.slice().sort().join())
  check(`${name} 必填字段`, model?.required?.slice().sort().join() === fields.slice().sort().join())
  check(`${name} 拒绝额外字段`, model?.additionalProperties === false)
}
check('console kind枚举', models.MicConsoleTarget?.properties.kind.const === 'console')
check('npc kind枚举', models.MicNpcTarget?.properties.kind.const === 'npc')
check('npcId非空字符串', models.MicNpcTarget?.properties.npcId.type === 'string' && models.MicNpcTarget?.properties.npcId.minLength === 1)
const npcScope = models.MicNpcTarget?.properties.scope
check('NPC scope 区分开团和备团，旧请求默认开团', npcScope?.enum?.join() === 'play,prepare' && npcScope.default === 'play')
for (const name of ['MicStatusResponse', 'MicAcquireResponse']) {
  check(`${name} revision非负整数`, models[name]?.properties.revision.type === 'integer' && models[name]?.properties.revision.minimum === 0)
  check(`${name} holder可空`, models[name]?.properties.holder.anyOf?.some((x) => x.type === 'null'))
}
check('evicted可空', models.MicAcquireResponse?.properties.evicted.anyOf?.some((x) => x.type === 'null'))
check('生成客户端camelCase npcId', schema.includes('npcId: string;'))
check('生成客户端revision', schema.includes('revision: number;'))
const passed = checks.filter(Boolean).length
console.log(`[smoke-mic] 断言 ${checks.length} 条，通过 ${passed} 条，失败 ${checks.length - passed} 条`)
process.exitCode = passed === checks.length ? 0 : 1
