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

## 已知注意事项（后续轮次相关）

- **R2 注意**：生产形态无 Vite 代理，`src/api/health.ts` 的相对路径 `/api` 需演进为 dev/prod 基址切换（`api/base.ts`）；Tauri dev 配置注意 `strictPort`、Vite 只绑 localhost。
- **R2 注意**：Rust 拉起 sidecar 必须注入 `PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`，stdout/stderr 重定向到日志；处理 8756 端口占用/重复启动；退出时连带终止 sidecar。
- shadcn CLI 落在 frontend `dependencies`（index.css `@import "shadcn/tailwind.css"` 需要），带进构建期传递依赖，不进产物；R2/R4 可视情况收敛。
