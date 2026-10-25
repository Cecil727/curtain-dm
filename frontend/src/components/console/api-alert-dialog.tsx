import { AlertTriangle } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { ModalShell } from '@/components/profile/profile-dialogs'
import { useConsoleStore } from '@/stores/console'

/** API 未配置 / 不可达红色告警（PRD #30 定案；只显式关闭）。 */
export function ApiAlertDialog() {
  const open = useConsoleStore((state) => state.alertOpen)
  const message = useConsoleStore((state) => state.alertMessage)
  const dismiss = useConsoleStore((state) => state.dismissAlert)

  return (
    <ModalShell
      open={open}
      title="API 配置不可用"
      description="总控台暂时无法调用模型。"
      onClose={dismiss}
      danger
    >
      <div role="alert" className="border-destructive/40 bg-destructive/10 text-destructive flex gap-2 rounded-lg border p-3 text-sm">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <span>{message}</span>
      </div>
      <div className="mt-4 flex justify-end">
        <Button type="button" variant="destructive" onClick={dismiss}>
          知道了
        </Button>
      </div>
    </ModalShell>
  )
}