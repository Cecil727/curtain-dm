import { KeyRound } from 'lucide-react'

import { PageScaffold } from '@/components/layout/page-scaffold'
import { Button } from '@/components/ui/button'
import { useSettingsStore } from '@/stores/settings'

/** 实装轮次（占位口径）：LLM Key 接线在 Day 2。 */
const IMPLEMENT_DAY = 'Day 2'

/**
 * 占位输入框样式（与 shadcn Button 的尺寸/圆角口径一致）。
 * Day 2 若引入 shadcn `input` 组件，则整体替换本常量。
 */
const INPUT_CLASS =
  'border-input placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 h-8 w-full rounded-lg border bg-transparent px-2.5 text-sm outline-none disabled:pointer-events-none disabled:opacity-50'

/** 设置页：LLM / ASR / 路径配置。 */
export default function SettingsPage() {
  // 只读消费 settings store 的占位形状（本轮输入框 disabled，不产生任何真实逻辑）
  const llmKeyDraft = useSettingsStore((state) => state.llmKeyDraft)

  return (
    <PageScaffold
      title="设置"
      description="全局配置：LLM 接入（端点 / Key / 模型）、ASR 模型与麦克风来源、数据目录与归档策略。"
      placeholder={`本模块将在 ${IMPLEMENT_DAY} 实装`}
    >
      <ul className="text-muted-foreground list-disc space-y-1 pl-5">
        <li>LLM 接入配置与「测试连接」探活（见下方区块）</li>
        <li>ASR（faster-whisper small）与麦克风全局单开策略</li>
        <li>数据目录 / 归档策略</li>
      </ul>

      <section className="border-border flex flex-col gap-3 rounded-lg border border-dashed p-4">
        <header className="flex items-center gap-2">
          <KeyRound className="size-4" aria-hidden="true" />
          <h2 className="font-heading text-sm font-medium">LLM API Key 配置</h2>
        </header>
        <p className="text-muted-foreground text-xs">
          Day 2 接线：输入写 store 草稿 → 「测试连接」调后端探活接口（LLMClient probe）→ Key
          由后端落盘。前端不留存明文、不直连任何外部 API（架构红线 #4）。
        </p>

        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium" htmlFor="llm-api-key">
            API Key
          </label>
          <input
            id="llm-api-key"
            type="password"
            value={llmKeyDraft}
            readOnly
            disabled
            autoComplete="off"
            placeholder="sk-…（Day 2 启用）"
            className={INPUT_CLASS}
          />
        </div>

        <div className="flex flex-col gap-1">
          <label className="text-xs font-medium" htmlFor="llm-base-url">
            端点基址
          </label>
          <input
            id="llm-base-url"
            type="text"
            disabled
            autoComplete="off"
            placeholder="https://api.deepseek.com（Day 2 启用）"
            className={INPUT_CLASS}
          />
        </div>

        <div className="flex items-center gap-2">
          <Button variant="outline" size="sm" disabled>
            测试连接
          </Button>
          <span className="text-muted-foreground text-xs">占位态：Day 2 接后端 probe 后启用</span>
        </div>
      </section>
    </PageScaffold>
  )
}
