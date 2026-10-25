#!/usr/bin/env node
/** D9R6：真实 helper 与四处 TSX 事件处理器，零 DOM、零服务、零网络。 */
import fs from 'node:fs'
import ts from 'typescript'

const checks = []
function check(name, ok) {
  checks.push(Boolean(ok))
  console.log(`[${ok ? 'PASS' : 'FAIL'}] ${name}`)
}
const read = (name) => fs.readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
function load(source, modules) {
  const code = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText
  const module = { exports: {} }
  new Function('require', 'module', 'exports', code)((name) => {
    if (!(name in modules)) throw new Error('Unexpected import: ' + name)
    return modules[name]
  }, module, module.exports)
  return module.exports
}
const calls = []
let failOpen = false
const helper = load(read('lib/external-link.ts'), {
  '@tauri-apps/plugin-opener': { openUrl: async (url) => {
    calls.push(['opener', url])
    if (failOpen) throw new Error('simulated opener failure')
  } },
})
const originalWindow = Object.getOwnPropertyDescriptor(globalThis, 'window')
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
const browser = { open: (...args) => { calls.push(['browser', ...args]); return null } }
const copied = []
const settle = async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve() }
let host
const hooks = {
  useState(initial) {
    const owner = host
    const index = owner.cursor++
    if (!(index in owner.slots)) owner.slots[index] = initial
    return [owner.slots[index], (value) => { owner.slots[index] = value }]
  },
  useEffect() {},
}
const jsx = (type, props) => ({ type, props: props ?? {} })
const ui = Object.fromEntries(['Card', 'CardContent', 'CardDescription', 'CardHeader', 'CardTitle'].map((name) => [name, name]))
const base = { react: hooks, 'react/jsx-runtime': { jsx, jsxs: jsx },
  '@/components/ui/card': ui, '@/lib/external-link': helper }
function mount(Component) {
  const owner = { slots: [], cursor: 0 }
  owner.render = () => { host = owner; owner.cursor = 0; owner.tree = Component({ children: '' }); return owner.tree }
  owner.render()
  return owner
}
function nodes(node) {
  if (Array.isArray(node)) return node.flatMap(nodes)
  if (!node || typeof node !== 'object') return []
  return [node, ...nodes(node.props.children)]
}
const event = (url, extra = {}) => ({ button: 0, altKey: false, ctrlKey: false, metaKey: false,
  shiftKey: false, prevented: false, currentTarget: { href: url },
  preventDefault() { this.prevented = true }, ...extra })
try {
  Object.defineProperty(globalThis, 'window', { configurable: true, value: browser })
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: {
    clipboard: { writeText: async (url) => { copied.push(url) } },
  } })
  for (const value of ['', '   ', 'not a url', '/relative', '#anchor', 'https://', 'javascript:alert(1)',
    'file:///C:/test', 'data:text/plain,test', 'mailto:test@example.com', 'ftp://example.com']) {
    calls.length = 0
    await helper.openExternalUrl(value)
    check('非法或非 HTTP(S) 不触发打开：' + JSON.stringify(value), calls.length === 0)
  }
  await helper.openExternalUrl('https://example.com/path?q=中文')
  check('浏览器 HTTPS 回落', calls.at(-1)?.[0] === 'browser')
  check('浏览器 URL 规范化', calls.at(-1)?.[1] === new URL('https://example.com/path?q=中文').href)
  check('浏览器新页与 noopener/noreferrer', calls.at(-1)?.[2] === '_blank' && calls.at(-1)?.[3] === 'noopener,noreferrer')
  await helper.openExternalUrl('http://example.com')
  check('浏览器 HTTP 可打开', calls.at(-1)?.[1] === 'http://example.com/')
  browser.__TAURI_INTERNALS__ = {}
  await helper.openExternalUrl('https://example.com')
  check('Tauri HTTPS 走 opener', calls.at(-1)?.[0] === 'opener' && calls.at(-1)?.[1] === 'https://example.com/')
  await helper.openExternalUrl('http://example.com')
  check('Tauri HTTP 走 opener', calls.at(-1)?.[0] === 'opener' && calls.at(-1)?.[1] === 'http://example.com/')
  failOpen = true
  let rejected = false
  try { await helper.openExternalUrl('https://example.com') } catch { rejected = true }
  check('opener 失败向组件传播', rejected)
  failOpen = false
  check('主键点击可接管', helper.isPlainLinkClick(event('')))

  const audioSource = read('components/audio/audio-panel.tsx')
  const markdownSource = read('components/console/markdown-body.tsx')
  const aboutSource = read('pages/about/index.tsx')
  const audioState = { refresh: async () => {}, loading: false, searching: false,
    presets: null, error: null, category: '', tagL2: null, freeText: '', result: {
      tracks: [{ seq: 1, url: 'https://example.com/track', title: '曲名', author: '', duration: '', features: '' }],
      fallback: { triggered: true, notice: '搜索', items: [{ name: '搜索', searchUrl: 'https://example.com/search' }] },
    } }
  const { AudioPanel } = load(audioSource, { ...base,
    '@/components/ui/empty-state': { EmptyState: 'EmptyState' },
    '@/components/ui/button': { Button: 'button' },
    '@/stores/audio': { useAudioStore: () => audioState }, '@/stores/audio-core': { tagsFor: () => [] },
  })
  const { MarkdownBody } = load(markdownSource, { ...base,
    'react-markdown': { default: 'markdown' }, 'remark-gfm': { default: 'remark' },
  })
  const { default: AboutPage } = load(aboutSource, { ...base, 'react-router': { Link: 'Link' } })
  const audio = mount(AudioPanel)
  const about = mount(AboutPage)
  const markdown = mount(MarkdownBody)
  const renderMarkdownLink = (href) => nodes(markdown.tree).find((node) => node.type === 'markdown')
    .props.components.a({ children: '外链', href })
  const surfaces = [
    ['audio 曲名', audio, () => nodes(audio.tree).find((node) => node.type === 'a' && node.props.href.endsWith('/track'))],
    ['audio searchUrl', audio, () => nodes(audio.tree).find((node) => node.type === 'a' && node.props.href.endsWith('/search'))],
    ['Markdown 外链', markdown, () => renderMarkdownLink('https://example.com/markdown')],
    ['about GPL', about, () => nodes(about.tree).find((node) => node.type === 'a')],
  ]
  for (const [name, view, link] of surfaces) {
    const anchor = link()
    check(name + ' 保留可复制 href', /^https:\/\//.test(anchor.props.href))
    check(name + ' 保留 target', anchor.props.target === '_blank')
    check(name + ' 保留 rel', anchor.props.rel === 'noreferrer')
    calls.length = 0
    const click = event(anchor.props.href)
    anchor.props.onClick(click)
    await settle()
    check(name + ' 主键阻止 WebView 默认导航', click.prevented)
    check(name + ' 主键单次 opener', calls.length === 1 && calls[0][0] === 'opener' && calls[0][1] === anchor.props.href)
    for (const extra of [{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }]) {
      calls.length = 0
      const modified = event(anchor.props.href, extra)
      anchor.props.onClick(modified)
      await settle()
      check(name + ' 保留原生点击 ' + JSON.stringify(extra), !modified.prevented && calls.length === 0)
    }
    failOpen = true
    const failuresBefore = copied.length
    link().props.onClick(event(anchor.props.href))
    await settle()
    view.render()
    if (name === 'Markdown 外链') {
      check(name + ' 失败尝试复制原链接', copied.length === failuresBefore + 1 && copied.at(-1) === anchor.props.href)
      navigator.clipboard.writeText = async () => { throw new Error('clipboard blocked') }
      link().props.onClick(event(anchor.props.href))
      await settle()
      check(name + ' 复制失败可继续渲染', view.render() != null)
    } else {
      check(name + ' 失败就近 role=alert', nodes(view.tree).some((node) => node.props.role === 'alert' &&
        node.props.children.includes('系统浏览器')))
    }
    failOpen = false
    link().props.onClick(event(anchor.props.href))
    await settle()
    view.render()
    if (name !== 'Markdown 外链') check(name + ' 重试清理旧错误', !nodes(view.tree).some((node) => node.props.role === 'alert'))
    delete browser.__TAURI_INTERNALS__
    calls.length = 0
    link().props.onClick(event(anchor.props.href))
    await settle()
    check(name + ' dev 浏览器回落', calls.length === 1 && calls[0][0] === 'browser')
    browser.__TAURI_INTERNALS__ = {}
  }
  for (const href of ['#section', '/relative', undefined]) {
    calls.length = 0
    const click = event(href)
    renderMarkdownLink(href).props.onClick(click)
    await settle()
    check('Markdown 非外链不接管 ' + href, !click.prevented && calls.length === 0)
  }
  for (const [name, source] of [['audio', audioSource], ['markdown', markdownSource], ['about', aboutSource]]) {
    check(name + ' 经统一入口且组件不 import plugin', source.includes("from '@/lib/external-link'") && !source.includes('@tauri-apps/plugin-opener'))
  }
  const rust = fs.readFileSync(new URL('../../src-tauri/src/main.rs', import.meta.url), 'utf8')
  check('opener 注册在 setup 之前', rust.indexOf('.plugin(tauri_plugin_opener::init())') > 0 &&
    rust.indexOf('.plugin(tauri_plugin_opener::init())') < rust.indexOf('.setup('))
  const capability = JSON.parse(fs.readFileSync(new URL('../../src-tauri/capabilities/default.json', import.meta.url), 'utf8'))
  check('opener:default 在权限集', capability.permissions.includes('opener:default'))
} catch (error) {
  check('smoke 无未处理异常：' + String(error?.stack ?? error), false)
} finally {
  if (originalWindow) Object.defineProperty(globalThis, 'window', originalWindow)
  else delete globalThis.window
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
  else delete globalThis.navigator
}
const passed = checks.filter(Boolean).length
console.log(`[smoke-external-link] 断言 ${checks.length} 条，通过 ${passed} 条，失败 ${checks.length - passed} 条`)
process.exitCode = passed === checks.length ? 0 : 1