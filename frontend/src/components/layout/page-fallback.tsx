import { LoaderCircle } from 'lucide-react'

/**
 * 路由懒加载的**统一占位组件**（App.tsx 里所有页面的 Suspense fallback 都用它）。
 *
 * 只做「正在加载」反馈：不抢占布局、不引入额外依赖、不碰后端状态
 * （后端就绪与否由顶栏徽标独立呈现，与页面 chunk 加载是两件事）。
 */
export function PageFallback() {
  return (
    <div
      role="status"
      aria-live="polite"
      className="text-muted-foreground flex items-center gap-2 py-10 text-sm"
    >
      <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
      正在加载页面…
    </div>
  )
}
