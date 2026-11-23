# 帷幕 Curtain (`curtain-dm`)

线下 TRPG（DND）主持人（DM）AI 辅助桌面工具。

**核心流程**：创建模组档案 → 上传模组并提取 NPC 候选 → 装配 NPC → 开团时使用总控台、NPC 对话与配乐检索。

**本地优先**：知识检索与语音识别在本地运行。AI 生成需要用户配置的 LLM API 与网络连接，API Key 由本机后端保存。曲库提供外部播放链接。

Windows x64 已发布 `v0.1.0` 简体中文安装包，下载需要私有仓库访问权限。下文的开发版改动随 `main` 更新，已发布安装包对应 `v0.1.0` 标签。 [查看 GitHub Release](https://github.com/Cecil727/curtain-dm/releases/tag/v0.1.0)

## 给使用者

运行 Release 中的 `Curtain-v0.1.0-2026-11-21-Windows-x64-zh-CN-r2-setup.exe`，按向导选择安装位置。启动后创建模组档案，在「仓库管理」配置模型 API，再到「备团」上传模组和装配 NPC。「开团」提供总控台、NPC 控制台和配乐检索。

NPC 对话支持常态、预言和通神三种模式。总控台的语音转写先填入输入框，编辑后可发送。NPC 对话的转写完成后直接发送。同一时刻仅一个窗口收音。

「设置」可切换西欧古典风和简洁现代风，默认西欧古典风。战斗辅助仍为预留功能。

安装版的本地数据位于 `%LOCALAPPDATA%\Curtain\data\`，其中 `config.json` 存放应用配置。开发版默认使用 `backend/.userdata/`。

### `main` 开发版改动（2026-11-24）

- Windows 关窗默认收至系统托盘。左键恢复窗口，右键可创建档案、打开最近五个档案或退出。「设置」可改为关窗直接退出。
- 备团投喂在文件边界取消，保留已入库的文件并显示待处理数量。后端重启后可从备团页继续投喂。
- 候选提取分批覆盖全模组并合并有原文依据的别名。候选和记忆点显示原文及文件页段，普通 NPC 使用各自的证据与定稿记忆点。

### `main` 开发版改动（2026-11-22）

- 「备团 → 模组 NPC 库 → 对话测试」和「开团 → NPC 控制台」分别保存、读取和注入同一 NPC 的会话历史与归档。已有会话在开团侧，记忆点编辑入口在备团测试窗口。
- NPC 对话的每条已完成回复可复制，最新一条可刷新。刷新成功会替换原回答，失败或停止时会保留原回答。对话输入按 `Enter` 发送，按 `Shift+Enter` 换行。
- 修复安装环境下两种风格的预设肖像加载问题。备团候选解析区使用高对比度预设下拉，预设列表隐藏「经典种族」分组。
- 首次运行默认关闭记忆点功能，NPC 会话默认不归档，肖像采用官方风格。总控台默认显示思维链和知识库依据，NPC 对话默认隐藏，两页可在「设置」分别开关。总控台回复长度上限默认为 12,288 tokens。
- 「开团 → 配乐快速检索」对补充风格直接进行本地关键词与向量检索，并优先显示同类曲目。需要更多结果时，可点击「去 B 站联网补搜」。

**数据来源**：应用「设置 → 关于/数据来源」（#/about）随包提供《5E不全书》GPL-3.0 来源声明与源仓库链接，以及真言社组织贡献、中文社区二创、非威世智官设声明。知识库版本、条目数与构建时间位于「仓库管理」知识库信息区；完整原文请访问源仓库。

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

- 按功能组织提交。有对应 PRD 编号时，在提交信息中标明，例如 `feat(F-02-4): ...`。
- 引入依赖前核对许可证。宽松许可证依赖保留署名，GPL 语料单独存放并附许可证与来源声明。项目依赖须具有明确的开源许可证。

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

## 构建（`scripts/build.ps1`）

一键构建链路（架构文档 §五）：`uv sync` → PyInstaller **onedir** 打包 sidecar → 产物按 Windows target-triple 复制进 `src-tauri/binaries/` → `pnpm build` → `tauri build`（MSI/NSIS）。

```powershell
pwsh -File scripts/build.ps1 -DryRun   # 只打印计划，不执行构建（自检用）
pwsh -File scripts/build.ps1           # 执行仓内构建流程
```

- sidecar 产物命名：`src-tauri/binaries/curtain-backend-x86_64-pc-windows-msvc.exe`（Tauri externalBin 命名要求；打包时去掉 target-triple 后缀，运行时为 `curtain-backend.exe`）。
- 构建可独立运行的安装包时，Tauri 打包配置还需带上 PyInstaller 生成的 `_internal/` 运行库和随包 `resources/`。发布前应在解包目录验证 sidecar 能独立启动。
- `externalBin` 的声明放在 `src-tauri/tauri.prod.conf.json`，由构建脚本用 `tauri build --config` 叠加；基础 `tauri.conf.json` 不带它，保证全新克隆下 `cargo check` / `tauri dev` 不依赖 PyInstaller 产物。
- PyInstaller 仅构建期工具（许可 GPL-2.0-with-exception），由脚本以 `uv run --with pyinstaller` 临时拉起，不并入项目依赖树。

### 桌面壳开发（`src-tauri/`，Tauri 2）

```powershell
pnpm --dir frontend install
pwsh -File scripts/dev.ps1        # tauri dev：Vite + Rust 壳（壳自动拉起 Python sidecar，无需手工起后端）
```

- ⚠️ **tauri CLI 必须从仓库根运行**：monorepo 布局下 `src-tauri/` 与 `frontend/` 平级，而 Tauri CLI 只从当前目录的子目录扫描 `tauri.conf.json`——在 `frontend/` 里跑 `pnpm tauri dev` 会 panic，`--config` 参数也无法绕过目录发现（L1 验收实测，2026-09-14）。统一走 `scripts/dev.ps1` / `scripts/build.ps1`。

- 桌面壳先探测 `127.0.0.1:8756`。端口空闲时拉起 sidecar，已有后端的版本、构建和目录身份一致时复用，发现冲突时提示原因。
- 无监听者时还会实际检查端口能否绑定，识别 Windows 保留端口导致的 `10013`。诊断与单端口持久防护见 [`docs/windows-backend-port.md`](docs/windows-backend-port.md)；常规启动不自动修改系统网络。
- 日志：dev 落 `.cache/logs/`（`shell.log` = 壳事件，`sidecar.log` = 后端 stdout/stderr）；生产落 `%LOCALAPPDATA%\Curtain\logs\`。
- sidecar 生命周期（注入 `PYTHONUTF8=1` / `PYTHONIOENCODING=utf-8`、崩溃退避重启、退出连带终止进程树）见 [`src-tauri/README.md`](src-tauri/README.md)。

## 许可证

- **代码**：AGPL-3.0（见 [LICENSE](LICENSE)）
- **《5E不全书》语料**（加工后随 release 分发）：GPL-3.0，文件级隔离于 `resources/corpus-gpl/`，附许可证文本与来源声明；本项目为其分发者，履行 GPL 义务
- **预建曲库**：237 张卡片元数据（曲目指向 B 站等外部免费音源，程序不内嵌、不分发音频文件本体）
- 第三方依赖署名：[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
