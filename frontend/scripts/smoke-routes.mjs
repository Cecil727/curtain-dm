#!/usr/bin/env node
/**
 * R4 路由表冒烟（验收标准 #3）——**零服务器**：不启 vite dev / vite preview，
 * 纯静态扫描路由表源文件 + 校验「懒加载 chunk 指向的模块文件真实存在」。
 *
 * 四组断言：
 *  A) 路由齐全：`/`、`/play`、`/prepare`、`/vault`、`/settings` + `*` 兜底；
 *  B) 懒加载：6 个页面组件全部经 React.lazy 动态 import，每个 specifier 都能按
 *     bundler 解析顺序（`x.ts` / `x.tsx` / `x/index.ts` / `x/index.tsx`）落到真实文件，
 *     且页面目录结构为 `src/pages/<name>/index.tsx`、文件有 default 导出；
 *  C) 装配：App.tsx 用 HashRouter（Tauri 生产态自定义协议，避免深路径刷新 404），
 *     Suspense fallback 是统一占位组件，AppShell 包住路由表；
 *  D) 一致性：`/` 重定向到 HOME_PATH='/play'；侧边栏 4 条导航与业务路由一一对应。
 *
 * 收尾：`process.exitCode` + 500ms 兜底退出（Windows 上断言后立即 `process.exit()`
 * 会踩 libuv 断言崩溃，见 R3 实测）。
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const FRONTEND_ROOT = path.resolve(HERE, '..')
const SRC_ROOT = path.join(FRONTEND_ROOT, 'src')

const ROUTES_FILE = path.join(SRC_ROOT, 'routes.tsx')
const APP_FILE = path.join(SRC_ROOT, 'App.tsx')

/** 期望的路由声明（4 业务页 + 根重定向 + 404 兜底）。 */
const EXPECTED_PATHS = ['/', '/play', '/prepare', '/vault', '/settings', '/npc-window', '/about', '*']

/** 期望的侧边栏业务路由（与 routes.tsx 的 NAV_ITEMS 对应）。 */
const BUSINESS_PATHS = ['/play', '/prepare', '/vault', '/settings']

/** 断言结果收集（收尾统一汇总成退出码）。 */
const checks = []

/**
 * 记录一条断言。
 * @param {string} name 断言描述
 * @param {boolean} ok 是否通过
 * @param {string} detail 证据（实际值）
 */
function check(name, ok, detail = '') {
  checks.push(ok)
  console.log(`${ok ? '[PASS]' : '[FAIL]'} ${name}${detail === '' ? '' : ` — ${detail}`}`)
}

/**
 * 读文件，不存在返回 null（让断言自己给出可读的失败信息）。
 * @param {string} file 绝对路径
 * @returns {string|null} 文件内容
 */
function readFileOrNull(file) {
  return fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : null
}

/**
 * 按 bundler 解析顺序把 `@/xxx` 说明符解析成真实文件（镜像 Vite 的目录/扩展名解析）。
 * @param {string} specifier 形如 '@/pages/play'
 * @returns {string|null} 命中文件的绝对路径
 */
function resolveModuleFile(specifier) {
  if (!specifier.startsWith('@/')) {
    return null
  }
  const base = path.join(SRC_ROOT, specifier.slice(2))
  const candidates = [
    `${base}.ts`,
    `${base}.tsx`,
    path.join(base, 'index.ts'),
    path.join(base, 'index.tsx'),
  ]
  return candidates.find((candidate) => fs.existsSync(candidate)) ?? null
}

/** 相对仓库前端根目录的短路径（日志用）。 */
function short(file) {
  return path.relative(FRONTEND_ROOT, file).replaceAll('\\', '/')
}

function main() {
  // ---- A) 路由表齐全 ----
  const routesSource = readFileOrNull(ROUTES_FILE)
  check('A 路由表源文件存在（src/routes.tsx）', routesSource !== null, short(ROUTES_FILE))
  if (routesSource === null) {
    return
  }

  const routeMatches = [
    ...routesSource.matchAll(/<Route\s+path="([^"]+)"\s+element=\{<(\w+)[^>]*\/>\}\s*\/>/g),
  ]
  const declaredPaths = routeMatches.map((match) => match[1])
  const missingPaths = EXPECTED_PATHS.filter((expected) => !declaredPaths.includes(expected))

  check(
    `A 路由声明齐全（${EXPECTED_PATHS.join(' / ')}）`,
    missingPaths.length === 0 && declaredPaths.length === EXPECTED_PATHS.length,
    `declared=[${declaredPaths.join(', ')}]` + (missingPaths.length > 0 ? ` 缺失=${missingPaths.join(',')}` : ''),
  )

  const notFoundRoute = routeMatches.find((match) => match[1] === '*')
  check(
    'A 404 兜底存在且 element 指向 NotFoundPage',
    notFoundRoute !== undefined && notFoundRoute[2] === 'NotFoundPage',
    notFoundRoute === undefined ? '未找到 path="*"' : `* → <${notFoundRoute[2]} />`,
  )

  // ---- B) 懒加载与 chunk 文件存在性 ----
  const lazyMatches = [
    ...routesSource.matchAll(/const\s+(\w+)\s*=\s*lazy\(\s*\(\)\s*=>\s*import\('([^']+)'\)\s*\)/g),
  ]
  const lazyByName = new Map(lazyMatches.map((match) => [match[1], match[2]]))
  check(
    'B 7 个页面组件全部走 React.lazy 动态 import',
    lazyMatches.length === 7,
    `lazy=[${[...lazyByName.keys()].join(', ')}]`,
  )

  for (const [name, specifier] of lazyByName) {
    const file = resolveModuleFile(specifier)
    check(
      `B ${name} ← ${specifier} 解析到真实 chunk 源文件`,
      file !== null,
      file === null ? '未找到可解析文件' : short(file),
    )
    if (file === null) {
      continue
    }
    check(
      `B ${name} 页面目录结构为 src/pages/<name>/index.tsx`,
      (name === 'NpcWindowPage' ? path.basename(file) === 'npc-window.tsx' : path.basename(file) === 'index.tsx') && file.startsWith(path.join(SRC_ROOT, 'pages')),
      short(file),
    )
    check(
      `B ${name} 所在文件有 default 导出（React.lazy 的前提）`,
      /export default/.test(fs.readFileSync(file, 'utf8')),
      short(file),
    )
  }

  const businessRoutes = routeMatches.filter((match) => BUSINESS_PATHS.includes(match[1]))
  const notLazy = businessRoutes.filter((match) => !lazyByName.has(match[2]))
  check(
    'B 4 条业务路由的 element 全部指向懒加载组件',
    businessRoutes.length === 4 && notLazy.length === 0,
    notLazy.length === 0 ? `routes=${businessRoutes.length}` : `未懒加载：${notLazy.map((m) => m[1]).join(',')}`,
  )
  check(
    'B 4 条业务路由各指向独立页面组件（无重复挂载）',
    new Set(businessRoutes.map((match) => match[2])).size === 4,
    `components=[${businessRoutes.map((match) => match[2]).join(', ')}]`,
  )

  check('关于页从设置入口可达', fs.readFileSync(path.join(SRC_ROOT, 'pages/settings/index.tsx'), 'utf8').includes('to="/about"'))
  check('关于页返回知识库信息面', fs.readFileSync(path.join(SRC_ROOT, 'pages/about/index.tsx'), 'utf8').includes('to="/vault"'))
  // ---- C) 路由基座与装配 ----
  const appSource = readFileOrNull(APP_FILE)
  check(
    'C App.tsx 使用 HashRouter（Tauri 生产态无 history fallback，深路径刷新不炸）',
    appSource !== null && /<HashRouter>/.test(appSource) && /from 'react-router'/.test(appSource),
    appSource === null ? '未找到 src/App.tsx' : short(APP_FILE),
  )
  check(
    'C Suspense fallback 是统一占位组件 PageFallback',
    appSource !== null && /<Suspense fallback=\{<PageFallback \/>\}>/.test(appSource),
    appSource === null ? '未找到 src/App.tsx' : 'App.tsx',
  )
  check(
    'C 现有页面与404保留AppShell，仅NPC窗口脱壳',
    appSource !== null && appSource.includes("pathname === '/npc-window' ? content : <AppShell><ArchiveCloseGuard />{content}</AppShell>"),
    appSource === null ? '未找到 src/App.tsx' : 'App.tsx',
  )

  // ---- D) 根重定向与导航一致性 ----
  const rootRoute = routeMatches.find((match) => match[1] === '/')
  const homePath = routesSource.match(/export const HOME_PATH = '([^']+)'/)?.[1] ?? '(未定义)'
  check(
    "D 根路径 '/' 重定向到 HOME_PATH='/play'",
    rootRoute !== undefined &&
      rootRoute[2] === 'Navigate' &&
      /to=\{HOME_PATH\}/.test(rootRoute[0]) &&
      homePath === '/play',
    `HOME_PATH=${homePath}`,
  )

  const navPaths = [...routesSource.matchAll(/\{ path: '(\/[^']*)', label: '/g)].map((match) => match[1])
  check(
    'D 侧边栏 4 条导航都指向真实路由（导航不漂移）',
    navPaths.length === 4 && navPaths.every((navPath) => declaredPaths.includes(navPath)),
    `nav=[${navPaths.join(', ')}]`,
  )
  check(
    'D 4 条业务路由都有侧边栏入口（无死角页面）',
    BUSINESS_PATHS.every((expected) => navPaths.includes(expected)),
    `nav=[${navPaths.join(', ')}]`,
  )
}

try {
  main()
} catch (error) {
  console.error(`[smoke-routes] 异常：${error instanceof Error ? error.message : String(error)}`)
  checks.push(false)
}

const failed = checks.filter((ok) => !ok).length
console.log(`[smoke-routes] 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`)
process.exitCode = failed === 0 ? 0 : 1
// Windows：断言后立即 process.exit() 会踩 libuv 断言崩溃，统一 500ms 兜底退出
setTimeout(() => {
  process.exit(process.exitCode ?? 0)
}, 500)
