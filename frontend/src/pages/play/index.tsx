import { PageScaffold } from '@/components/layout/page-scaffold'

/**
 * 实装轮次（占位口径）：开团在 Day 1 只立骨架，
 * 具体轮次以柴郡排期为准，届时应同步本常量与文案。
 */
const IMPLEMENT_DAY = 'Day 7'

/** 开团页：跑团进行中主控台。 */
export default function PlayPage() {
  return (
    <PageScaffold
      title="开团"
      description="跑团进行中主控台：面对玩家的实时界面，承担叙事推进、NPC 调度、战斗与音频操作。"
      placeholder={`本模块将在 ${IMPLEMENT_DAY} 实装`}
    >
      <ul className="text-muted-foreground list-disc space-y-1 pl-5">
        <li>总控台对话区（LLM 流式输出，SSE 消费）</li>
        <li>NPC 控制台切换与记忆点检索入口</li>
        <li>战斗辅助、音频检索的现场操作面板</li>
      </ul>
    </PageScaffold>
  )
}
