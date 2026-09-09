# scripts/ — 构建与工具脚本

规划（Codex 脚手架阶段生成）：
- `build.ps1` — 一键构建：`uv sync` → PyInstaller onedir → 复制到 `src-tauri/binaries/`（target-triple 命名）→ `pnpm build` → `tauri build` → MSI/NSIS
- `gen-api-types.ps1` — 后端导出 OpenAPI schema → openapi-typescript 再生成 `frontend/src/api/schema.d.ts`
- `corpus/` — 不全书语料加工管线入口（解压→转码→清洗→切块→向量化→建索引）
- `audio-lib/` — 曲库卡片导入 + 打标向量化（音频模块开发期）

约定：Windows PowerShell 7 优先；涉及中文的文件读写一律 Python 内部 `encoding="utf-8"` 落盘（PowerShell 管道会破坏中文，见塞西尔侧 TOOLS.md 教训）。
