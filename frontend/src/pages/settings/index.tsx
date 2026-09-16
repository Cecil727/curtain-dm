import { PageScaffold } from '@/components/layout/page-scaffold'

/** 实装轮次（占位口径）：归档策略 UI 接线在 Day 2（后端 archivePolicy 契约已于 D2-R1 就绪）。 */
const IMPLEMENT_DAY = 'Day 2'

/**
 * 设置页：归档策略 / ASR / 数据目录（PRD 7.4）。
 *
 * ⚠️ API 管理（LLM 端点 / Key / 模型 + 测试连接）不在本页——PRD v2.4 定案归
 * **仓库管理页**（7.3），随 vault 页 Day 3 实装；原 R4 的 LLM Key 占位区已按
 * 塞西尔 2026-09-17 拍板移除。
 */
export default function SettingsPage() {
  return (
    <PageScaffold
      title="设置"
      description="全局配置：NPC 会话归档策略、ASR 模型与麦克风来源、数据目录。"
      placeholder={`本模块将在 ${IMPLEMENT_DAY} 实装`}
    >
      <ul className="text-muted-foreground list-disc space-y-1 pl-5">
        <li>「一键 NPC 会话归档」策略单选：自动归档 / 询问我 / 不归档（全局唯一生效）</li>
        <li>ASR（faster-whisper small）与麦克风全局单开策略</li>
        <li>数据目录</li>
        <li>API 管理（LLM 接入 / 测试连接）请前往仓库管理页（Day 3 实装）</li>
      </ul>
    </PageScaffold>
  )
}
