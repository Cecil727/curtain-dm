# src-tauri/ — Rust 壳（Tauri 2）

**红线：本目录仅限样板代码，禁止写任何业务逻辑**（架构文档 §一 红线 #1）。

职责（全部）：
1. 启动时 spawn Python sidecar（`binaries/` 下 PyInstaller onedir 产物），注入 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`
2. 监控 sidecar 生命周期（崩溃拉起/健康检查 `http://127.0.0.1:8756/api/health`）
3. 应用退出时确保 sidecar 一并终止
4. 窗口管理（主窗口；NPC 独立窗口弹出主界面外，见 PRD）

- `tauri.conf.json`：`bundle.externalBin` 指向 `binaries/curtain-backend`（target-triple 命名）
- `binaries/`：构建脚本复制 PyInstaller 产物进来，不提交 git
- 脚手架由 Codex 生成（`pnpm create tauri-app` 模式或手工），生成后基本不再改动

---

## 目录（R2 落地）

```
src-tauri/
├─ Cargo.toml               # tauri 2 + serde/serde_json（均 MIT OR Apache-2.0）
├─ build.rs                 # 仅 tauri_build::build()
├─ tauri.conf.json          # 基础配置（dev/prod 通用；不含 externalBin）
├─ tauri.prod.conf.json     # prod 叠加配置：bundle.externalBin = ["binaries/curtain-backend"]
├─ capabilities/default.json# 主窗口权限：仅 core:default（前端不经 Tauri IPC）
├─ icons/                   # 占位图标（scripts/gen-icons.py 生成，正式美术到位后替换）
├─ binaries/                # PyInstaller 产物落点（.gitignore 忽略，仅留 .gitkeep）
└─ src/
   ├─ main.rs               # 入口：窗口/生命周期事件 → 退出钩子
   ├─ sidecar.rs            # sidecar 拉起/探活/复用/重启/终止（样板代码）
   └─ logging.rs            # 极简文件日志（UTF-8 无 BOM，UTC 时间戳）
```

## sidecar 生命周期（`src/sidecar.rs`）

| 阶段 | 行为 | 代码位置 |
|---|---|---|
| 启动前 | 探测 127.0.0.1:8756：连接失败后实际 bind 成功 → 拉起；`/api/health` 返回 `status=ok` 且 `service=curtain-backend` → 复用；其它监听者或禁止绑定 → 报错并非零码退出（不静默换端口） | `boot()` / `probe_port()` |
| spawn（dev） | 在仓库 `backend/` 执行 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8756`，路径由 `CARGO_MANIFEST_DIR` 相对解析（无硬编码绝对路径） | `spawn_sidecar()`（`#[cfg(debug_assertions)]`） |
| spawn（prod） | 运行 Tauri externalBin 携带的 `curtain-backend.exe`（PyInstaller onedir 产物，与主程序同目录） | `spawn_sidecar()` / `resolve_sidecar_executable()` |
| 环境注入 | 强制 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`（Windows 编码红线），另加 `PYTHONUNBUFFERED=1` 保证日志实时 | `configure_child()` |
| 日志 | stdout/stderr 逐行重定向到日志文件（见下） | `pipe_output()` / `logging.rs` |
| 健康检查 | 拉起后有界轮询 `/api/health`（上限 45s），通过即记一行 `sidecar 健康检查通过` | `wait_until_healthy()` |
| 意外退出 | 退避重启（1s/2s/4s），上限 3 次；超限落日志并停止重启 | `supervise()`（`MAX_RESTARTS`） |
| 退出钩子 | `RunEvent::Exit`（含最后窗口关闭）→ `taskkill /PID <pid> /T /F` 终止整棵进程树（uv → python 子进程不残留）；事件循环返回后再兜底调用一次（幂等） | `main.rs` 的 `RunEvent::Exit` 分支 / `BackendSupervisor::shutdown()` |

## 日志目录约定

Windows 禁止绑定（如 WinNAT 活动保留范围覆盖 8756）时不会开窗后反复重试。诊断与显式管理员修复见 [`../docs/windows-backend-port.md`](../docs/windows-backend-port.md)；壳本身不会重启网络服务或修改系统设置。

| 模式 | 目录 | 文件 |
|---|---|---|
| dev（debug 构建） | `<repo>/.cache/logs/` | `shell.log`（壳事件：端口预检、spawn、健康检查、重启、退出）、`sidecar.log`（后端 stdout/stderr，前缀 `[out]`/`[err]`） |
| prod（release 构建） | `%LOCALAPPDATA%\Curtain\logs\` | 同上 |

两个文件均为追加写 + 逐行 flush，sidecar 崩溃时最后一行已落盘，便于取证；一律 UTF-8 无 BOM。

## externalBin 与构建约定

- 基础 `tauri.conf.json` **不含** `bundle.externalBin`：全新克隆下不构建 PyInstaller 产物也能 `cargo check` / `tauri dev`。
- `tauri.prod.conf.json` 声明 `"externalBin": ["binaries/curtain-backend"]`；发布构建用 `tauri build --config tauri.prod.conf.json` 叠加（`scripts/build.ps1` 已固化该命令）。
- 产物命名（Tauri 要求，target-triple 后缀不可省）：`binaries/curtain-backend-x86_64-pc-windows-msvc.exe`；Tauri 复制到主程序同目录时会去掉后缀。
- 运行 **dev 模式**（含窗口调试）：
  ```powershell
  pnpm --dir frontend tauri dev            # 壳会自动拉起 backend/ 的 uvicorn，无需手工起后端
  ```
