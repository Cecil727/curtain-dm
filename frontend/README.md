# frontend/ — React 前端（TypeScript）

技术栈：React 19 + TS 5 + Vite + shadcn/ui + Tailwind CSS 4 + Zustand + React Router 7（路由级懒加载）。包管理 pnpm。

## 结构约定（脚手架生成时遵循）

```
src/
├─ api/          # schema.d.ts（openapi-typescript 生成物，提交进仓库，禁止手改）
│                # + fetch/SSE 封装客户端（基址 http://127.0.0.1:8756）
├─ pages/        # 备团 / 开团(总控台) / NPC / 战斗 / 音频 / 仓库管理 / 设置
│                # 与 PRD 7.x 页面结构一一对应；与后端 api/modules 模块对应
├─ components/   # shadcn/ui 组件（代码在仓库内，自由修改）+ 业务组件
├─ stores/       # Zustand（按模块拆分）
└─ main.tsx
```

## 红线
- 禁止直连任何外部 API（LLM/embedding/联网兜底全部走后端，架构文档 §一 红线 #4）
- API Key 不落前端
- 开发期 Vite dev server 代理 `/api` → `127.0.0.1:8756`

## 本地开发（Day 1 R1 已落地）

```powershell
cd frontend
pnpm install
pnpm dev      # http://localhost:5173
pnpm build    # tsc -b + vite build
```

- 栈：React 19 + TypeScript + Vite（react-ts 模板）+ Tailwind CSS 4（`@tailwindcss/vite` 插件，无 postcss 老配置）+ shadcn/ui（`components.json`，baseColor neutral）。
- npm 源走项目级 `.npmrc`（npmmirror），未动全局配置。
- 首页 `src/App.tsx`：加载时 `fetch('/api/health')`，把响应 JSON 原文渲染到 shadcn Card 中，并用 Button 提供重试。
