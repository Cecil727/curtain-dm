import { Link } from 'react-router'

import { PageScaffold } from '@/components/layout/page-scaffold'
import { Button } from '@/components/ui/button'
import { HOME_PATH } from '@/routes'

/** 404 兜底页：任何未匹配的地址都落到这里（HashRouter 下深路径刷新同样命中）。 */
export default function NotFoundPage() {
  return (
    <PageScaffold
      title="页面不存在"
      description="该地址不在《帷幕》的路由表内——可能是链接过期，或者路径输错了。"
      placeholder="404 兜底页（无对应模块）"
    >
      <p className="text-muted-foreground">用下方按钮回到开团页，或从左侧导航切换模块。</p>
      <div>
        <Button asChild variant="outline" size="sm">
          <Link to={HOME_PATH}>返回开团页</Link>
        </Button>
      </div>
    </PageScaffold>
  )
}
