# src-tauri/ — Rust 壳（Tauri 2）

**红线：本目录仅限样板代码，禁止写任何业务逻辑**（架构文档 §一 红线 #1）。

职责（全部）：
1. 启动时 spawn Python sidecar（`binaries/` 下 PyInstaller onedir 产物），注入 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`
2. 监控 sidecar 生命周期（崩溃拉起/健康检查 `http://127.0.0.1:8756/health`）
3. 应用退出时确保 sidecar 一并终止
4. 窗口管理（主窗口；NPC 独立窗口弹出主界面外，见 PRD）

- `tauri.conf.json`：`bundle.externalBin` 指向 `binaries/curtain-backend`（target-triple 命名）
- `binaries/`：构建脚本复制 PyInstaller 产物进来，不提交 git
- 脚手架由 Codex 生成（`pnpm create tauri-app` 模式或手工），生成后基本不再改动
