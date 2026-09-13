# 《帷幕》回归测试清单

> Day 1 建立。每轮验收通过后追加条目；L2 每日门全量重跑；L3 里程碑真用测另行组织。
> 记录人：柴郡（监督方独立复跑为准，不采信编码引擎自测孤证）。

## D1-R1 Monorepo 底座（2026-09-13 通过）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-001 | `cd backend && uv sync` | 成功（14 packages，清华镜像） | PyPI 直连超时，镜像在 pyproject `[[tool.uv.index]]` |
| T-002 | backend 起 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8756`，GET `http://127.0.0.1:8756/api/health` | 200 + `{"status":"ok","service":"curtain-backend","version":"0.1.0"}` | |
| T-003 | `cd frontend && pnpm install` | 成功 | 项目级 .npmrc 走 npmmirror |
| T-004 | frontend 起 `pnpm dev`，GET `http://localhost:5173/api/health` | 200 + 后端 health JSON | ⚠️ 必须用 `localhost`（Vite 默认绑 IPv6 localhost，`127.0.0.1:5173` 连不上） |
| T-005 | `cd frontend && pnpm build` | tsc -b + vite build 零错误 | 产物 dist/ 约 255KB JS (gzip 82KB) |
| T-006 | 清场检查 | 5173/8756 无 LISTENING 残留 | 起服务测试必须同命令内闭环杀树（taskkill /T /F），防沙盒 job 挂起 |

## D1-R2 Tauri 壳 + sidecar 链路（2026-09-14 01:31 通过，L1 由柴郡接管复跑）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-007 | `src-tauri/` 下 `cargo check --message-format short` | 零错误（Finished dev profile） | 本机离线缓存态：`CARGO_HOME=.cache\cargo-home` + `CARGO_NET_OFFLINE=true` |
| T-008 | **从仓库根**跑 `frontend\node_modules\.bin\tauri.cmd dev`（或 `pwsh -File scripts/dev.ps1`） | 窗口「帷幕 Curtain」（进程 curtain-shell）拉起；shell.log 记录完整生命周期 | ⚠️ 在 frontend/ 里跑 tauri CLI 必 panic（CLI 只扫 cwd 子目录，--config 也绕不过） |
| T-009 | **不手动起后端**，GET `http://127.0.0.1:8756/api/health` | 200 + 预期 JSON；shell.log 见「sidecar 健康检查通过」 | 证明 Rust 壳自动拉 sidecar（dev=uv run uvicorn，PYTHONUTF8/PYTHONIOENCODING 注入） |
| T-010 | 杀掉 tauri dev 进程树 | 5173/8756 零 LISTENING 残留 | 优雅退出钩子（RunEvent::Exit→taskkill /T）已代码走查；真实关窗实测留每日门 |
| T-011 | `pnpm --dir frontend build` | 零错误（R1 无回归） | |
| T-012 | `pwsh -File scripts/build.ps1 -DryRun` | 打印构建计划通过 | 完整构建 Day 10 R1 收口 |
| T-013 | Rust 红线走查 | main.rs/sidecar.rs/logging.rs 仅样板（进程管理/窗口/生命周期/日志），零业务逻辑 | 端口预检三态（空闲拉起/自家复用/异占报错退出）✅ |

## 已知注意事项（后续轮次相关）

- **R2 注意**：生产形态无 Vite 代理，`src/api/health.ts` 的相对路径 `/api` 需演进为 dev/prod 基址切换（`api/base.ts`）；Tauri dev 配置注意 `strictPort`、Vite 只绑 localhost。
- **R2 注意**：Rust 拉起 sidecar 必须注入 `PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`，stdout/stderr 重定向到日志；处理 8756 端口占用/重复启动；退出时连带终止 sidecar。（R2 已落实，保留作回归对照）
- **R3/R4 注意（R2 L1 验收发现的真实竞态）**：webview 首帧 vs sidecar 冷启动存在约 1s 竞态——App.tsx 现为单次 fetch，首帧可能吃 ECONNREFUSED 显示错误态；需改为轮询 health 直到就绪（启动 splash/重试），dev 与 prod 都受影响。
- **本机 cargo 环境坑（非仓库内容）**：cargo 原生 TLS 连 rsproxy 不通（沙盒内实锤），解法=会话级本地镜像 `.cache/tools/crates-mirror.py`(@8788) + `CARGO_HOME=.cache/cargo-home` + 离线复用 `CARGO_NET_OFFLINE=true`；镜像常驻进程必须在命令内闭环杀掉，否则沙盒 job 永不结束。
- shadcn CLI 落在 frontend `dependencies`（index.css `@import "shadcn/tailwind.css"` 需要），带进构建期传递依赖，不进产物；R2/R4 可视情况收敛。
