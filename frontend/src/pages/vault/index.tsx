import { PageScaffold } from '@/components/layout/page-scaffold'

/** 实装轮次（占位口径，随柴郡排期更新；排期 v1.1：Day 4 R4）。 */
const IMPLEMENT_DAY = 'Day 4'

/** 仓库管理页：知识库 / 曲库 / 语料管理。 */
export default function VaultPage() {
  return (
    <PageScaffold
      title="仓库管理"
      description="资源仓库：全局知识库只读信息、检索调试、曲库卡片维护、预设 NPC 库与 API 配置检查。"
      placeholder={`本模块将在 ${IMPLEMENT_DAY} 实装`}
    >
      <ul className="text-muted-foreground list-disc space-y-1 pl-5">
        <li>全局知识库：只读展示版本号 / 条目数 / 构建时间 / 来源声明（随包内置，无上传替换入口）</li>
        <li>检索调试区：查询全局库并查看命中条目</li>
        <li>曲库卡片（237 张）与打标向量化任务</li>
        <li>预设 NPC 库、API 配置与探活入口</li>
      </ul>
    </PageScaffold>
  )
}
