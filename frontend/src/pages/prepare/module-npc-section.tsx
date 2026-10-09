import { Users } from 'lucide-react'

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { usePrepareStore } from '@/stores/prepare'
import { MODULE_NPC_EMPTY_TEXT } from '@/stores/prepare-core'

/**
 * 右上区块「模组 NPC 库」（D6R3 实装）。
 *
 * D6R2 只读展示 roster；四个动作由 D6R3 接线。
 */
export function ModuleNpcSection() {
  const roster = usePrepareStore((state) => state.npcRoster)
  const phase = usePrepareStore((state) => state.npcRosterPhase)
  const error = usePrepareStore((state) => state.npcRosterError)
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Users className="size-4" aria-hidden="true" />
          模组 NPC 库
        </CardTitle>
        <CardDescription>
          装配完成的模组 NPC 集中处；逐卡四个动作（对话测试 / 查看归档会话 / 编辑人物 /
          删除人物）随 D6R3 实装。解析前为空。
        </CardDescription>
      </CardHeader>
      <CardContent>
        {phase === 'loading' ? <p className="text-muted-foreground text-sm">正在读取模组 NPC 库</p> : null}
        {error ? <p role="alert" className="text-destructive text-sm">{error}</p> : null}
        {roster && roster.items.length > 0 ? <ul className="space-y-3">
          {roster.items.map((item) => <li key={item.npcId} className="rounded-lg border px-3 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">{item.name}</span>
              <span className="rounded-full border px-2 py-0.5 text-xs">{item.origin === 'generated' ? '模组生成' : '预设代入'}</span>
            </div>
            <p className="text-muted-foreground mt-2 text-xs">记忆点 {String(item.points.length)} 条 · 装配时间：
              <time dateTime={item.assembledAt}>{new Date(item.assembledAt).toLocaleString('zh-CN')}</time>
            </p>
            <p className="text-muted-foreground mt-2 text-xs">对话测试 / 查看归档会话 / 编辑人物 / 删除人物将在 D6R3 实装。</p>
          </li>)}
        </ul> : <p className="text-muted-foreground text-sm">{MODULE_NPC_EMPTY_TEXT}</p>}
      </CardContent>
    </Card>
  )
}