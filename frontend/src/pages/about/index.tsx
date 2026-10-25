import { useState } from 'react'
import { Link } from 'react-router'
import { isPlainLinkClick, openExternalUrl } from '@/lib/external-link'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'

const APPLICATION_VERSION = '0.1.0'

/** F-02-6 静态来源声明；随应用提供，不依赖后端连接。 */
export default function AboutPage() {
  const [linkError, setLinkError] = useState<string | null>(null)
  return (
    <section aria-labelledby="about-title" className="mx-auto flex w-full max-w-4xl flex-col gap-4">
      <header className="flex flex-col gap-2">
        <h1 id="about-title" className="font-heading text-xl font-semibold">关于/数据来源</h1>
        <p className="text-muted-foreground text-sm">帷幕 Curtain · 应用版本 {APPLICATION_VERSION}</p>
      </header>
      <Card>
        <CardHeader><CardTitle>规则知识库来源</CardTitle></CardHeader>
        <CardContent className="flex flex-col gap-3 text-sm">
          <p>规则知识库来源（开源项目《5E不全书》，GPL-3.0，https://github.com/DND5eChm/DND5e_chm，随包内置默认展示）</p>
          <a href="https://github.com/DND5eChm/DND5e_chm" target="_blank" rel="noreferrer" className="text-primary underline"
            onClick={(event) => {
              if (!isPlainLinkClick(event)) return
              event.preventDefault()
              setLinkError(null)
              void openExternalUrl(event.currentTarget.href).catch(() => {
                setLinkError('无法打开系统浏览器，请复制源仓库链接后手动打开。')
              })
            }}>访问《5E不全书》源仓库与原文</a>
          {linkError ? <p role="alert" className="text-destructive">{linkError}</p> : null}
          <p className="text-muted-foreground">需要完整原文时，请前往源仓库获取。</p>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>社区角色设定</CardTitle></CardHeader>
        <CardContent className="text-sm">
          <p>预设人格之社区二创角色设定：真言社组织贡献（中文社区二创，非威世智官设）</p>
        </CardContent>
      </Card>
      <p className="text-muted-foreground text-sm">
        知识库版本号、条目数、构建时间与来源声明，请查看
        <Link to="/vault" className="text-primary underline">仓库管理页的知识库信息区</Link>。
      </p>
      <Link to="/settings" className="text-primary text-sm underline">返回设置</Link>
    </section>
  )
}
