import { useState } from 'react'
import { Sparkles } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { usePrepareStore } from '@/stores/prepare'
import { PARSE_GUIDE_TEXT, PARSE_PLACEHOLDER_TEXT, canStartCandidateParse } from '@/stores/prepare-core'

/**
 * 左下区块「候选解析区」（两态；解析向导 = D5R3，本轮不画四步条）。
 *
 * - 无已上传模组：按钮禁用 + 上传引导；
 * - 有模组：按钮可用，点击**只做就地提示**（⛔ 不发起任何请求、⛔ 不假装载）。
 */
export function CandidateParseSection({
  disabled,
  profileMissing,
}: {
  disabled: boolean
  profileMissing: boolean
}) {
  const files = usePrepareStore((state) => state.files)
  const [hint, setHint] = useState(false)

  const ready = !disabled && canStartCandidateParse(files.length)

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Sparkles className="size-4" aria-hidden="true" />
          候选解析区
        </CardTitle>
        <CardDescription>
          解析前：上传模组后点「开始解析候选人格」进入四步向导（确认出场人格 → 生成记忆点 →
          确认记忆点 → 完成）。已解析完毕的候选人格（含置顶的 0 号上帝视角人格）随 D5R3 进入本区。
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <p className="text-muted-foreground text-sm">
          {ready
            ? `当前档案已有 ${String(files.length)} 个模组文件，可以开始解析候选人格。`
            : profileMissing
              ? '尚未选择模组档案，请先在左上角选择或创建档案。'
              : PARSE_GUIDE_TEXT}
        </p>
        <div>
          <Button type="button" disabled={!ready} onClick={() => setHint(true)}>
            <Sparkles />
            开始解析候选人格
          </Button>
        </div>
        {hint ? (
          <p
            role="status"
            className="border-border bg-muted/30 text-muted-foreground rounded-lg border px-3 py-2 text-sm"
          >
            {PARSE_PLACEHOLDER_TEXT}
          </p>
        ) : null}
      </CardContent>
    </Card>
  )
}