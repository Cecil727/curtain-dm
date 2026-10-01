import { Users } from 'lucide-react'

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { MODULE_NPC_EMPTY_TEXT } from '@/stores/prepare-core'

/**
 * 右上区块「模组 NPC 库」（D6R3 实装）。
 *
 * 本轮只做空态占位：⛔ 不实装四个动作（对话测试 / 查看归档会话 / 编辑人物 / 删除人物），
 * ⛔ 不造假数据；装配完成的模组 NPC 由 D6R3 落进这里。
 */
export function ModuleNpcSection() {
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
        <p className="text-muted-foreground text-sm">{MODULE_NPC_EMPTY_TEXT}</p>
      </CardContent>
    </Card>
  )
}