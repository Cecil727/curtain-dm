import { useState } from 'react'
import { isTauri } from '@tauri-apps/api/core'
import { emitTo } from '@tauri-apps/api/event'
import { useLocation, useNavigate } from 'react-router'

import type { LlmSetupIssue } from '@/api/client'
import { ModalShell } from '@/components/profile/profile-dialogs'
import { Button } from '@/components/ui/button'
import { isPlainLinkClick, openExternalUrl } from '@/lib/external-link'
import { OPEN_API_SETUP_EVENT, VAULT_API_SETUP_PATH } from '@/routes'

const DEEPSEEK_DOCS_URL = 'https://api-docs.deepseek.com/zh-cn/'

export function DeepSeekDocsLink() {
  const [failed, setFailed] = useState(false)

  return (
    <>
      <a
        href={DEEPSEEK_DOCS_URL}
        target="_blank"
        rel="noreferrer"
        className="text-primary font-medium underline underline-offset-4"
        onClick={(event) => {
          if (!isPlainLinkClick(event)) return
          event.preventDefault()
          setFailed(false)
          void openExternalUrl(DEEPSEEK_DOCS_URL).catch(() => setFailed(true))
        }}
      >
        DeepSeek 官方教程
      </a>
      {failed && <span role="status">（打开失败，可右键复制链接。）</span>}
    </>
  )
}

const setupMessages: Record<LlmSetupIssue, string> = {
  LLM_NOT_CONFIGURED: '当前工具所用的 API 尚未配置 Key。请前往 API 管理完成配置。',
  LLM_INVALID_KEY: '当前工具所用的 API Key 无效或已失效，请检查并更新。',
  LLM_INSUFFICIENT_BALANCE: '当前 API 的余额或额度不足，请检查服务商账户或更换 Key。',
}

export function ApiSetupGuide({ onClose, issue }: { onClose: () => void; issue?: LlmSetupIssue | null }) {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const [navigationFailed, setNavigationFailed] = useState(false)
  const openSettings = async () => {
    if (pathname === '/npc-window' && isTauri()) {
      try {
        await emitTo({ kind: 'Window', label: 'main' }, OPEN_API_SETUP_EVENT)
        onClose()
      } catch {
        setNavigationFailed(true)
      }
    } else {
      onClose()
      void navigate(VAULT_API_SETUP_PATH)
    }
  }

  return (
    <ModalShell
      open
      title="配置 API"
      description={issue ? setupMessages[issue] : '当前尚未配置 API Key。配置后即可使用总控台、模组解析和 NPC 对话。'}
      onClose={onClose}
    >
      <p className="text-muted-foreground text-sm leading-6">
        首次使用推荐参考 <DeepSeekDocsLink />，申请 API Key 后，在「仓库管理 → API 管理」粘贴并保存。
      </p>
      {navigationFailed && <p className="text-destructive mt-2 text-sm" role="alert">请在主窗口打开「仓库管理 → API 管理」。</p>}
      <div className="mt-5 flex justify-end gap-2">
        <Button type="button" variant="outline" onClick={onClose}>稍后配置</Button>
        <Button
          type="button"
          autoFocus
          onClick={() => void openSettings()}
        >
          前往配置
        </Button>
      </div>
    </ModalShell>
  )
}
