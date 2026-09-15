import { PageScaffold } from '@/components/layout/page-scaffold'

/** 实装轮次（占位口径，随柴郡排期更新）。 */
const IMPLEMENT_DAY = 'Day 5'

/** 备团页：团前准备（剧本 / 素材装配）。 */
export default function PreparePage() {
  return (
    <PageScaffold
      title="备团"
      description="团前准备：模组剧本与素材装配——投喂模组文件、建知识库、准备预设 NPC 与战斗配置。"
      placeholder={`本模块将在 ${IMPLEMENT_DAY} 实装`}
    >
      <ul className="text-muted-foreground list-disc space-y-1 pl-5">
        <li>模组文件投喂与向量化任务（统一长任务模型 + SSE 进度）</li>
        <li>模组档案与会话管理（按档案隔离的知识库）</li>
        <li>预设 NPC 库、战斗配置的团前准备</li>
      </ul>
    </PageScaffold>
  )
}
