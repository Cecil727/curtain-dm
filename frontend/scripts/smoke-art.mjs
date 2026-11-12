import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const src = path.join(frontend, 'src')
const art = path.join(src, 'assets/ui')
const css = fs.readFileSync(path.join(src, 'index.css'), 'utf8')
const manifest = JSON.parse(fs.readFileSync(path.join(art, 'manifest.json'), 'utf8'))
const checks = []
function check(name, ok, detail = '') {
  checks.push(Boolean(ok))
  console.log(`[${ok ? 'PASS' : 'FAIL'}] ${name}${detail ? ' — ' + detail : ''}`)
}
const read = (name) => fs.readFileSync(path.join(src, name), 'utf8')
function files(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const target = path.join(dir, entry.name)
    return entry.isDirectory() ? files(target) : [target]
  })
}
function themeTokens(theme) {
  const block = css.match(new RegExp('\\[data-theme="' + theme + '"\\]\\s*\\{([^}]+)\\}'))?.[1] ?? ''
  return Object.fromEntries([...block.matchAll(/(--[\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]))
}
const themes = Object.fromEntries(['classical', 'modern'].map((theme) => [theme, themeTokens(theme)]))
function luminance(hex) {
  if (!/^#[0-9a-f]{6}$/i.test(hex)) throw new Error('Unresolved sRGB token: ' + hex)
  const channels = [1, 3, 5].map((offset) => parseInt(hex.slice(offset, offset + 2), 16) / 255)
    .map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4)
  return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722
}
function contrast(fg, bg) {
  const [light, dark] = [luminance(fg), luminance(bg)].sort((a, b) => b - a)
  return (light + 0.05) / (dark + 0.05)
}
const pairs = [
  ['foreground', 'background'], ['card-foreground', 'card'], ['popover-foreground', 'popover'],
  ['muted-foreground', 'background'], ['muted-foreground', 'card'], ['muted-foreground', 'muted'],
  ['primary-foreground', 'primary'], ['secondary-foreground', 'secondary'],
  ['accent-foreground', 'accent'], ['sidebar-foreground', 'sidebar'],
  ['sidebar-accent-foreground', 'sidebar-accent'], ['primary', 'background'],
  ['primary', 'card'], ['destructive', 'background'], ['destructive', 'card'],
]
const ratios = {}
for (const [theme, tokens] of Object.entries(themes)) {
  ratios[theme] = {}
  for (const [fg, bg] of pairs) {
    const value = contrast(tokens['--' + fg], tokens['--' + bg])
    ratios[theme][fg + '/' + bg] = Number(value.toFixed(3))
    check(`WCAG ${theme} ${fg}/${bg} >=4.5:1`, value >= 4.5, value.toFixed(3) + ':1')
  }
}
if (!process.argv.includes('--contrast-only')) {
  check('manifest v1 / sample / 十二槽', manifest.version === 1 && manifest.watermark === 'sample' && manifest.slots.length === 12)
  check('槽位 id 唯一', new Set(manifest.slots.map((s) => s.slotId)).size === 12)
  const expected = [
    ['logo', 256, 256], ['splash-frame-01', 1280, 800],
    ...['play', 'prepare', 'vault', 'settings'].map((p) => ['bg-' + p, 1920, 1080]),
    ...['npc-library', 'candidates', 'retrieval', 'preset-library'].map((p) => ['empty-' + p, 512, 512]),
    ['portrait-placeholder-lg', 832, 1216], ['portrait-placeholder-sm', 512, 512],
  ]
  const registered = []
  let totalBytes = 0
  for (const [id, width, height] of expected) {
    const slot = manifest.slots.find((item) => item.slotId === id)
    check(id + ' 规格及必填字段', slot && slot.width === width && slot.height === height &&
      ['category', 'placeholderFile', 'finalFile', 'finalFormat', 'budgetKB', 'consume', 'vRound', 'wiredNow', 'notes'].every((key) => key in slot))
    if (!slot) continue
    if (slot.category === 'A') {
      const splash = fs.readFileSync(path.join(art, slot.finalFile), 'utf8')
      const splashBytes = Buffer.byteLength(splash)
      totalBytes += splashBytes
      check('实时开屏接入并低于预算', slot.wiredNow && splashBytes <= slot.budgetKB * 1024 &&
        splash.includes('mountCurtainSplash') && read('components/layout/app-shell.tsx').includes('<SplashOverlay'))
      continue
    }
    const token = slot.consume.replace(/^token /, '')
    const value = themes.classical[token] ?? ''
    const activeFile = value.match(/^url\(['"]?\.\/assets\/ui\/([^'")]+)['"]?\)$/)?.[1]?.split('?')[0]
    check(id + ' manifest ↔ classical 资源令牌', activeFile === slot.finalFile, value)
    check(id + ' modern 资源令牌可解析为 none', themes.modern[token] === 'none')
    const assetPath = path.join(art, activeFile ?? '__missing__')
    const exists = fs.existsSync(assetPath)
    check(id + ' 注册资源真实存在', exists, activeFile)
    if (!exists) continue
    registered.push(activeFile)
    const bytes = fs.statSync(assetPath).size
    totalBytes += bytes
    check(id + ' 单槽预算', bytes <= slot.budgetKB * 1024, bytes + ' bytes / ' + slot.budgetKB + ' KiB')
    if (activeFile === slot.placeholderFile) {
      const svg = fs.readFileSync(assetPath, 'utf8')
      check(id + ' SVG 规格', svg.includes(`viewBox="0 0 ${width} ${height}"`))
      const texts = [...svg.matchAll(/<text\b[^>]*>([^<]*)<\/text>/g)].map((m) => m[1])
      check(id + ' sample 水印与标注文字白名单', texts.includes('sample') && texts.includes(id) &&
        texts.includes(`${width} × ${height}`) && texts.every((text) => ['sample', id, `${width} × ${height}`].includes(text)))
    }
  }
  check('11 个静态槽已切换到正式资源', new Set(registered).size === 11)
  check('三张装饰、十个古典图标全部登记', manifest.decorations.length === 3 && manifest.icons.length === 10 && manifest.deferred.length === 0)
  for (const item of manifest.decorations) {
    check(item.asset + ' 由古典主题 CSS 绘制', item.renderer === 'css' && !item.file &&
      css.includes('[data-theme="classical"]') && css.includes(item.consume))
  }
  check('三份原始框架位图不参与前端渲染',
    !/ui-(?:border-nine-slice|corner-tl|divider)\.webp|\bborder-image\s*:/.test(css))
  for (const item of manifest.icons) {
    const bytes = fs.readFileSync(path.join(art, item.file))
    totalBytes += bytes.length
    check(item.file + ' 格式及预算', bytes.length <= item.budgetKB * 1024 &&
      (item.file.endsWith('.svg') ? bytes.toString().includes('viewBox="0 0 24 24"') : bytes.subarray(8, 12).toString() === 'WEBP'))
  }
  check('UI 素材总增量 <=10MiB', totalBytes <= 10 * 1024 * 1024, totalBytes + ' bytes')
  const components = files(src).filter((name) => name.endsWith('.tsx'))
  check('组件无 url() 资源直引', components.every((name) => !/\burl\s*\(/i.test(fs.readFileSync(name, 'utf8'))))
  check('组件无 sample 占位文件直引', components.every((name) => !/ui-(?:bg-|empty-|portrait-|logo|splash-)|art-splash-frame/.test(fs.readFileSync(name, 'utf8'))))
  const declared = new Set([...css.matchAll(/(--[\w-]+)\s*:/g)].map((m) => m[1]))
  const unresolved = [...css.matchAll(/var\((--[\w-]+)/g)].map((m) => m[1]).filter((name) => !declared.has(name) && name !== '--page-art')
  check('所有 var() 引用可解析到令牌', unresolved.length === 0, unresolved.join(','))
  for (const [token, size] of [['2xs',12], ['xs',13], ['sm',14], ['base',16], ['lg',20], ['xl',24], ['2xl',24]]) {
    check('字号令牌 ' + token + ' 可解析', css.includes(`--text-${token}: ${size}px;`))
  }
  check('双主题遮罩令牌可解析', Number(themes.classical['--bg-veil']) >= .7 && Number(themes.classical['--bg-veil']) <= .85 && themes.modern['--bg-veil'] === '0')
  check('dark 变体桥接可解析', css.includes('@custom-variant dark (&:is([data-theme="classical"] *));') && !css.includes('.dark {'))
  const about = read('pages/about/index.tsx')
  for (const statement of [
    '规则知识库来源（开源项目《5E不全书》，GPL-3.0，https://github.com/DND5eChm/DND5e_chm，随包内置默认展示）',
    '预设人格之社区二创角色设定：中文 DND 社区二创（非威世智官方设定）',
  ]) check('F-02-6 逐字来源声明', about.includes(statement))
  const pkg = JSON.parse(fs.readFileSync(path.join(frontend, 'package.json'), 'utf8'))
  check('关于页应用版本与 package 一致', about.includes("const APPLICATION_VERSION = '" + pkg.version + "'"))
  check('关于页零后端消费', !/apiRequest|fetch\(|useBackendStore|useVaultStore/.test(about))
  const empty = read('components/ui/empty-state.tsx')
  check('共用空态语义与无图变体', empty.includes('role="status" data-testid="empty-state"') && empty.includes('illustration?') && empty.includes('hint?'))
  for (const prefix of ['console', 'npc']) {
    const source = read(prefix === 'console' ? 'components/console/console-panel.tsx' : 'components/npc/npc-chat-panel.tsx')
    check(prefix + ' 语音错误与正常状态可区分', source.includes("role={voiceAlert ? 'alert' : 'status'}") &&
      source.includes('data-testid="' + prefix + '-voice-status"') && source.includes('未识别|无法确认'))
  }
  // 真执行主题模块；浏览器全局均为本地替身，不触碰真实 localStorage。
  const previous = Object.fromEntries(['window', 'document', 'localStorage'].map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  let saved = null
  let denied = false
  const handlers = new Map()
  try {
    globalThis.document = { documentElement: { dataset: {} } }
    globalThis.window = { addEventListener: (name, listener) => handlers.set(name, listener) }
    globalThis.localStorage = {
      getItem: () => { if (denied) throw new Error('storage unavailable'); return saved },
      setItem: (_key, value) => { if (denied) throw new Error('storage unavailable'); saved = value },
    }
    const url = new URL('../src/lib/theme.ts', import.meta.url)
    const theme = await import(url.href + '?smoke-initial')
    check('主题默认 classical', document.documentElement.dataset.theme === 'classical')
    theme.setTheme('modern')
    check('显式切换 modern 并持久化', document.documentElement.dataset.theme === 'modern' && saved === 'modern')
    await import(url.href + '?smoke-reload')
    check('新窗口恢复持久化 modern', document.documentElement.dataset.theme === 'modern')
    saved = 'invalid'
    handlers.get('storage')({ key: 'curtain-ui-theme' })
    check('无效持久化值回落 classical', document.documentElement.dataset.theme === 'classical')
    saved = 'modern'
    handlers.get('storage')({ key: 'unrelated' })
    check('无关 storage 事件不改主题', document.documentElement.dataset.theme === 'classical')
    handlers.get('storage')({ key: 'curtain-ui-theme' })
    check('跨窗口 storage 同步', document.documentElement.dataset.theme === 'modern')
    saved = null
    handlers.get('storage')({ key: null })
    check('清除持久化回落 classical', document.documentElement.dataset.theme === 'classical')
    denied = true
    theme.setTheme('modern')
    check('持久化失败仍可本窗切换', document.documentElement.dataset.theme === 'modern')
    await import(url.href + '?smoke-denied')
    check('持久化不可读时安全默认', document.documentElement.dataset.theme === 'classical')
  } finally {
    for (const [key, descriptor] of Object.entries(previous)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor)
      else delete globalThis[key]
    }
  }
}
console.log('CONTRAST_JSON ' + JSON.stringify(ratios))
const failed = checks.filter((ok) => !ok).length
console.log(`[smoke-art] 断言 ${checks.length} 条，通过 ${checks.length - failed} 条，失败 ${failed} 条`)
process.exitCode = failed ? 1 : 0
