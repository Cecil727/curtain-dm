import type { ReactNode } from 'react'

import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { useBackendStore } from '@/stores/backend'
import { BACKEND_PHASE_LABEL, selectBackendPhase } from '@/stores/backend-core'

/** 页面骨架 props。 */
export interface PageScaffoldProps {
  /** 页面标题（中文 UI 文案）。 */
  title: string
  /** 一句话定位说明。 */
  description: string
  /** 占位区标题（常规页 = 「本模块将在 Day N 实装」；404 等特殊页自定义）。 */
  placeholder: string
  /** 占位区内容：本模块的规划要点。 */
  children?: ReactNode
}

/**
 * 页面最小骨架：页面标题 + 一句话定位 + 占位区（卡片风格与顶栏、按钮一致）。
 *
 * 骨架里读 store 三态（**只读，绝不轮询**）：R4 起每个首屏页都可能早于后端就绪，
 * 页面一律消费全局 store 三态渲染——这是 R2/R3 竞态不回归的关键约定。
 */
export function PageScaffold({ title, description, placeholder, children }: PageScaffoldProps) {
  const snapshot = useBackendStore((state) => state.snapshot)
  const phase = selectBackendPhase(snapshot)

  return (
    <section className="mx-auto flex w-full max-w-4xl flex-col gap-4">
      <header className="flex flex-col gap-1">
        <h1 className="font-heading text-xl font-semibold">{title}</h1>
        <p className="text-muted-foreground text-sm">{description}</p>
      </header>

      <Card>
        <CardHeader>
          <CardTitle>{placeholder}</CardTitle>
          <CardDescription>本轮只立路由、布局与全局状态骨架，功能逻辑按排期逐轮填入。</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3 text-sm">{children}</CardContent>
        <CardFooter className="text-muted-foreground justify-between gap-2 text-xs">
          <span>全局后端状态：{BACKEND_PHASE_LABEL[phase]}</span>
          <span>本页只消费 store 三态，不自行轮询</span>
        </CardFooter>
      </Card>
    </section>
  )
}
