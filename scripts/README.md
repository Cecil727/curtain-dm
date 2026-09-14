# scripts/ — 构建与工具脚本

已落地：
- `build.ps1` — 一键构建：`uv sync` → PyInstaller onedir → 复制到 `src-tauri/binaries/`（target-triple 命名）→ `pnpm build` → `tauri build` → MSI/NSIS（R2 初版，完整版 Day 10 收口）
- `gen-api.ps1` — 接口契约流水线（R3 落地，规划名曾为 gen-api-types.ps1）：后端导出 OpenAPI schema → openapi-typescript 生成 `frontend/src/api/schema.d.ts`（生成物入库、禁手改）
- `dev.ps1` — dev 一键启动（必须从仓库根跑 tauri CLI，monorepo 目录发现限制）
- `smoke-sse.mjs` / `smoke-health-poll.mjs` — SSE 封装与 health 轮询冒烟脚本（需 Node 24 + `--experimental-eventsource`，详见 docs/test-checklist.md）

规划：
- `corpus/` — 不全书语料加工管线入口（解压→转码→清洗→切块→向量化→建索引）
- `audio-lib/` — 曲库卡片导入 + 打标向量化（音频模块开发期）

约定：Windows PowerShell 7 优先；涉及中文的文件读写一律 Python 内部 `encoding="utf-8"` 落盘（PowerShell 管道会破坏中文，见塞西尔侧 TOOLS.md 教训）。
