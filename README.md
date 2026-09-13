# 帷幕 Curtain (`curtain-dm`)

线下 TRPG（DND）主持人（DM）AI 辅助桌面工具。

**核心闭环**：原模组投喂 → AI 自动解析（全量向量知识库 + NPC 人格候选）→ NPC 装配 → DM 在驾驶舱使用全套（AI 总控台 / 资源字典 / NPC 控制台 / 战斗辅助 / 音频检索）。

**本地优先**：除「音频次级联网兜底」（用户主动触发）外，全部功能离线 100% 可用。用户自配 LLM API Key（仅存后端）；本地 RAG（bge-small-zh + sqlite-vec）；本地 ASR（faster-whisper）。

> **状态**：Phase 0（仓库骨架，2026-09-10）。私有开发中，Phase 3 开源发布时转 public。

## 技术栈

| 层 | 选型 |
|---|---|
| 桌面壳 | Tauri 2（Rust 壳仅样板代码，禁止业务逻辑） |
| 前端 | React 19 + TypeScript + Vite + shadcn/ui + Tailwind CSS 4 + Zustand + React Router 7 |
| 后端 | Python 3.12 + FastAPI + uvicorn（PyInstaller onedir → Tauri sidecar @ 127.0.0.1:8756） |
| 数据/推理 | sqlite-vec · fastembed（ONNX Runtime，禁 PyTorch）· faster-whisper |
| 工具链 | uv（Python）· pnpm（前端）· rsproxy/清华镜像 |

## 仓库结构

```
src-tauri/     # Rust 壳（sidecar 生命周期 + 窗口，样板）
frontend/      # React + TS 前端（页面与后端模块一一对应）
backend/       # FastAPI 后端（api/modules/ 六模块插件式 + core/ 公共服务）
resources/     # 随 release 分发的数据（GPL 语料 / 曲库 / ASR 模型，不进 exe）
scripts/       # 一键构建等脚本
docs/          # 架构文档（Codex 开发主文档）
```

详见 [`docs/architecture-v1.0.md`](docs/architecture-v1.0.md)（**架构唯一权威**：任何架构级变更先改此文档再改代码）。

## 开发工作流

- vibe coding：Codex CLI（deepseek-v4-pro = 脚手架/外围；kimi-k3 = 核心/复杂逻辑），每次会话喂 `docs/architecture-v1.0.md` + PRD 对应章节。
- 提交粒度：一个功能点一个 commit，message 引用 PRD 功能编号（如 `feat(F-02-4): ...`）。
- 第三方依赖准入：先 check 许可证（宽松系可并入保留署名；GPL 仅入语料隔离区；闭源/不明禁止）。

## 本地开发

前置：Node 24+ / pnpm 11+ / uv 0.11+（Python 3.12 由 uv 管理）。Windows PowerShell 示例。

### 后端（backend/，FastAPI @ 127.0.0.1:8756）

```powershell
cd backend
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8756

# 另开终端自检
Invoke-RestMethod http://127.0.0.1:8756/api/health
# => {"status":"ok","service":"curtain-backend","version":"0.1.0"}
```

依赖走清华 PyPI 镜像（`backend/pyproject.toml` 的 `[[tool.uv.index]]` 工程级配置）。

### 前端（frontend/，Vite dev @ http://localhost:5173）

```powershell
cd frontend
pnpm install
pnpm dev      # /api 由 vite.config.ts 代理到 127.0.0.1:8756
pnpm build    # tsc -b + vite build
```

前端只连本地后端（架构文档红线 #4），npm 源走项目级 `.npmrc`（npmmirror）。

## 许可证

- **代码**：AGPL-3.0（见 [LICENSE](LICENSE)）
- **《5E不全书》语料**（加工后随 release 分发）：GPL-3.0，文件级隔离于 `resources/corpus-gpl/`，附许可证文本与来源声明；本项目为其分发者，履行 GPL 义务
- **预建曲库**：237 张卡片元数据（曲目指向 B 站等外部免费音源，程序不内嵌、不分发音频文件本体）
- 第三方依赖署名：[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
