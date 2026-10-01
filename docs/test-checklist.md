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

## D1-R3 接口契约流水线（2026-09-15 01:35 通过，验收 4/5 由柴郡 L1 接管实跑）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-014 | 仓库根 `pwsh -File scripts/gen-api.ps1` | exit 0；`backend/openapi.json`（sha256 727028CE…）+ `frontend/src/api/schema.d.ts`（sha256 10BCD8EE…）刷新 | 全程零常驻进程（不起 uvicorn，直接 dump app.openapi()）；UTF-8 无 BOM |
| T-015 | **负向测试**：改 `HealthResponse.version`→`ver` → gen-api → `pnpm.cmd --dir frontend build` | build exit 2：TS2322（health.ts satisfies 清单）+ TS2339（App.tsx 消费点）；还原后 build 绿、sha256 复原 | 契约漂移编译期即炸 = 本轮灵魂；柴郡独立复现通过 |
| T-016 | `pnpm.cmd --dir frontend build` | exit 0，~260KB JS (gzip ~85KB) | |
| T-017 | SSE 冒烟：venv python 直启 `backend/scripts/mock_sse.py`@8757 → `node --experimental-eventsource scripts/smoke-sse.mjs http://127.0.0.1:8757/mock/sse` → taskkill | exit 0；≥2 条 tick + 阶段2 ABORTED 回调；8757 零残留 | ⚠️ Node 24 的 EventSource 是 flag-gated，必须带 `--experimental-eventsource` |
| T-018 | health 轮询 live：先起前端 dev 再起后端，`node scripts/smoke-health-poll.mjs live http://localhost:5173` | 首帧失败被 connecting 态吸收（不闪错），后端起来后自动转 ready，exit 0 | R2 遗留竞态已消灭；退避 500ms×1.5 封顶 2s，总限时 30s |
| T-019 | `node scripts/smoke-health-poll.mjs unit` | 8/8 PASS（假时钟，不联网） | 覆盖冷启动/代理500/超时/中断/ABORTED 五类路径 |

## D1-R4 前端全局骨架（2026-09-16 00:45 通过，codex 一次过零事故；server 禁令生效，实机目检由塞西尔确认）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-020 | `pnpm.cmd --dir frontend build` | exit 0；五页独立懒加载 chunk（not-found/play/vault/prepare <1KB，settings ~3KB）；主 chunk ~307KB (gzip ~101KB) | 较 R3 的 260KB 增量 = react-router 7.18.3 + zustand 5.0.15 + 布局壳（均 MIT） |
| T-021 | `pnpm.cmd --dir frontend lint` | exit 0（仅 R1 既有 shadcn warning） | |
| T-022 | `node frontend/scripts/smoke-routes.mjs` | 27/27 PASS，exit 0 | 路由表静态扫描：5 路由+404 兜底、懒加载 chunk 源文件存在、HashRouter、Suspense 统一 fallback、`/`→`/play` 重定向、侧边栏 4 导航一一对应 |
| T-023 | `node frontend/scripts/smoke-backend-store.mjs` | 24/24 PASS，exit 0 | 假时钟三态模拟：connecting 吸收失败/timeout 30s/18 attempts/retry 轮次号守卫/start() 幂等防 StrictMode 双挂载；静态断言轮询启动点唯一（app-shell）且 pages/** 零轮询 |
| T-024 | 实机目检：起 backend@8756 + vite@5173，浏览器走四页 | 侧边栏高亮切换、顶栏徽标「后端就绪」、设置页 LLM Key disabled 占位区、`#/xxx` 显示 404 页 | 塞西尔 00:47 确认通过；验毕杀树、端口零残留 |
| T-025 | R3 回归：`node --experimental-eventsource scripts/smoke-health-poll.mjs unit` | 8/8 PASS（仓库根 scripts/，不在 frontend/） | poll.ts 未被 R4 破坏 |

## D2-R1 配置与模组档案制（2026-09-17 00:30 通过，codex 23 分钟一次过零手术；L1 含实机 LIVE 重启测试）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-026 | `backend\.venv\Scripts\python.exe -m pytest backend/tests -q --basetemp=D:\Projects\curtain-dm\.cache\pytest-basetemp` | 58 passed，exit 0 | ⚠️ **必须带 `--basetemp`**：默认 `%TEMP%\pytest-of-shiyaolin` 已被 codex 沙盒 ACL 占死（沙盒外进程拒绝访问且删不掉，需提权 takeown 才能清）；覆盖配置跨重启/脱敏/api_key 三态/档案判重/路径防穿越 |
| T-027 | 仓库根 `pwsh -File scripts/gen-api.ps1` | exit 0；`openapi.json`（sha256 E1962EEFA1B9）+ `schema.d.ts`（sha256 27FCF851EB48）刷新；可见 camelCase 契约：`PublicAppConfig{llm,archivePolicy,activeProfile}` / `PublicLlmEndpointConfig{baseUrl,model,hasApiKey}` / `ProfileInfo` / `ApiErrorResponse{errorCode,message}` / 各 Patch 模型 | 生成物禁手改 |
| T-028 | `pnpm.cmd --dir frontend build` + `lint` | 均 exit 0；主 chunk 307.30 kB (gzip 101.38 kB) 与 R4 基线一致 | 前端本轮零消费新契约 |
| T-029 | 三件回归冒烟：`smoke-health-poll unit` / `smoke-routes` / `smoke-backend-store` | 8/8 + 27/27 + 24/24，exit 0 | T-019/T-022/T-023 基线未破坏 |
| T-030 | 实机 LIVE：`.cache\l1_live_test.py`（venv python 直跑；真起 uvicorn 两次模拟重启，数据目录=`.cache/l1-live-data`，finally 自清理含测试 Key 明文） | 19/19 PASS，exit 0：默认态(ask/deepseek-flash)→PUT 写 Key→GET 脱敏 hasApiKey 且响应无明文→磁盘立即落盘→null 清除→档案 A/B 并存隔离→大小写判重 409→非法名 422→切换 active→404→**重启后全量保持**→两次端口释放 | 排期验收门「建两档案互不干扰；重启后端配置还在」的实机证据 |
| T-031 | diff 范围审查 | 修改仅 `.gitignore`(+1 行)/`main.py`(+5 行)/`openapi.json`/`pyproject.toml`/`uv.lock`/`schema.d.ts`；新增仅 `backend/app/{__init__,core/,api/}`+`backend/tests/`；src-tauri/docs/frontend-src（除生成物）零改动；`backend/.userdata/` 未生成 | dev 依赖仅 pytest 9.1.1(MIT)+httpx 0.28.1(BSD-3)；npm 零新增 |

## D2-R2 LLMClient 适配层（2026-09-17 02:10 通过，codex 17 分钟主体 + 3 分钟 resume 修复轮；L1 实机抓到非 ASCII key→500 缺陷已修复复验）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-032 | `backend\.venv\Scripts\python.exe -m pytest backend/tests -q --basetemp=.cache\pytest-basetemp` | **147 passed**（R1 58 + R2 75 + fix 14），exit 0 | ⚠️ basetemp 两侧各一目录：柴郡侧 `pytest-basetemp` / codex 沙盒侧 `pytest-basetemp-r2`（ACL 互斥勿混用）；fix 14 例锁死缺陷：非 ASCII key 6 参数（U+2026/全角/控制字符）→NOT_CONFIGURED 且 httpx 层零触达、catch-all、CancelledError 上抛 |
| T-033 | `backend\scripts\live_llm_check.py`（进程内直调，真 key） | 段1 真 key 流式 delta≥2+finishReason=stop+usage；段2 假 key→LLM_INVALID_KEY <8s（实测 119-176ms）；段3 未配置→LLM_NOT_CONFIGURED；全程掩码输出 | 排期验收门「真 key 流式对话通；假 key probe 秒级明确错误」证据；key 读取：env CURTAIN_LLM_API_KEY 优先→仓库外 test_APIKey.txt |
| T-034 | `gen-api.ps1` + `pnpm.cmd --dir frontend build` + `lint` | 契约零漂移（openapi F8E540AB4A04 / schema.d.ts 7F18D1D1DF72，fix 轮前后逐字节一致）；build exit 0 主 chunk 308.31kB（+1.01kB=errors.ts 增量）；lint exit 0 | errors.ts +111/-8：五 LLM_* 码+BackendErrorBody 映射，五者全不进 RETRYABLE_CODES（网络类重试已由后端内部完成） |
| T-035 | 回归四件 | health-poll unit 8/8、routes 27/27、backend-store 24/24、**smoke-sse 实机 PASS**（mock_sse@8757 闭环杀树 8757_CLEAN） | smoke-sse 需常驻 mock，codex 侧以静态直载断言替代（errors.ts 12 码/sse.ts/http.ts），实跑归柴郡 L1 |
| T-036 | 实机 HTTP probe 全分支（柴郡 l1r2_live2.py，真起 uvicorn 三轮） | 真 key→200 ok=true（0.5-0.8s）；假 ASCII key→200 LLM_INVALID_KEY（~0.13s）；**非 ASCII key→200 LLM_NOT_CONFIGURED（0.00s 拦截点阻断，修复前此处 500）**；per_page play 未配置→NOT_CONFIGURED 不回退；global 模式 page=play→走全局 ok；非法 page→422 CONFIG_INVALID；GET config 仍脱敏；server stderr 零 Traceback | 验毕杀进程+端口释放+数据目录（含 key 落盘）自清理 |
| T-037 | Key 安全复扫（.cache\l1_key_scan.py 独立脚本，只报路径不印 key） | 仓库+.cache 日志 234 文件扫描 hits=[] CLEAN | codex 首轮 live 实测曾泄漏 key 明文进 scratch 日志 traceback（httpx 异常回显 header）→等长替换清理+三层加固，柴郡独立扫描证实 |
| T-038 | diff 范围 | 主体轮 6 改+5 新全白名单（src-tauri/docs/settings.ts/sse.ts/http.ts/poll.ts 零改动）；fix 轮仅 client.py/llm.py/两测试文件 | httpx 0.28.1 升正式依赖（BSD-3）；零 openai SDK；npm 零新增 |

## D2-R3 统一长任务模型 + thinking 契约 + 设置页前端包（2026-09-18 00:55 通过，codex 17.3 分钟一次过零事故零 resume；L1 实机 34/34 + 竞态压测 20/20）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-039 | `backend\.venv\Scripts\python.exe -m pytest backend/tests -q --basetemp=.cache\pytest-basetemp`（柴郡侧） | **242 passed**（基线 147 + 新 95：core tasks 44 / api tasks 25 / generation 21 / thinking 5），exit 0 | codex 沙盒侧用 `-r3` 目录；唯一既有断言改动 = test_get_config_defaults 期望体补 generation（契约演进必然） |
| T-040 | live_llm_check.py 四段（真 key，codex 自跑） | 段1 delta=14 thinking=455 stop；段2 INVALID_KEY 116ms；段3 NOT_CONFIGURED；段4 thinking=183 条且首条先于首 token | 柴郡 L1 经 HTTP 任务链路复证 G 段：thinking=43→token=9→done(stop)，正文 '1,2,3,4,5'，wall 0.9s |
| T-041 | gen-api + build + lint | 零漂移：openapi **DD9A1D1FE2DB** / schema.d.ts **82D74FC4C851**（柴郡复跑与 codex 报告逐字节一致）；build exit 0（主 chunk 308.84kB，settings chunk 0.79→42.78kB）；lint exit 0（仅 R1 既有 warning） | **零新增依赖**：slider/radio-group 手写，原语取自既有 radix-ui 伞包（MIT） |
| T-042 | 静态回归三件 | health-poll unit 8/8 + routes 27/27 + backend-store 24/24，断言数未变 | ⚠️ smoke-routes/backend-store 在 **frontend/scripts/** 下，不在仓库根 scripts/（根下只有 smoke-health-poll/smoke-sse） |
| T-043 | smoke-sse 实机（mock_sse@8757，同命令闭环杀树） | 7/7 PASS exit 0：thinking×2→token→done 顺序 + 事件 id 递增 + abort 回调；8757_CLEAN | mock_sse.py/smoke-sse.mjs 本轮已静态扩展 thinking |
| T-044 | HTTP 实机全链路 `.cache\l1r3_live.py`（真起 uvicorn@8756，隔离数据目录） | **34/34 PASS**：A 未配置 chat 不拒创建→error(LLM_NOT_CONFIGURED) 终局→status failed；B 404 TASK_NOT_FOUND/422 TASK_INVALID/generation 越界 422；X 脏 key 立即连接 error 0.013s 必达；C 假长任务进度条 percent 5→10→15→20 单调+中途 cancel→done(aborted)+重复 cancel 幂等+finishedAt；D Last-Event-ID=2 只回放 id>2 且仍以 done(aborted) 收流+非法值 422；E 真 Key 脱敏 hasApiKey 零明文；F generation 三态（4096/null=不限/npc 8192 共存）；G 真 key chat 流式；I 端口释放+数据目录自清理（真 Key 落盘销毁）+stderr 零 Traceback 零 key | **排期验收门「假长任务进度条+取消生效」实机通过** |
| T-045 | 竞态压测 `.cache\l1r3_race.py` + key 扫描 + diff 审查 | 压测 20/20（脏 key chat 任务创建后立即流式连接，error 事件 0.012-0.030s 必达）；key 扫描 299 文件 CLEAN；diff 15改+7新恰合白名单（src-tauri/sse.ts/poll.ts/package.json/uv.lock 零改动） | 首跑 G 段曾现 1 次 0.0s 零事件（脏 key 场景），22 次同场景不复现 → 偶发未溯源，列观察项：D7 前端遇空流即关时查 _sse_body TaskNotFoundError 路径（EventSource 自动重连可兜底） |

## D2-R4 db 访问层（2026-09-18 02:15 通过，codex 9.2 分钟一次过零事故；L1 实机 20/20；**Day 2 收官轮**）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-046 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp` | **278 passed**（基线 242 + 新 36），exit 0 | codex 沙盒侧用 `-r4`；唯一既有断言改动 = test_api_system 允许 lifespan 创建 `<data_dir>/db/`（柴郡认可，原子写意图保留） |
| T-047 | 依赖核实 | **sqlite-vec 0.1.9**（MIT/Apache-2.0 双许可，py3-none-win_amd64 wheel，载荷 vec0.dll）；`vec_version()=v0.1.9`；THIRD_PARTY_NOTICES 已登记；curtain-backend.spec 实装 `collect_dynamic_libs("sqlite_vec")` | onedir 产物 vec0.dll 真实 collect 验证留 **D9 打包轮**；codex 侧 uv sync 命中 .venv ACL→`--no-sync`+`uv pip install` 绕行，柴郡已验 venv import+pyproject 声明+lock 一致（柴郡侧勿主动重跑 uv sync，待需要时自然收敛） |
| T-048 | 排期验收门实机（`.cache\l1r4_live.py` Phase1 进程内，独立复现） | 档案A/B module-kb.db 路径相异各落 save/<档案>/；A 插 3 向量 KNN 最近邻=自身；**B 零行零命中（互不可见）**；ensure_vector_table 幂等；`profile="../evil"` 穿越拒绝（ProfileNameInvalidError） | 路径口径实测：npc_memory=save/<档案>/npc/<名>.db；全局三库（business/corpus-global/audio）=<data_dir>/db/ |
| T-049 | 任务快照落盘+重启回退实机（Phase2，真起 uvicorn 两次同数据目录） | demo completed/cancelled → business.db tasks 表两行与内存一致；**杀进程重启后 GET 单查 200 db 回退（finishedAt 完整）**；events 404 / cancel 404 维持内存语义；两次 stderr 零 Traceback；端口释放+数据目录自清理 | tasks 表只存元数据（task_id/kind/status/时间/error_code），⛔不存 params/Key |
| T-050 | gen-api + build + lint | 零漂移：openapi **4F5A6F9E685D** / schema.d.ts **78A05A332E5B**（柴郡复跑与 codex 一致）；漂移仅描述性（单查 404 回退说明）；build exit 0 主 chunk 308.84kB=R3 基线；lint exit 0 | 前端源码零改动（仅 schema.d.ts 生成物） |
| T-051 | 静态三回归 + smoke-sse 实机 | 8/8 + 27/27 + 24/24；smoke-sse 7/7（8757_CLEAN 闭环） | smoke-routes/backend-store 在 frontend/scripts/ |
| T-052 | key 扫描 + diff 审查 | 342 文件 CLEAN；diff 10改+3新（db/ 目录 7 文件+两测试文件）恰合白名单（src-tauri、core/config.py、core/llm/、前端源码、test-checklist 零改动） | 本轮零真 key 使用 |

## D3-R1 RAG 基础管线（2026-09-20 00:08 通过，codex 断网中断一次 + resume 34 分钟收尾（34万 tokens 累计）；L1 全绿含 rag_check/pytest 独立复跑）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-053 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp` | **321 passed**（基线 278 + 新 43），exit 0，13.94s | codex 沙盒侧用 `-d3r1`；真模型 session 级 fixture（conftest），模型缓存 `.cache\fastembed`；既有 .pytest_cache ACL warning 观察项仍在（无害） |
| T-054 | 依赖核实 | **fastembed 0.8.0**（Apache-2.0，py3-none-any）+ **jieba 0.42.1**（MIT）；传递 onnxruntime 1.30.0（MIT，cp312 win_amd64）等 19 项全宽松全 wheel；⛔ 零 torch/sentence-transformers（uv.lock 扫描 CLEAN）；THIRD_PARTY_NOTICES「Day 3 R1」节；spec 注记模型不随包收集（D9/D10 定） | codex 沙盒 `uv add` 命中全局缓存 ACL（os error 5）→ `UV_CACHE_DIR=.cache\uv-cache` 绕行；柴郡侧不受影响 |
| T-055 | 排期验收门实机：`backend\.venv\Scripts\python.exe backend\scripts\rag_check.py`（柴郡独立复跑） | exit 0：50 文档 50 chunks 入库三表计数一致；**10/10 查询 Top-3 命中目标**（含「离开敌人身边会触发什么攻击→借机攻击」等口语/同义/上位变体）；计时均值 FTS=3.0ms / KNN=4.6ms / 单查询总 wall=18.9ms（含查询嵌入 ~2.7ms）；**隔离 5/5 零串台**（模组 A/B 库互查 + 全局库不含模组 doc）；数据目录自清理 | codex 自跑口径一致（2.9/4.4/17.2ms，10/10）；「毫秒级返回」验收口径=FTS/KNN 段，含嵌入总 wall 亦 <20ms |
| T-056 | gen-api + build + lint | 零漂移：openapi **4F5A6F9E685D** / schema.d.ts **78A05A332E5B**（与 D2-R4 基线逐位一致，本轮无 API 变更）；build exit 0 主 chunk 308.84kB=基线；lint exit 0（1 既有 warning） | 前端源码零改动 |
| T-057 | 静态回归 | health-poll unit **8/8**（仓库根 `scripts\smoke-health-poll.mjs`，需 `--experimental-eventsource`）+ routes **27/27** + backend-store **24/24**（frontend/scripts/）+ stamp-openapi-types OK | smoke-sse 本轮未跑（api/SSE 契约零改动，gen-api 零漂移为证） |
| T-058 | 红线/key 扫描 + diff 审查 | 新文件 fastapi import/裸 sqlite3.connect/384 维扫描 CLEAN（命中仅 docstring 红线申明与 `sqlite3.Connection` 类型注解）；sk-/U+2026/*** 工件扫描 0 可疑；diff **6改+12新** 恰合白名单（前端源码、src-tauri、api/、core/config.py、core/llm/、core/tasks.py 零改动） | 本轮零真 key 使用 |

## D3-R2 不全书加工管线（2026-09-23 01:44 通过，codex 六段累计 1,423,167 tokens・五度提前收话；L1 全绿含全量跑批 21.1 分钟 + corpus_check 独立复跑；HEAD 9890217）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-059 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp-cheshire-d3r2d` | **333 passed**（基线 321 零回归 + 新 12），exit 0，16.48s | codex 侧用 `-d3r2b`；⚠️ codex 自报 `1 failed, 41 passed, 290 errors` 是陈旧 basetemp ACL **假故障**（目录已不存在仍全拒），换全新后缀独立复跑即真相 |
| T-060 | 依赖核实 | **beautifulsoup4 4.15.0**（MIT，py3-none-any）+ **lxml 6.1.3**（BSD-3，cp312 win_amd64 wheel）+ 传递 soupsieve 2.9.2（MIT）；入 pyproject `[dependency-groups].build`；**运行时正式依赖零新增**；⛔ 零 torch | THIRD_PARTY_NOTICES「Day 3 R2」节已标注「构建期专用 / ⛔不进 exe / ⛔不被运行时 import」 |
| T-061 | 全量跑批（柴郡 L1 脱离式执行）：`backend\.venv\Scripts\python.exe -m corpus.cli --source <语料目录> --out resources\corpus-gpl` | exit 0；**总账对齐 7440 = 向量 7016（含混合 5）+ 导航分流 10 + 空壳 14 + 非文本 400，失败 0**；chunks **41356**；解码 gb18030=7032 / utf-8=8 / **失败 0**（与勘察逐位一致）；wall **1263.2s=21.1min**（扫描 1.7 / 解析清洗 93.2 / 导航解析 0.2 / 切块嵌入建索引 1161.7 / 收尾 0.0） | 产物 db **218.3MB** + text 7016 件 26.1MB + GPL 全文 35149B + manifest 1884B + SOURCES 580B；corpus_version=`dnd5e-chm-2026.08.06+41305804b4`；⛔产物不进 git（.gitignore Phase 0 已有三行） |
| T-062 | 排期验收门实机：`backend\.venv\Scripts\python.exe backend\scripts\corpus_check.py resources\corpus-gpl`（柴郡独立复跑） | **exit 0 全绿**：六件套 5/5；corpus_meta 六字段 + doc/chunk/manifest 三方对账全 PASS；检索 **6/6 Top-3 命中**（火球术→玩家手册2024>法术详述>3环；借机攻击→术语汇编；酸液飞溅→魔法>法术详述>戏法；3 条口语化变体均命中）；别名归一「酸液飞溅」∩「Acid Splash」= **2 个共同目标**；资源简写保留=**1**；alias **5002**≥4500；spell_meta **1220**≥900 且字段零缺失（V=1144/S=1064/M=675）；nav_edges **5002**>0；单查询均值 **290.4ms**（首查含模型加载 1336ms，稳态 65~95ms） | `--sample` 小样干跑亦 exit 0（9 项 WARN 全为设计内量级降级，证脚本逻辑自洽）；双门槛设计：默认硬门槛，⛔不为小样放宽默认值 |
| T-063 | gen-api + build + lint | 零漂移：openapi **4F5A6F9E685D** / schema.d.ts **78A05A332E5B**（与 D3-R1 基线逐位一致，本轮零 API 变更，git 认为两文件未改）；build exit 0 主 chunk **308.84kB**=基线；lint exit 0（1 既有 warning） | 前端源码零改动 |
| T-064 | 静态回归三件 | health-poll unit **8/8** + routes **27/27** + backend-store **24/24** | smoke-sse 未跑（api/SSE 契约零改动，gen-api 零漂移为证） |
| T-065 | 编译自检 + 红线扫描 | py_compile **9/9 bad=0**（corpus 六模块 + corpus_tables + db/__init__ + 测试文件）；backend/app 全目录**零 corpus import**；corpus/ 内**零** fastapi/APIRouter/EventSource/TaskManager；零裸 sqlite3.connect/ATTACH（唯一命中为 `corpus/__init__.py` docstring 红线申明）；假密钥样式字面量 **0/13 文件**；U+2026 与三星工件 **0/11 文件** | 静态自证「⛔不进 exe、运行时零 import」两条红线 |
| T-066 | diff 白名单审查 | **5 改 + 9 新**恰合白名单（改：THIRD_PARTY_NOTICES / db `__init__` / spec / pyproject / uv.lock；新：corpus 六模块 / corpus_tables / corpus_check / 测试文件）；零改动区全 clean：frontend/src、src-tauri、backend/app/api、core/config.py、core/llm、core/tasks.py、docs | spec 改动为注释性申明，⛔未改收集逻辑/excludes 语义 |

## D3-R3 模组投喂向量化线（2026-09-25 03:20 通过，kimi-k3 fresh3 整合段一次过 25.5min/157,074 tokens・零提前收话——`model_verbosity="high"` 处方首战告捷；L1 全绿含 LV1-绿龙真实模组实跑；HEAD 4b7abc5 已 push 连带 e2f126d）

| 编号 | 操作 | 预期 | 备注 |
| --- | --- | --- | --- |
| T-067 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp-cheshire-d3r3` | **366 passed**（基线 333 零回归 + 新 33），exit 0，17.81s | codex 侧用 `-d3r3f3`；新文件单跑 33 passed/3.40s |
| T-068 | require_active_profile() 契约 | 空/空白/悬空档案 → ProfileRequiredError；命中 → meta 规范名（大小写不敏感）；⛔ 不静默建档（save/ 不创建） | config.py 尾部 +46 行加法扩展，既有类族与 load/save 零改动 |
| T-069 | ModuleIngestParams 校验 | 相对路径/空列表/显式 .png/未知字段/空白 moduleName → 拒；目录条目合法（运行时展开）；camelCase + extra="forbid" | 6 例全过 |
| T-070 | HTTP 409 实机（真起 uvicorn:8799，闭环杀树） | 无激活档案 POST /api/tasks kind=module_ingest → **409 {"errorCode":"PROFILE_REQUIRED"}** 顶层错误体；save/ 零静默创建；端口释放 | 控制台 GB2312 回显乱码≠损坏，核验用 read/ReadAllText |
| T-071 | module_check 合成模式（柴郡独立 staging 复跑） | exit 0 断言链①-⑤全 PASS：总账 8=5 入库+3 拒绝 / 三独有词 Top-1 / 两档案隔离互查零命中 / 幂等 skipped=5 / module_id 5/5；进度 [0,5,17…95,100] 单调 | 合成 fixture：三编码 txt+docx+手写最小 PDF+png+乱码+伪 docx |
| T-072 | **LV1-绿龙真实模组实跑**（塞西尔指定环节） | exit 0：**56 件=20 入库（docx1+pdf1+txt18 → 120 块）+36 图片拒绝（jpg5/webp22/png9，零解析失败）**；wall 5.96s=**20.1 块/秒**；「日落时分的死神」/「绿龙」Top-1 命中正文与怪物数据；幂等重投 skipped=20；module_id 20/20=mod-6901256b7c0a；归档区 20 件副本；db documents=20/chunks=120 对账一致 | ⛔ 真实模组正文不进 git/测试；staging=`.cache\module-check-real-cheshire`；中文参数经 Python subprocess 启动器（tools/curtain_d3r3_real_module_run.py）避 PS 编码坑 |
| T-073 | gen-api + build + lint | **预期漂移**：openapi 4F5A6F9E685D→**D067FE14C41A** / schema 78A05A332E5B→**BE08E0AD9776**（kind 枚举+1/409 入契约/params 描述）；旧基线再生前逐位复现；漂移面恰 2 文件；build 主 chunk **308.84kB=基线**；lint 0 errors（1 既有 warning=shadcn button.tsx） | **D4 起零漂移对照新基线=D067FE14C41A/BE08E0AD9776**；前端 errors.ts 的 PROFILE_REQUIRED 映射归 Day 4 R3 |
| T-074 | 静态三件 + diff 白名单 + 红线扫描 | health-poll **8/8** + routes **27/27** + backend-store **24/24**；git status 11 条零白名单外；零改动区（frontend/src、src-tauri、corpus、docs、core/llm、db、resources）零违例；corpus import 0/torch 0；sk-、U+2026、三星命中逐条定位=全为既有 docstring/掩码串/`curtain-task-` 误命中，零真违例 | pipeline 入库唯一口 register_documents(db_kind="module_kb") 4 处调用确认 |

## D4R1 前置修缮·复盘顺手四项 + S9（2026-09-26 通过，柴郡直改非 codex 轮；待办清单=workspace memory/幕间待办-D5前.md）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-075 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp-cheshire-review4` | **369 passed**（基线 366 零回归 + 新 3），exit 0，18.51s | 新 3 = S7 损坏 config→500 顶层 CONFIG_INVALID（system/tasks 各一）+ S8 rowid 不变量破坏→当场 RuntimeError+回滚零残留；四项修缮 = S4（api 层 config 读写过 to_thread，create() 内 require_active_profile 为已论证例外）/ S7 / C1（pipeline 裸字符串→JOB_* 常量，补 JOB_KIND_FAILED）/ S8 |
| T-076 | gen-api 漂移对照（两次：改后即时 + 全量测试后复确认） | 零漂移：openapi **D067FE14C41A** / schema **BE08E0AD9776**（与 D4 基线逐位一致，git 视两文件未改） | S7 复用 CONFIG_INVALID 且 ⛔ 不进 responses 声明；S4/S8/S9 纯行为层 |
| T-077 | S9 修复验证（wait_for_events 空转唤醒） | test_cancel_chat_task_interrupts_hanging_stream 恢复通过：[(1,thinking),(2,done)]；计时探针实证旧实现 0.2ms 即放空 | **潜伏缺陷由 S4 改造暴露**：旧实现被 _notify（状态变更）唤醒即返回空批次，基线 _run 首 notify→首事件落缓冲零挂起点所以从未触发；to_thread 引入挂起点后取消竞态窗口内首事件丢失。现循环等待至新事件/终局/真超时，空批次⇔真超时（SSE 心跳语义不变且不再被状态通知打出多余心跳） |
| T-078 | .userdata 污染清理 + diff 白名单 | backend/.userdata 已删（仅含 rollback-ok 测试文档，删前实证）；git status 10 改 0 新恰合白名单（api×2/core×2/db×2/tests×3/corpus×1），openapi.json/schema.d.ts/前端/src-tauri 零改动 | ⛔ 新测试内 monkeypatch.undo() 曾把 data_dir 的 setenv 一并撤销→后续写库落 dev 兜底目录；已改显式 setattr 单项恢复 |
| T-079 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp-cheshire-d4r1` | **429 passed**（369 基线零回归 + 60 新例），19.21s | 与 codex 自测 429（19.77s）一致；新例覆盖只读分支/检索面契约/console_chat/dict/四码防漂移 |
| T-080 | retrieval_check.py 真库复跑（柴郡独立） | exit 0，**28/28 PASS** | 真库 Top-3 命中（火球术/借机攻击/口语化变体）+ corpus-meta 三方对账（端点=manifest=db：7016/41356/5002/1220/5002）+ immutable 零副产物（resources/ 7024 文件快照一致，-wal/-shm/-journal=[]）+ 甲乙档案隔离零串台；WARN 观察项「扔火球的射程有多远」Top-3 未命中 = R2 alias 精确命中通道接入点 |
| T-081 | gen-api 漂移对照（复导出 + 全管线复跑双次） | 漂移面**恰 2 文件**（openapi.json + schema.d.ts）；**新基线 openapi=`75E7B55F0FC2`（51769B）/ schema=`40567E3CCF30`（47192B）** | 幂等实证（复跑 hash 不变）；旧基线 D067FE14C41A/BE08E0AD9776 退役，**D4R2 起零漂移对照用新基线**；漂移面恰合第四节申报（四新码 + console_chat kind + 三新路由） |
| T-082 | build + lint + tsc + compileall + 静态三件 | 主 chunk **308.84kB = 基线**；lint 0 errors（1 既有 warning button.tsx:66）；tsc --noEmit exit 0；compileall exit 0；smoke-routes **27/27** + smoke-backend-store **24/24**（柴郡复跑）、smoke-health-poll 8/8（codex 自测） | 前端源码零改动（仅生成物 schema.d.ts），路由/store 静态不变量未破坏 |
| T-083 | 实机 HTTP + 真 Key SSE（uvicorn:8799，柴郡 L1，`.cache\live_d4r1_check.py`） | **LIVE 13/14**（唯一 FAIL = 验收脚本标题关键词断言过严：「火球术」Top-2 命中「玩家手册2024>法术详述>3环」即正确页，内容级已由 T-080 锁死；判定非产品缺陷） | 真 Key 全链路：PUT config hasApiKey=true 零回显 → 检索火球术/借机攻击 Top-3 形状四键齐 → corpus-meta=manifest → **console_chat SSE：thinking 1924 → token 416 → done(stop)，wall 10.7s，答案 621 字，done.result.references 四键（docId/titlePath/score/scope）含知识库依据（拍板#5 实证）** → dict/rewrite narrative+dmReminder 无原文回显；收尾杀树+临时 userdata（含 Key config.json）即删 |
| T-084 | 红线扫描 + diff 白名单 | corpus import 0 / torch 0 / sk- 新增 0 / U+2026 新增行 0 / core/console fastapi 命中仅头注「不 import」声明（AST 防漂移测试锁死）；git status **13 改 + 18 新恰合第一节清单** | 零改动区（frontend/src 非生成物、src-tauri、corpus/、core/llm/、docs/、resources/）已核未动 |
| T-085 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp-cheshire-d4r2` | **475 passed**（429 基线零回归 + 46 新例），20.92s | 新例 = test_console_intent 30（解析契约/分类失败兜底/三型路由行为）+ test_entities_spell 15（实体归一/alias 取块/spell_meta 列举 SQL，hermetic 合成库）+ test_console_chat 新增 1（兜底不检索）；test_d4r1_contracts 原样通过 |
| T-086 | intent_check.py 真库复跑（柴郡独立） | exit 0，**26/26 PASS** | 「酸液飞溅」≡「Acid Splash」目标完全一致（双出处）；「扔火球的射程有多远」首位实体=火球术（17.9ms，**R1 WARN 观察项修复实证**）；console 链 Top-3 首命中「玩家手册2024>法术详述>3环>火球术｜Fireball[alias]」；上下文 3553 字含「火球术」「150」；列举分支：环3+法师 total=121/shown=121/违规行0（2.2ms）、塑能系 total=230、非法环阶12→显式零命中、德鲁伊 shown=150 截断标注；解析段：越权/非法/坏 JSON 各归各路（⛔未调 LLM）；resources/ 7024 文件快照一致、-wal/-shm/-journal=[] |
| T-087 | retrieval_check.py 复跑（R1 资产回归） | exit 0，**28/28 PASS** | R1 检索面/三方对账/隔离/零副产物全量零回归 |
| T-088 | gen-api 漂移对照 | **零漂移**：openapi=`75E7B55F0FC2`（51769B）/ schema=`40567E3CCF30`（47192B）与 R1 基线逐位一致，git 视两文件未改 | 本轮目标达成：API 面零变更（done.result 新增键属 SSE 载荷，不在 OpenAPI 范围） |
| T-089 | compileall + build + lint + 静态三件套 | compileall exit 0；主 chunk **index-CCBytGgb.js 308.84kB = 基线**；lint 0 errors（1 既有 warning button.tsx:66）；smoke-routes **27/27** + smoke-backend-store **24/24** + smoke-health-poll **8/8** | 前端源码零改动，路由/store 静态不变量未破坏 |
| T-090 | 实机 LIVE 四路意图（uvicorn:8799 真 Key，柴郡 L1，`.cache\live_d4r2_check.py`） | **LIVE 27/27** | A 检索字典路「火球术的射程是多少」：intent=dictionary + references 5 条四键齐（首命中玩家手册2024>法术详述>3环>火球术｜Fireball）+ 答案含「150 尺」（wall 6.3s，thinking742→token194）；B 兜底路「今天天气怎么样」：intent=fallback + references=[] + 正文 159 tokens（6.1s）；C 占位路「来点战斗音乐」：intent=audio + placeholder=true + message「音频检索模块尚未开放」+ **零 token 零 thinking** 单条 done(stop)（0.8s=零 LLM 正文调用实证）；D 列举路「法师三环有哪些法术」：intent=dictionary + 正文 3737 字含六法术名（火球术/飞行术/加速术/缓慢术/解除魔法/防护能量）（25.1s）；分类静默（首事件前零 progress）；收尾杀树+临时 userdata 即删 |
| T-091 | 红线扫描 + diff 白名单 | git status **5 改 + 7 新恰合任务卡白名单**；零新错误码（error_codes.py git 未改四码齐全）；core/console 真 fastapi import 零（命中仅 docstring「不 import」声明）；假 Key 字面量/BOM/星号掩码零；U+2026 三处有意位置白名单（chat.py docstring / intent_classify.md 举例 / intent_check.py 假 JSON）；resources/ sidecar 零 | 零改动区（frontend/src、src-tauri、corpus/、docs/、resources/、pyproject/uv.lock）已核未动；零新增依赖 |
| T-092 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp-cheshire-d4r3` | **488 passed**，23.36s（475 基线零回归 + 13 新例） | 新例 = test_profile_delete（404/409/当前档案置空/防穿越/忙检）+ test_console_session（落盘/done-aborted-error 分支/防串台/原子写失败保护）；既有 console 测试适配「创建即要求激活档案」断言未弱化 |
| T-093 | intent_check + retrieval_check 柴郡复跑 | 双 exit 0：**26/26 + 28/28** | R1/R2 验收资产零回归（只读零副产物、档案隔离全保持） |
| T-094 | gen-api 漂移对照（预期漂移轮） | 柴郡复跑幂等：**新基线 openapi=`54F7105FE5F0`（58242B）/ schema=`F469D304C646`（52861B）**，与引擎自报逐位一致 | 漂移面恰生成物两文件（DELETE 端点 + GET session + chat 409 入契约）；**D4R4 起零漂移对照用新基线**；R2 遗留「openapi description 旧文案」已顺带更新（description 现含 intent 与 409 PROFILE_REQUIRED） |
| T-095 | build + lint + tsc + compileall + smoke 四件套 | build exit 0：主 chunk **274.23kB**（play 15.31kB / settings 42.85kB——前端路由级拆分属预期，旧 308.84kB 单基线废止，**新基线=三 chunk**）；lint 0 errors（1 既有 warning button.tsx:66，⚠️ lint 入口=`pnpm lint` 即 **oxlint**，`pnpm exec eslint` 不存在）；tsc exit 0；compileall exit 0；smoke **27/27 + 24/24 + 8/8 + console-ui 19/19** | console-ui = 本轮新增零服务器纯计算断言（canUnlockDelete 字面一致 / intent 渲染分支 / session 恢复映射） |
| T-096 | 实机 LIVE（uvicorn:8799 **两次起服** + 真 Key，柴郡 L1，`.cache\live_d4r3_check.py`） | **LIVE 42/42** | 无档案闸门 409×2 → 真 Key SSE（thinking688→token163→done 9.4s，refs 5 条四键）→ session.json 落盘 5100B（thinking 1003 字+references 齐）→ **忙检 409 PROFILE_BUSY（任务非终局时删档案实测）** → cancel→done(aborted)→落盘标 aborted=true → A/B 切换隔离（B 空/A 6 条完好）→ **杀服重启恢复（6 条历史+activeProfile 都在=「关应用重开历史还在」实证）** → 404 PROFILE_NOT_FOUND → 大小写不敏感删规范名（目录实测消失）→ 穿越串 404×2 且 save/ 零变化 → 删当前档案→activeProfile=null→session 409 → 清 Key 后 chat 不拒创建+流内 LLM_NOT_CONFIGURED error（红弹窗触发码实证）+error 轮不落盘；收尾杀树+临时 userdata 即删 |
| T-097 | 红线扫描 | sk- 0 / 三星 0 / BOM 0 / core fastapi 0 / corpus import 0 / torch 0；**package.json + pnpm-lock 未动（零新 npm 依赖实锤）**；U+2026 九处全合法（session_store docstring JSON 示例×3 / config·chat·tasks docstring×3 /「思考中…」×2=PRD v2.11 原文 /「正在读取档案…」） | 零真实 Key（测试全替身）；resources/ sidecar 零 |
| T-098 | diff 白名单 | git status **13 改 + 10 新（目录展开 13 文件）= commit `8159a4b` 26 文件 +2988/-91 恰合任务卡白名单** | 零改动区已核未动：api/modules/tasks.py 路由、core/llm、core/rag、core/ingest、console/{intent,entities,knowledge,rewrite}、src-tauri、corpus、resources |
| T-099 | pytest 柴郡侧复跑（`--basetemp=.cache\pytest-basetemp-cheshire-d4r4b`） | **488 passed**（=D4R3 基线；后端零改动零新例） | ⚠️ 新坑：首跑 cheshire-d4r4 带 CURTAIN_RESOURCES_DIR 注入→33 假失败（检索测试 staging 分支被真库抢占），去注入换 d4r4b 复跑全绿；引擎侧 basetemp-d4r4 亦报 488 |
| T-100 | intent_check + retrieval_check 复跑 | **26/26 + 28/28** 零回归 | 引擎与柴郡卡turn双跑一致；「火球术」Top-3 目标页命中＝权威检索门槛（S3 裁定见注意事项） |
| T-101 | gen-api 零漂移对照（纯前端轮） | openapi=**54F7105FE5F0** / schema=**F469D304C646** 与 D4R3 基线逐位一致 | 后端零改动→预期零漂移；柴郡复核工作区两生成物 hash 通过 |
| T-102 | build + lint + tsc + compileall | build exit 0 **新五 chunk 基线：主 272.61kB + play 15.35kB + settings 16.99kB + vault 29.05kB + radio-group 25.87kB**（settings chunk 因 llm 段迁出 vault 由 42.85 大降；vault/radio-group 为新页面 chunk——均属预期，旧三 chunk 基线废止）；lint 0 errors + 1 既有 warning（button.tsx:66） | tsc -b exit 0；compileall exit 0（仅 jieba 第三方 SyntaxWarning） |
| T-103 | smoke 五件套 | **27/27 + 24/24 + 8/8 + 19/19 + 新 smoke-vault 47/47 = 125 断言全过** | smoke-vault 覆盖：probe 五码文案映射 / corpus-meta 展示映射 / 双模式 patch 构造 / scope 分支判别 / 只读页零写入口 / 检索请求体校验 |
| T-104 | 实机 LIVE（uvicorn:8799 两次起服 + 真 Key，`.cache\live_d4r4_check.py`） | **36/37**：corpus-meta↔manifest 六项对账全等（dnd5e-chm-2026.08.06+41305804b4 / 7016 docs / 41356 chunks / builtAt 秒级 / 来源声明含 GPL-3.0+上游仓库）；「火球术」hits=8 五键齐（**M2 收官证据 HTTP 层**）；npc→501 / module 无档案→409 / 空 query→422；**双模式切换+杀服重启持久化 R1~R4 全过**（per_page 保持/Key 落盘/baseUrl 保持/重启后 probe 仍 ok）；**probe 四结果族实机**（真 Key ok=true 3643ms / 假 Key→LLM_INVALID_KEY / 不可达→LLM_NETWORK_ERROR / 清空→LLM_NOT_CONFIGURED；余额档由 smoke-vault 五码映射静态覆盖）；Key 零回显零泄漏、端口零残留、临时 userdata 已删 | 唯一 FAIL=S3「Top-1 titlePath 含火球」断言过严，**裁定非缺陷**（DB 铁证：Top-3 命中页=玩家手册2024>法术详述>3环，其 chunk 21994 正文以「火球术｜Fireball 三环 塑能」开头；titlePath 按环阶分组永不含「火球」二字——详见注意事项） |
| T-105 | 红线扫描 + diff 白名单 | sk-/三星/BOM/KEYLEAK 全零；U+2026 五处=「正在读取/保存/测试连接/检索…」UI 进行态文案（合法，PRD「思考中…」同类先例）；STORAGE 命中 2=vault-core.ts L29「永不落 localStorage/IndexedDB」声明注释（非调用）；全前端 src 零存储 API 调用；package.json+pnpm-lock 未动=零新增依赖实锤 | git status **3 改 + 6 新 = commit `dbb1eb3` 9 文件 +1768/-65 恰合白名单**；零改动区已核未动：backend 全部/src-tauri/corpus/resources/docs/play 页/console+profile 组件/settings 页/routes.tsx/既有 smoke |

## 幕间包A+B · D4 复盘脏树落地（2026-09-30 00:20 通过，codex deepseek-flash 9 分钟一次过・零手术・零提前收话；L1 全绿柴郡独立复跑）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-106 | pytest 柴郡侧 `--basetemp=.cache\pytest-basetemp-cheshire-baoA1` | **498 passed, 0 failed**，21.83s（基线 488 零回归 + 新 10） | 与引擎自报 498（24.12s）一致；新例=test_d4_repair_batch.py 8 函数 10 case（S1×2/S2×2/S3×4/S5×2，core+api 双层，hermetic）；注入点修复=test_console_session.py 的 import+patch target 两行（session_store.os.replace→fsatomic.os.replace），全仓核查无第二处陈旧注入点，既有断言零弱化 |
| T-107 | gen-api 漂移对照 + compileall | 零漂移：openapi=`54F7105FE5F0`(58242B) / schema=`F469D304C646`(52861B)，git 视两文件未改；compileall exit 0 | M2 收官基线保持；ProfileBusyError→409 复用既有码 ⛔ 不进 responses 声明，契约面零触碰 |
| T-108 | intent_check + retrieval_check 复跑（仅这两脚本注入 CURTAIN_RESOURCES_DIR） | **26/26 + 28/28** 双 exit 0 | knowledge.py 例外修复面（_sqlite_failure 6 catch 点）零回归 |
| T-109 | smoke 五件套 + 红线扫描 + diff 白名单 | 27+24+8+19+47=**125 断言全过**；13 文件 BOM 0；sk-/U+2026/三星命中逐条定位=全为既有合法项（curtain-task- 子串 / docstring JSON 示例省略号 / checklist 自身文本），零新增违例；git status **11 改 + 2 新恰合白名单** | 零改动区已核未动：frontend/src-tauri/corpus/resources/openapi/schema；templates 两文件属脏树已裁决本体（prompt 口径调整，⛔ 本轮引擎未再改） |

| T-110 | 幕间包D：pytest 全量（柴郡侧 basetemp-cheshire-baoD1，零 env 注入） | **501 passed / 0 failed**（21.99s；基线 498 + 新增 3） | 纯重构轮：六模块错误机制单点化后行为字节级不变 |
| T-111 | 幕间包D：gen-api 漂移对照 + compileall + 复刻面 grep 独立复证 | openapi=**54F7105FE5F0**（58242B）/ schema=**F469D304C646**（52861B）零漂移；compileall exit 0；六模块 `def _error_response|def _describe_request_error|class _ApiError|from app.api.modules.system import` **零命中** | 契约零漂移是本轮硬验收门（纯重构不得动 OpenAPI 面） |
| T-112 | 幕间包D：红线扫描 + diff 白名单 + 薄子类接线审计 | 8 文件 u2026/三星/sk-/BOM 全 0；git status **6 改 + 2 新恰合白名单**（+84/-373 净删 289 行）；六薄子类配置与原分叉一一对应（console=PROFILE_REQUIRED+SessionCorrupt / llm=仅 422 且 handle_api_error=False+handle_config_corrupt=False / dict=DICT_INVALID / retrieval=RETRIEVAL_INVALID / system=CONFIG_INVALID / tasks=TASK_INVALID） | 零改动区已核未动：frontend/src-tauri/corpus/resources/templates/core/（含 error_codes.py）/main.py |

| T-113 | 幕间包F：pytest 全量（codex-baoF，零 CURTAIN_* 注入） | **505 passed / 0 failed**（22.58s；基线 501 + 新增 4 case） | 新增三分支各 1 case + prompt 1 case；既有列举 SSE 断言改为单条四键等值，其他路断言保持原样 |
| T-114 | 幕间包F：gen-api 漂移对照 + compileall | openapi=**54F7105FE5F0**（58242B）/ schema=**F469D304C646**（52861B），零漂移；compileall exit 0 | done.result 为 SSE 松载荷，非 OpenAPI 模型 |
| T-115 | 幕间包F：列举来源 grep + diff 白名单 | chat.py 列举分支为 `[outcome.listing.to_reference()]`，模板规则 4 含「均来源」；git status 仅白名单 6 文件（5 改 + 1 新） | frontend 与生成物零改动；规则 7、fallback 模板及其余路断言未动；UTF-8 无 BOM |

| T-116 | 幕间包G第二段：pytest 全量（codex-baoG2，零 CURTAIN_* 注入） | **508 passed / 0 failed**（22.53s；基线 505 + 新增 3 case），2 条第三方弃用 warning | 新增 test_baog_markdown_templates.py 锁两模板 Markdown 口径、编号、占位符与包F来源例外；既有测试零改动 |
| T-117 | 幕间包G第二段：gen-api 漂移对照 | openapi=**54F7105FE5F0**（58242B）/ schema=**F469D304C646**（52861B），零漂移 | 模板与前端渲染组件不进入 OpenAPI |
| T-118 | 幕间包G第二段：前端与 smoke | lint **0 error / 1 既有 warning**；smoke **27+24+19+47+8=125/125**；build 因既有 node_modules/.tmp 两个 tsbuildinfo 写入 EPERM 未完成 | L1 沙盒外在 frontend 执行 pnpm build，补记新 chunk 全量数字；本轮不改缓存配置 |
| T-119 | 幕间包G第二段：模板与红线扫描 | 两模板「输出纯文本」0 命中；chat/fallback 编号各 12345678；chat context/query 各 1，fallback query 1；包F「均来源」条款完好 | 渲染层与两处 prompt 同轮完成；package.json 与 lockfile 为监督方预改，本轮未再动 |
| T-120 | 幕间包C+E+H：pytest 全量（codex-ceh，零 CURTAIN_* 注入） | **518 passed / 0 failed**（21.97s；基线 508 + 新增 10 case） | 新增 test_ceh_batch.py 10 case（S2 提交边界 1 / S6 clamp 2 / S3 静态 1 / H 上限+truncatedBefore 6）；反证：临时回退 HEAD 版 store.py+chunking.py 后三条包C用例全 FAIL（判别力实证，文件已原样还原） |
| T-121 | 幕间包C+E+H：gen-api 漂移对照 | openapi=**54F7105FE5F0**（58242B）/ schema=**F469D304C646**（52861B）零漂移（git 视两生成物未改） | 包E纯前端表 + 包C/H 均不触 OpenAPI 面；`GET /api/console/session` 仍返回 list 形状（truncatedBefore 只存文档顶层） |
| T-122 | 幕间包E：前端 lint + 类型 + smoke | lint **0 error / 1 既有 warning**；`tsc -p tsconfig.app.json --noEmit --incremental false` exit 0；smoke **27+24+8+20+49=128/128**（console-ui 19→20、vault 47→49：各新增 1 条「旧 detail 嗅探形态不再命中」负例） | `pnpm build`（tsbuildinfo）与单独 `vite build`（node_modules/.vite-temp）均撞既有沙盒写保护 EPERM → 按任务卡申报跳过，移交 L1 复跑补 chunk 对照；**L1 沙盒外已补**：build exit 0（559ms），jsx-runtime 41.77→**41.89 kB**（errors.ts 增量入共享 chunk 微调），index 272.61 / play 168.17 / settings 16.99 / vault 29.05 / radio-group 25.87 与包G基线一致 |
| T-123 | 幕间包C：cargo check + 红线/白名单 | `cargo check --message-format short` exit 0（离线姿势，1m04s，零 error）；grep 自证 `detail === 'PROFILE_REQUIRED'` 与 `error.detail ===` 前端 src 零命中；git status **9 改 + 1 新恰合白名单** | 零改动区已核未动：api 层（含 contracts.py/console.py）/templates/components/pages/package.json+pnpm-lock/openapi.json+schema.d.ts/corpus/resources；U+2026/三星掩码零新增 |


## D5R1 全局预设 NPC 库（后端 + UI）（2026-10-01 引擎 deepseek-flash 自测；L1 独立复跑已完成 ✅）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-124 | D5R1：pytest 全量（codex 侧 `--basetemp=.cache\pytest-basetemp-d5r1`，零 CURTAIN_* 注入） | **584 passed / 0 failed**（24.17s；基线 518 零回归 + 新 66 = core 40 / api 26） | 新文件 `test_presets_core.py` / `test_presets_api.py`：种子三组 2+5+0 与叠甲文案 / 二次 load 不补种 / 删除后重载不复活 / chara_card_v2 各类非法分支 / 立绘白名单与双向体积门 / 删除连带删立绘 / 两处原子写失败保旧 / 索引损坏与 seed 缺失显式报错（全 hermetic，`data_dir` fixture） |
| T-125 | D5R1：gen-api 两连跑 | 漂移面**恰 2 件**（本轮 = 预期漂移轮）：openapi **54F7105FE5F0 → FFDE016237A6**（58242→73051B）/ schema **F469D304C646 → 254D96252D7B**（52861→67122B）；第二跑零漂移（变化 False、哈希不变） | 新轨迹 5 端点：`/api/presets/library`、`/api/presets/import`、`/api/presets/{characterId}/portrait`（GET/POST）、`/api/presets/{characterId}`（DELETE） |
| T-126 | D5R1：前端类型 / lint / build | `npx tsc -p tsconfig.app.json --noEmit --incremental false` exit 0；`pnpm lint` **0 error / 1 既有 ui/button warning**；`pnpm build` exit 0（本沙盒未触发 EPERM） | 新 chunk：index **274.32** / play **168.08** / settings 16.99 / vault **40.51** / radio-group 25.87 / jsx-runtime 42.16 kB（另拆分出 card 1.66、chevron-right 0.17 两个小共享 chunk） |
| T-127 | D5R1：smoke 五件回归 + 新增一件 | 基线 **8+27+24+20+49 = 128/128 零回归**；新增 `frontend/scripts/smoke-presets.mjs` **48/48** | 新冒烟覆盖两码码表/映射/不可重试、导入与立绘前置校验分支、data URL 拆分、占位色块参数，以及静态红线（预设 store ⛔ 不接 epoch / 区块 ⛔ 不打包二进制占位图 / ⛔ 不直连 fetch / vault 占位卡已替换） |
| T-128 | D5R1：红线 + diff 白名单 | git status **7 改 + 8 新**：改 = `core/fsatomic.py`（**越界申报**：新增二进制原子写）/`main.py`（+2 行挂载）/`openapi.json`/`schema.d.ts`/`errors.ts`/`vault/index.tsx`/`docs/test-checklist.md`（本节 + 注意事项）；新 = `core/presets/**`、`api/modules/presets.py`、tests×2、stores×2、`preset-npc-section.tsx`、`scripts/smoke-presets.mjs` | 禁区零改动（备团页 / 检索链 / 模组投喂 / console+session / db 五库 / prompt 模板 / corpus / resources / vault 既有三 section）；`package.json`、`pyproject.toml`、两侧锁文件 diff = 0；新文件 BOM 0、零 sqlite3、零 ATTACH、无秘密字面量 |

**L1 独立复跑（柴郡，2026-10-01 22:02~22:1x，沙盒外）**：① pytest **584 passed / 0 failed**（23.89s，`--basetemp=.cache\pytest-basetemp-cheshire-d5r1`，零 CURTAIN_* 注入）；② gen-api 复跑幂等，哈希复核 **FFDE016237A6 / 254D96252D7B** 与引擎申报逐位一致，漂移面恰 2 件；③ `pnpm build` exit 0（5.59s），chunk 数字与 T-126 逐位一致（主 274.32 / play 168.08 / vault 40.51 / jsx-runtime 42.16 / settings 16.99 / radio-group 25.87 + card 1.66 / chevron-right 0.17）；④ lint **0 error / 1 既有 warning**；⑤ smoke 复跑全 PASS 零失败（routes 27 / backend-store 24 / console-ui 20 / vault 49 = 既有 128 口径 + presets 新增 48）；⑥ 红线扫描 CLEAN（禁区 git 空 / 依赖四件 diff=0 / 九新文件零 sqlite3·零 ATTACH·零 sk- / fsatomic 越界 +27-2 与申报相符，**监督方核可**：立绘二进制原子写必须走单点，理由正当）；⑦ **实机 LIVE 14/14 全过**（临时 uvicorn:14201 + `CURTAIN_DATA_DIR=.cache\live-d5r1` + `CURTAIN_RESOURCES_DIR=<仓库根>\resources` 双注入）：种子三组 2+5+0 + 叠甲文案 / **导入合法 chara_card_v2 → 自定义组（排期验收门✅）** / 损坏 JSON + spec 不符 → 422 PRESET_INVALID / 立绘 png 上传-回读字节一致 / **png→jpeg 立绘可换且旧文件清除（验收门✅）** / 非白名单 mime → 422 / 不存在 id 三端点 → 404 PRESET_NOT_FOUND / DELETE → 204 + 立绘连带删 + 内置人物删除落盘同步（不复活基础）；杀服 + 临时 data dir 清理完成。

## 已知注意事项（后续轮次相关）

- **幕间包G第二段 build 沙盒写保护**：codex 内 `pnpm build` 在写入既有 `frontend/node_modules/.tmp/tsconfig.app.tsbuildinfo` 与 `tsconfig.node.tsbuildinfo` 时 EPERM，属于任务卡允许跳过项；L1 在沙盒外 `cd frontend` 后执行 `pnpm build`，补记全量 chunk 对照。lint、pytest、gen-api、125 条 smoke 已通过。
- **幕间收尾轮 包C+E+H（T-120~T-123，🔴 勿回归）**：① `store.register_documents` 的 commit 点**只在文档边界**（`commit_every` 降级为「累计 ≥N 块**且**到文档边界」；>N 块大文档整篇一次提交，中途崩溃整篇回滚、`_doc_exists` 判重兜住重投）；② `chunking._hard_cut` 装载宽度恒为 `max(1, room - overlap)`（病态参数不再 `range(step=0)` 崩 / 负切片静默丢字；正常参数逐字不变——既有 chunking 测试原样通过即实证）；③ `sidecar.rs` 的 `wait_until_healthy()` 改返回 **bool**，**仅健康通过**才 `attempt = 0`（拉起即崩的路径不复位，⛔ 不把重启预算变成无限重启）；④ 前端 `PROFILE_REQUIRED` 升**一等码**（errors.ts 码表 + `BACKEND_ERROR_CODE_MAP`，⛔ 不进 `RETRYABLE_CODES`）——`profiles-core.isProfileRequiredError` 与 `vault-core.retrievalErrorText` 均改按 `code` 判定，旧 `detail` 嗅探全仓零残留（`retrievalErrorText` 第二参数保留为 `_detail`，仅为兼容不在白名单内的 `vault.ts` 调用点）；⑤ session 文档合法顶层键 = version/messages/**truncatedBefore**（上限 `SESSION_MAX_MESSAGES=500`，超限截最老并**累计**计数；非法值 = `SessionCorruptError`；`GET /api/console/session` 仍返回 list，D7 前端展示该字段）。
- **沙盒 build 写保护（包G 形态复现，本轮两处）**：`pnpm build` 卡 `frontend/node_modules/.tmp/*.tsbuildinfo`，单独 `vite build` 卡 `frontend/node_modules/.vite-temp/vite.config.ts.timestamp-*.mjs`，均 EPERM；等强度替代= `tsc -p tsconfig.app.json --noEmit --incremental false`（exit 0）。⛔ 勿在沙盒内搏斗，移交 L1 沙盒外复跑 `pnpm build`。
- **checklist T 编号（本轮）**：任务卡写「T-119 起」，但 T-119 已被包G第二段占用 → 本轮实际从 **T-120** 起（4 行）。
- **apply_patch 完全失效（本轮复证 D3R3/D4R1 形态）**：连 `.cache` 最小探针都写不进 → 全程走任务卡兜底（`[IO.File]::WriteAllText` UTF-8 无 BOM + Python 锚点替换脚本「先全量校验 anchor count==1 再写」+ `py_compile` 逐文件验证），零搏斗零事故。


- **R2 注意**：生产形态无 Vite 代理，`src/api/health.ts` 的相对路径 `/api` 需演进为 dev/prod 基址切换（`api/base.ts`）；Tauri dev 配置注意 `strictPort`、Vite 只绑 localhost。
- **R2 注意**：Rust 拉起 sidecar 必须注入 `PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`，stdout/stderr 重定向到日志；处理 8756 端口占用/重复启动；退出时连带终止 sidecar。（R2 已落实，保留作回归对照）
- **R3/R4 注意（R2 L1 验收发现的真实竞态）**：webview 首帧 vs sidecar 冷启动存在约 1s 竞态——App.tsx 现为单次 fetch，首帧可能吃 ECONNREFUSED 显示错误态；需改为轮询 health 直到就绪（启动 splash/重试），dev 与 prod 都受影响。
- **本机 cargo 环境坑（非仓库内容）**：cargo 原生 TLS 连 rsproxy 不通（沙盒内实锤），解法=会话级本地镜像 `.cache/tools/crates-mirror.py`(@8788) + `CARGO_HOME=.cache/cargo-home` + 离线复用 `CARGO_NET_OFFLINE=true`；镜像常驻进程必须在命令内闭环杀掉，否则沙盒 job 永不结束。
- shadcn CLI 落在 frontend `dependencies`（index.css `@import "shadcn/tailwind.css"` 需要），带进构建期传递依赖，不进产物；R2/R4 可视情况收敛。
- **Node 24 实验性 EventSource 两个坑（R3 实测）**：① flag-gated，冒烟脚本必须 `node --experimental-eventsource`；② Windows 上断言通过后立刻 `process.exit(0)` 会踩 libuv `UV_HANDLE_CLOSING` 断言崩溃（0xC0000409，纯退出拆除噪声）——smoke-sse.mjs 已改 `process.exitCode=0` + 500ms 兑底退出。
- **uv 冷启动坑（R3 实测）**：`uv run` 偶发被缓存锁拖到 >60s 才监听——冒烟/自测一律用 `backend\.venv\Scripts\python.exe` 直启绕开 uv。
- **Start-Process 派生 server 可脱离进程树（事故四号实锤）**：父链断裂时 `taskkill /T` 够不到监听进程 → 沙盒 job 等待全部子孙退出而永久挂起。常驻服务类验收自此由柴郡 L1 接管；杀完必须验端口残留，残留时按监听 PID 直杀。
- **契约变更固定流程（R3 起）**：改 `backend/app/**` Pydantic → 仓库根 `pwsh -File scripts/gen-api.ps1` → `pnpm.cmd --dir frontend build`。⛔ 不手改 `schema.d.ts`；新页面用到新字段时把字段名加进对应模块的 `satisfies readonly (keyof X)[]` 清单（范例：health.ts）。
- **R4 注意**：页面就绪态复用 `pollUntilReady`（Zustand 存 PollOutcome 三态而非布尔 isLoading）；`client/*.ts` 运行时 import 用带 `.ts` 后缀相对路径（Node type stripping 前提）；SSE 契约 Day 2 定死（命名事件 + done 终止事件 + error 带 error_code）。
- **codex 轮次 server 禁令（R4 起固化）**：codex 任务卡一律禁起常驻进程（dev server/preview/uvicorn/mock），验证限 build/lint/node 纯计算冒烟；实机验收由柴郡 L1 接管。R4 实测：禁令下 codex 6.8 分钟自然退出，零挂起零手术（对照 R1-R3 三连事故）。
- **IMPLEMENT_DAY 占位口径（R4 柴郡订正）**：各页「本模块将在 Day N 实装」常量已对齐十日排期——设置 Day 2（LLM 接线）/仓库 Day 3（知识引擎）/备团 Day 5（M3）/开团 Day 7（M4）；排期变更时改 `pages/*/index.tsx` 顶部一行即可。
- **路由基座定案（R4）**：HashRouter——Tauri 生产态自定义协议无 history fallback，深路径刷新会 404；`#/play` 形态 dev/prod 一致。后续新增页面：`routes.tsx` 加 lazy 路由 + NAV_ITEMS 加导航条目（smoke-routes 会自动断言两者一一对应）。
- **pytest 沙盒 ACL 坑（D2R1 实锤）**：codex 沙盒进程创建的 `%TEMP%\pytest-of-shiyaolin` 带受限 ACL，沙盒外进程读写全拒（48 errors 假象，代码本身没问题）——**柴郡 L1 复跑 pytest 一律带 `--basetemp=.cache\pytest-basetemp`**；根治需提权 takeown+icacls 清掉该目录。
- **错误体结构定案（D2R1）**：顶层 `{"errorCode","message"}`（camelCase），**不套 FastAPI 默认 `detail` 外壳**——实现为 system.py 模块内自定义路由类 `_SystemApiRoute`（codex 申报的写法偏离，柴郡认可：保住 main.py 一行注册约束 + 与 OpenAPI 声明模型一致）。R2 前端 errors.ts 三步接线时直接读顶层 `errorCode`，未命中回落 `HTTP_ERROR`；`LLM_NOT_CONFIGURED/LLM_INVALID_KEY/LLM_INSUFFICIENT_BALANCE` 常量注释已留位。
- **R2 取配置入口（D2R1 交接）**：`config.resolve_endpoint_config(page)` —— global 模式恒返回全局，per_page 模式该页未配置返回 None（**绝不静默回退**）；真实 Key 只在后端内存经 `load_config()` 取；对外一律 `get_public_config()` 脱敏。
- **生产态数据目录（D2R1 留机制未接线）**：`CURTAIN_DATA_DIR` 由 Tauri 壳拉起 sidecar 时注入（`src-tauri/src/sidecar.rs` env 注入处），dev 兜底 `backend/.userdata/`（已 gitignore）。
- **设置页 LLM Key 占位区已移除（2026-09-17 塞西尔拍板）**：API 管理 UI 定案归仓库管理页（PRD v2.4/7.3，vault D3 实装，含【测试】按钮+红色告警弹窗）；设置页按 PRD 7.4 收敛为归档策略/ASR/数据目录（占位区已删、文案指引仓库管理页，settings chunk 3KB→0.79KB）；`stores/settings.ts` 的 llmKeyDraft/LlmConfig 形状保留，归属（迁 vault store 或保留）由 R2 定；设置页归档策略单选 UI（后端 archivePolicy 契约已就绪）建议并入 R2 前端工作包。
- **codex 沙盒写权限怪癖（D2R1 申报，已复原）**：① codex 早期用 `open(path,'w')` 探针误截断 7 个既有文件，已用 `git show HEAD:` 字节级复原并 sha256 校验一致；② 沙盒对直接子进程写「会话前已存在文件」间歇拒绝（`.venv` 整目录被保护），处置=旧 venv 移 `%TEMP%\curtain-d2r1-*` 后 `uv sync` 重建，现 `.venv` 与 lock 一致。**后续轮次任务卡应禁止 codex 做写权限探针**；`%TEMP%\curtain-d2r1-*` 遗留物可随手删。
- **probe 恒 200 契约绝对化（D2R2 fix 轮）**：`probe_llm` 最外层 catch-all → 200 + LLM_UPSTREAM_ERROR（脱敏 message + logger.warning 不带 exc_info，防 traceback 内嵌凭据）；CancelledError 原样上抛不吞；仅 body 非法走 422 CONFIG_INVALID。
- **Key 预校验=可打印 ASCII 白名单（D2R2）**：`_require_config` 单点拦截（0x20≤c≤0x7E），chat/chat_stream/probe 三路共用；非 ASCII（IME 全角/省略号/控制字符）→ LLM_NOT_CONFIGURED「请重新粘贴纯 ASCII Key」，httpx header 编码路径永不触达。
- **deepseek-flash 推理型模型 SSE 特性（D2R2 实测，R3 必读）**：先流 `delta.reasoning_content`（思维链）再流 `delta.content`（正文）；core 层只把 content 作 token 事件；小 max_tokens 会被思维链吃光→done(finishReason=length)零正文。R3 约束：①chat 任务 max_tokens 给足 ②思维链阶段前端「思考中」提示；思维链是否可见（加 thinking 事件）待塞西尔拍板。
- **R3 交接（D2R2）**：任务模型包 chat_stream **契约零转换**（`event:{kind}` + `id:{seq}` + `data:json.dumps(ensure_ascii=False)`）；取消→CancelledError 传播→`done{finishReason:"aborted"}` 收尾；`http.ts` 4xx 分支仍固定 HTTP_ERROR，需按码弹告警时把已解析错误体交 `toApiError(body,'HTTP_ERROR')` 即命中 BACKEND_ERROR_CODE_MAP（文件内有 ⏭️ 接点注释）；vault D3 消费 ProbeResult 五码中文文案直接可用；设置页归档策略单选 UI + settings store hydrate 归 R3 前端包（settings.ts 形状未动）。
- **write/edit 工具秘密脱敏过滤器坑（D2R2 实锤）**：会把写入文件里的 token 样式字面量压缩/星掉（假 key "sk-invalid-..." 被压成含 U+2026 的 "sk-in…0000"，函数调用被星成 *** 造成语法损坏）——测试脚本的假密钥/长 token 一律拼接法或 chr() 构造，**写后必验 repr**；本坑曾把柴郡验收脚本变成脏输入源制造真实 500。
- **pytest basetemp 两侧各一目录（D2R2 补充 D2R1 坑）**：柴郡侧 `.cache\pytest-basetemp` / codex 沙盒侧 `.cache\pytest-basetemp-r2`，两侧 ACL 互斥，跨侧使用会 PermissionError 全拒。
- **凭据文件是多行小配置（D2R3 实锤，柴郡自身踩过）**：`test_APIKey.txt` 为 base_url/model/api_key 三行形态，**绝不可整文件当 Key**——必须按 live_llm_check.py 的 parse_credentials 解析取 api_key 字段；脏整文件已被 R2 ASCII 白名单正确拦截（3ms → LLM_NOT_CONFIGURED error 事件，零 httpx 触达零泄漏，X 段+压测 20/20 实证），但验收脚本会自造假阴性。
- **write/edit 脱敏过滤器新触发形态（D2R3 实锤）**：除 R2 已知的假密钥字面量外，「大写 KEY 作左值、右值为函数调用」的赋值语句也会被压成 U+2026 省略号（两变体均中招）——绕过 = 拆两句（先 `parsed = func(...)` 再单独赋值）；**任何脚本写完必验**：py_compile + chr(8230)/'***' 扫描。
- **codex 两处工程判定，柴郡裁定认可（D2R3）**：① 任务执行体意外异常（编程缺陷）兜底 errorCode 复用 LLM_UPSTREAM_ERROR（红线 2 不新增码 + R2 probe catch-all 先例）；② Last-Event-ID 非法 → 422 TASK_INVALID 而非静默从头回放（贯彻不静默回退；D3 实测）。
- **任务模型交接口径（D2R3 → R4/D3/D7）**：任务表进程内存态（32 上限只逐出最老终局，pending/running 绝不逐出；终局事件另持引用兜底必达）；重启不持久化——R4 db 层拍板任务记录是否落盘（接口保持 create/get/wait_for_events/cancel 则 api 层零改动）；真长任务（向量化/模组解析）骑 demo_progress 样板扩 kind = params 模型 + _run 分支 + TASK_KINDS 三处（有 test_task_kind_literal_matches_registry 防漂移），进度事件沿用 {percent, stage} 形状，取消点必须 await；D7 对话气泡：connectSse events ['thinking','token','done','error']，thinking 增量累积进折叠面板（PRD v2.11），chat 任务入口 POST /api/tasks kind=chat（page 决定端点配置，max_tokens 读 generation.consoleMaxTokens）。
- **db 层公共面口径（D2R4 定案，D3 直接消费）**：`db_connect(kind, *, profile=None, name=None)` 短连接上下文（WAL+busy_timeout=5000+foreign_keys=ON；向量库按需加载扩展，authorizer 层拒绝 ATTACH/DETACH）；`ensure_vector_table(conn, table, dim)`——**dim 由 D3 按 bge-small-zh 512 维传入**；`insert_vectors`/`knn_query` 最小面；`save_task_record`/`load_task_record`；库 kind 常量 DB_KIND_BUSINESS/GLOBAL_CORPUS/AUDIO/MODULE_KB/NPC_MEMORY；扩展加载失败=RuntimeError 中文诊断不静默降级；任务快照 db 写失败=logger.error 审计副本降级（显式口径，内存态为运行真相）
- **D3 交接（D2R4）**：不全书「先建后删」需版本元数据表（建议业务库迁移 v2 或 corpus 专属库）；RAG 多路检索=全局库+当前档案模组库+当前 NPC 记忆库分别查询后应用层合并排序，⛔ATTACH/跨库 JOIN（F-03-7 不串台红线）；`save/<档案>/npc/` 子目录**不在 db 层创建**（db 层只建 `<data_dir>/db/`），D3 NPC 建档流程需在首次 db_connect("npc_memory") 前确保目录存在；业务库迁移机制=PRAGMA user_version 递增+顺序迁移函数表，新表照此追加
- **fastembed 模型缓存与 HF 镜像（D3R1）**：模型缓存定点 `.cache\fastembed`（Qdrant/bge-small-zh-v1.5，14 文件 181.6MB，model_optimized.onnx 94.8MB）；下载需 `HF_ENDPOINT=https://hf-mirror.com`（实测 16.5s，备用代理 127.0.0.1:7897）；本次 codex 沙盒写入的缓存文件柴郡可直接读（无 ACL 互斥，与 pytest-basetemp 坑不同），但 L1 复跑仍显式设 `FASTEMBED_CACHE_PATH` 兜底。
- **⚠️ fastembed query_embed 无内置前缀（D3R1 实测纠偏，RAG 方案 §4.2/§6.2 已勘误 v1.3）**：fastembed 0.8.0 对 `BAAI/bge-small-zh-v1.5` 的 `query_embed` 直通 `embed`（源码基类实证；官方模型卡注明 "Prefixes for queries/documents: not so necessary"）——「query_embed 内置 bge-zh 指令前缀」旧口径对该模型不成立。代码保持 query_embed/embed **双通道接口**（⛔未手动拼前缀，拍板口径；换带前缀模型自动生效）；实测 10/10 Top-3 命中，检索质量未受影响。如要引入真前缀（bge 官方推荐「为这个句子生成表示以用于检索相关文章：」）需先拍板再改。
- **uv add 沙盒 ACL 坑（D3R1）**：codex 沙盒内 `uv add` 命中全局缓存拒绝（os error 5）→ `UV_CACHE_DIR=D:\Projects\curtain-dm\.cache\uv-cache` 绕行；任务卡环境注记应预置此项。
- **R2/R3 交接（D3R1）**：入库唯一入口 `register_documents`（doc_id 幂等=跳过，内容变更须换新 doc_id——R2 `sha1(corpus_version+rel_path)` 天然满足；`ingest_jobs` 断点续传状态表留 R2，本层判重即接入点）；嵌入吞吐实测 **6.7ms/块** → 全量 3 万块 ≈**3~5 分钟**（优于方案预估 10~20 分钟，R2 跑批可前台批处理+分批 commit）；检索侧单库作用域（db_kind+profile+name 参数化），Day 4 多库分查应用层合并；导航页三表（alias/spell_meta/nav_edges）DDL 建议同风格入 store 层或独立模块；R3 模组投喂=docx/pdf→干净文本→同一入口（db_kind="module_kb"，doc 级 meta 加 module_id）；corpus_meta 版本元数据表仍需要（Day5 R1 只读信息页数据源；D2R4 交接中「先建后删」旧语义已随 F-02-3 废止）
- **⭐ L1 抓到并裁定的真缺陷（D3R2，codex 自测未暴露）**：解码失败文件（正文含 U+FFFD 垃圾）原被当合格语料切块入向量库——污染语料且违背红线 5「不静默回退」精神（gb18030+replace 保底只应用于「读出并计数列清单」，⛔不应用于「当合格语料入库」）。裁定与落地：`decoded.failed=True` → 计 `decode_failures` + 写 manifest 清单 + `ingest_jobs` 标终态 `decode_failed` + `continue`（⛔零切块/零嵌入/零写四表），与既有异常失败路径「失败文件零入库」语义统一；新增 `JOB_KIND_DECODE_FAILED`；`test_decode_failed_file_not_ingested` 锁死（断言 documents 查无该文件 + ingest_jobs 三元组 `(decode_failed, done, 0)` + 收尾后无非终态残留）。本次全量 `decode_failures=0`（空清单），缺陷未污染产物但已永久锁死。**R3 模组投喂沿用同口径**：docx/pdf 解析失败的文件⛔不得入 module-kb.db。
- **R3 交接（D3R2）**：模组投喂复用同一 `register_documents` 唯一入口，库作用域换 `db_kind="module_kb"`（`save/<档案>/module-kb.db`），doc 级 meta 加 module_id；doc_id 同 `sha1(corpus_version+rel_path)` 口径（模组侧 corpus_version 可用档案名+模组文件摘要）；断点续传可复用 `ingest_jobs` 同构表（⛔落 module-kb.db 自身，勿跨库）；⚠️ 全量吞吐实测 **35.6 块/秒**（41356 块 / 1161.7s 嵌入建索引段）→ 单模组（数十文档）秒级，可前台跑；导航页三表**仅全局库有**，模组侧不需要；语料源解析失败/空壳/非文本三类一律显式计数进 manifest，⛔静默跳过。
- **Day5 R1 交接（只读信息页数据源）**：`resources/corpus-gpl/manifest.json` 字段已实测齐全——`corpus_version` / `doc_count`(7016) / `chunk_count`(41356) / `built_at` / `source_statement` / `nav_page_count`(10)，另有 `hybrid_page_count`(5) / `skipped_nontext`(400) / `skipped_empty`(14) / `alias_count`(5002) / `spell_meta_count`(1220) / `nav_edges_count`(5002) / `nav_edges_broken`(17) / `wall_seconds` / `stage_seconds` / `license_source` / `empty_pages[]`(14 条明细) / `decode_failures[]` / `failed_files[]` 可用；前端只读展示版本号/条目数/构建时间/来源声明（PRD v2.12 F-02-3 口径），⛔不可删除修改替换核心知识库。
- **D9/D10 打包交接**：`resources/corpus-gpl/` 随 release 分发但**不进 exe**（spec 已注记，唯一入口 sidecar_entry.py 依赖闭包天然不含 corpus/）；⚠️ 我方为 **GPL 内容分发者**，release 必须随附 `LICENSE.gpl-3.0.txt`（GPL-3.0 全文 35149B，本次 `license_source=source-tree` 即语料源自带，缺失时管线会从 gnu.org 下载兜底）+ `SOURCES.md` 来源声明；`corpus/` 目录 Phase 3 公开仓库时**整目录移出/排除**（向量化逻辑不开源，PRD v2.12 拍板）；产物体积 **244.4MB**（db 218.3 + text 26.1），安装包体积预算须计入。
- **勘察对账差异解释（D3R2）**：alias_table **5002** vs 勘察参照 5061（差 **-59**：实现按「已知目标文件集合」过滤断链后入库，勘察脚本统计原始链接数）；spell_meta **1220** vs 参照 937（**+283**：实现按「法术名+环阶+学派」必需列识别表头，比勘察脚本仅认「5E万法大全」单页更宽，多收职业法术列表页——属预期扩张⛔非重复计数）；nav_edges 断链 **17/5002=0.34%**（编者手工跳转图的正常损耗，已计数留痕⛔不静默）。
- **⚠️ kimi-k3「提前收话」模型毛病（D3R2 六段实锤，累计 1,423,167 tokens）**：exit 0 但 out 终稿是「接下来做X」式宣告句、缺任务卡要求的完整总结 = **提前收话**（⛔ exit 0 ≠ 成功）。本轮**五度**发生（段1 230K / 段2 604K / 段3 撞 429 限流 796K / 段4 985K / 段5 1.20M / 段6 1.42M），均在长上下文高 token 段尾；任务卡内置「反提前收话条款」**实测不足以根治**（段5、段6 均带条款仍犯）。**处置范式**：① 按「一段只推进一小截」规划，⛔别指望一次收工；② 每段 resume prompt 注入**监督方实测遗产清单 + 已定性的失败证据与裁定**（缺此味的段会把整段花在重新发现现状上，实测注入后引擎直奔修复）；③ 长跑与机械步骤（全量跑批/前端 build/lint/gen-api/回归电池/提交）显式 ⛔ 划给柴郡 L1；④ 累计 token 巨大或撞过限流时**逐段收窄**任务卡；⑤ 六段总结始终未产出 → 轮次总结由柴郡按实测证据代笔（本轮即此形态）。
- **pytest basetemp ACL 坑新形态（D3R2 实锤）**：陈旧 basetemp 目录**即使已不存在**，沿用同名路径仍会大面积 `PermissionError`（表现为 `290 errors` 而非 failures）——引擎自报「大面积 errors」时**先当环境假故障**，柴郡换全新后缀目录独立复跑再定性（本轮真相 = `2 failed, 330 passed`）。⛔ 勿据自报数字派引擎去追假错误（白烧一整段 985K tokens）。
- **codex policy 拦截组合命令（D3R2 实锤）**：`Remove-Item` + `*>` 重定向 + 分号多语句拼接会被 `blocked by policy` 拒绝，且**搏斗白烧 token 并随即触发提前收话**。预防 = 任务卡与 resume prompt 预置**单命令纪律**：一条命令只做一件事，复杂逻辑写 .ps1/.py 后单一命令执行（实测引擎自查遵守并写下 "Command (single, no chaining)"，该段零拦截）。
- **脱离式长跑范式（D3R2 柴郡侧固化）**：全量跑批用 `Start-Process -PassThru` + `WaitForExit(ms)` 自杀看门狗 + DONE marker 文件（`tools/run_d3r2_full_batch.ps1`：START/PID/EXITCODE/END 四行）——脱离 OpenClaw exec 会话进程树，**守望会话被 reaper 杀也不影响跑批**；进度靠 marker + stdout 日志尾判读。⚠️ 被 python/ wrapper 持写锁的日志用 `[IO.File]::ReadAllText` 会报 "being used by another process" → 改 `FileShare.ReadWrite` 共享读（`tools/watch_d3r2_dual.ps1` 内 `Read-SharedTail` 函数；控制台中文回显乱码属 GB2312 显示层，文件本体 UTF-8 完好，核验用 read 工具直读）。
- **D4R1 交接（D3R3）**：检索 HTTP 面消费模组库 = `search(query, db_kind="module_kb", profile=require_active_profile())`，⛔ 禁直读 `load_config().active_profile`；409 PROFILE_REQUIRED 口径已就位可直接复用；kind 扩展范式实证 = params 模型 + _run 分支 + TASK_KINDS 三处（防漂移测试自动覆盖）。
- **D5R2 交接（备团页上传 UI，D3R3）**：params 契约 = `kind="module_ingest"` + `{filePaths:[绝对路径,≤500,文件限 .txt/.docx/.pdf,目录合法运行时展开], moduleName?:str}`；SSE = `progress{percent,stage}`（5~95 按完成文件数步进）+ `done{finishReason:"stop",result}`（result 含八类失败清单可直接渲染对账表）；取消在文件边界生效。
- **档案创建即锁定机制（D3R3 定案）**：`TaskManager.create()` 对 module_ingest 同步调 require_active_profile()，规范名写 `_TaskRecord.locked_profile`（其余 kind 恒 None）；runner 只读锁定值——任务中途切档案不影响写入目标。
- **模组替换/删除语义（D3R3 引擎申报，Day 5 拍板）**：现状管线对「归档区同名异内容」整文件拒绝计数（CAT_SOURCE_CONFLICT，⛔ 不静默覆盖）；替换建议做显式「替换模组」操作（清空 `save/<档案>/modules/<名>/` + 新 corpus_version 全量重投）；删除建议连带清归档目录与 module-kb.db 内对应 module_id 文档。
- **吞吐口径更新（D3R3 实测）**：真实模组 120 块/5.96s=**20.1 块/秒**（含 fastembed 冷载 ≈1.2s，与全量 35.6 块/秒同量级）；小批次表观 3.1~3.5 块/秒受冷载主导 ⛔ 勿据此外推；单模组（数十文档）秒级可前台跑，与 D3R2 交接一致。
- **PDF 合成 fixture 中文限制（D3R3）**：手写最小 PDF 文本层为 Type1/WinAnsi 编码不支持中文 → 中文断言词放 txt/docx，pdf 用 ASCII 独有词（如 AZUREWING）；xref 实算，tests 复用 module_check 生成器（write_synthetic_module/write_synthetic_docx/build_minimal_pdf）。
- **apply_patch 完全失效兜底范式（D3R3 fresh3 实锤）**：本段 apply_patch 连最小探针都失效（区别于「瞬时 invalid hunk 原样重试即成」旧形态）→ 引擎自救成功：全部写入改经 PowerShell `[IO.File]::WriteAllText`（UTF-8 无 BOM）+ Python 锚点替换脚本，逐文件 py_compile 验证。后续任务卡应预置该兜底口径。
- **kimi-k3 提前收话首治（D3R3 fresh3）**：`model_verbosity="high"`（对抗 catalog `default_verbosity: low`）+ fresh 整合段 + 遗产注入 + 收窄 → 25.5 分钟一次过完整六节总结（对照前夜四连卒 469K tokens 零产出）。配置层首次战胜提前收话；病史 9 次在前，五味药照旧不撤。
- **monkeypatch.undo() 坑（D4R1 前置修缮实锤）**：测试体内 `monkeypatch.undo()` 会把 **fixture 经同一实例做的 setenv 一并撤销**（data_dir 的 CURTAIN_DATA_DIR）→ 后续 db 写入静默落到 backend/.userdata（单测独跑还能碰巧 pass，全量跑因既有污染物而 fail，且持续污染 dev 兜底目录）。测试内恢复被 patch 的函数一律用显式 `monkeypatch.setattr(mod, name, original)` 单项还原，⛔ 禁用 undo()。
- **wait_for_events 语义已修正（S9，D4R1 前置修缮）**：空批次 ⇔ 真超时；状态变更 _notify 不再把等待者提前放空。D7 前端 SSE 消费与 api 层 _sse_body 均按「循环+心跳」消费，不受影响；后续若有人写「等首事件」逻辑可信赖该方法阻塞到有事件为止（旧行为会在竞态窗口内提前返回空）。
- **D1~D3 复盘遗留待办（2026-09-26，全量清单=workspace memory/幕间待办-D5前.md）**：🔴 S1 CORS（D9 打包轮验收门显式占位：tauri.localhost 白名单 + prod 壳内实机 health/SSE 冒烟；不修则 prod 包必然不可用）；🔴 S2 store.py 文档级提交边界（D4~D5 间隙独立小提交；>100 块大文档中途崩溃→半截文档被幂等跳过当完整入库）；🟠 S3 sidecar attempt 复位；🟡 S6 chunking pack_room clamp；其余 S5/C2~C5/M1~M4 低优先择机。
- **⚠️ CURTAIN_DATA_DIR 双重语义（D4R1 实机实锤，柴郡自己踩过）**：`db/paths.py` 解析链分支②「显式 CURTAIN_DATA_DIR = 构建期 staging（可写）」**优先于** dev 只读探测 → 只设 DATA_DIR 起 uvicorn 时全局库落 `<data_dir>/db/corpus-global.db` 不存在 → 检索 500 / console_chat 流内 CORPUS_NOT_FOUND。**实机验收/自起服务必须同时注入 `CURTAIN_RESOURCES_DIR=<仓库>\resources`**；生产态 Tauri 现只注入 DATA_DIR，**D9 接线必须补 RESOURCES_DIR**。
- **exec 守望会话即死新形态（D4R1）**：OpenClaw exec 后台守望会话约 1 分钟被 reaper 杀（两连发），且 wrapper shim（codex.cmd→codex.exe 拓扑）提前退出致 wrapper 误报 exit 0（run 本体健康）。**完成检测自此换双通道**：① detached marker waiter（`Start-Process` hidden 拉起 `tools/wait_codex_exit_d4r1.ps1`：pid 消失→marker 写 DETECTED_EXIT+out 尺寸+尾部 1500 字）；② automations 一次性定时自查，任务体内写死三分支（完成→L1 / 在跑→+12min 续查 / 提前收话→resume 手术）。
- **apply_patch 完全失效二连（D4R1 复证 D3R3 形态）**：codex 段内 apply_patch 连 .cache 最小探针都写不进 → 引擎按任务卡兜底条款零搏斗切换 WriteAllText（UTF-8 无 BOM）+ Python 锚点替换 + 逐文件 py_compile，全程无提前收话。兜底授权预置进任务卡 = 有效，后续轮次任务卡继续携带；引擎自述「中文锚点重敲易漂移 → ASCII 锚点 + 只写不匹配」可采纳。
- **R2 交接（D4R1）**：意图路由可直接消费 `POST /api/retrieval/search`（scope 显式传参、includeContext 按需）或复用 `core/console/knowledge.search_console_knowledge`；**alias 精确命中通道接入点 = `knowledge._search_global/_search_module` 之前加一环「实体归一」**（数据源 alias_table 5002 条已入库），修复 WARN 观察项「扔火球的射程有多远」；跨库合并已有纯函数 `merge_ranked`（RRF k=60 单点，去重键=(库下标,chunk_id)）。
- **D7 交接（D4R1 console_chat SSE 消费形状）**：`POST /api/console/chat {query, topK?}` → `{taskId}` → 复用 `GET /api/tasks/{taskId}/events`；四事件与 chat kind 完全同形，差异仅 `done.result.references[{docId,titlePath,score,scope}]`（气泡下方「知识库依据」）；`error.errorCode` 可能 CORPUS_NOT_FOUND 或 LLM 五码。**双入口裁定保留**（/api/tasks kind=console_chat 通用面 + /api/console/chat 便捷门面含档案快照），D7 前端走 console/chat 单入口。console 会话不落盘（R3 持久化建议：runner 收尾追加 `save/<档案>/console/<sessionId>.json`，走 require_active_profile + params.profile 快照分组防静默切团）。
- **D4R2+ 契约基线（D4R1 起）**：gen-api 零漂移对照 openapi=`75E7B55F0FC2` / schema=`40567E3CCF30`；四新错误码唯一出处 `core/console/error_codes.py`（RETRIEVAL_INVALID/DICT_INVALID 422、NOT_IMPLEMENTED 501=scope:npc 占位 Day6、CORPUS_NOT_FOUND 500）；R4 前端 errors.ts 需接四码（均不进 RETRYABLE_CODES）；dict/rewrite LLM 五码→HTTP 映射（409/401/402/502/502）前端按 errorCode 分支不依赖状态码；manifest 与 corpus_meta 的 built_at 有微秒级差（构建期两次取值），对账按秒级。
- **D4R3 交接（开团页 UI）**：`done.result` 新增 `intent` 键（dictionary/fallback/audio/npc/combat）+ 占位路 `placeholder`/`message` 键；前端渲染按 intent 分支——dictionary 照旧显示依据区（references 可能为空数组=列举型回答）、fallback 不显示依据区、placeholder 显示 message 作占位提示（⛔ 不作错误态）；分类是静默前置步（不进 SSE、不写任务缓冲、不发 progress），用户可见流仍从 thinking 开始；schema.d.ts 未变（SSE 载荷不在 OpenAPI 模型内）。
- **Day6+ 三路实装接口（D4R2）**：`resolve_route` 的三个占位分支（PlaceholderRoute）填真实实现即可（audio→曲库检索、npc→NPC 会话、combat→战斗辅助），RouteOutcome 三型形状与事件链零改动；如新增 done.result 字段属该轮申报事项。
- **R4 检索调试区交接（D4R2）**：alias 通道仅接 console 链（`search_console_knowledge` 内部第一步）；`/api/retrieval/search` 原样未动；R4 若要开放直接复用 `entities.resolve_entities` + `alias_channel_hits`，保持 `channel="alias"` 取值。
- **openapi 描述字符串旧文案（D4R2 待漂移轮）**：`/api/console/chat` 的 description 仍写「终局 done.result.references 带知识库依据」未提 intent/placeholder——改它破坏零漂移基线故本轮未改；在允许漂移的轮次（R4/D7）顺带更新。
- **双模板登记表方案（D4R2 裁定）**：D4R1 冻结表 `TEMPLATE_PLACEHOLDERS` 原样 + 新模板登记 `D4R2_TEMPLATE_PLACEHOLDERS` + 加载/渲染统一走 `ALL_TEMPLATE_PLACEHOLDERS`（校验强度一致）；test_d4r1_contracts.py 原样通过 = 「冻结表不动 vs 新模板登记」互斥解除。
- **alias 匹配口径（D4R2 实装细节）**：主规则=别名中/英文（大小写不敏感）出现在 query 中取较长者；次规则=jieba 词（≥2 字与 FTS 同源）是别名中文名前缀且附加 ≤2 字，**仅当主规则整次查询零命中才启用**（防「火球术」被「火球项链」稀释）；排序=匹配长度↓→别名词长↑→行 id↑；同 (target_rel_path, anchor) 去重、≤3 实体；单字别名不入通道；取块优先级=标题路径命中（锚点级）>块首行>正文>退该 doc 最小序号块；doc_id 与 `app.core.ingest.doc_id_for` 逐字节一致（测试锁死）；titlePath 取块级 heading_path（锚点级直达）。
- **spell_meta 实测列值（D4R2 真库勘察）**：level=中文「戏法/一环…九环」；school=裸名「塑能/咒法/…」；classes=空格分隔单字缩写（法/术/锁…DISTINCT 十值，2024 名「魔契师」→锁）；SQL 整词匹配 `(' '||classes||' ') LIKE '% 法 %'`；环阶 int→中文标签（越界→显式零命中文案）；学派剥「学派/系/派」后缀后 `school=?`；WHERE 只拼非空字段、`ORDER BY id LIMIT 150` + COUNT 单取 total（截断显式标注）；行格式「法术名（英文）— 环阶 · 学派 · 施法时间 · 来源书」+ 头行来源注记。
- **⚠️ staging 静默空库坑（D4R2 新发现，已修复锁死）**：alias/列举分支若先连接后校验资产，会在 CURTAIN_DATA_DIR staging 分支下**静默造出空库**并把资产缺失伪装成零命中——已改 alias 入口与列举分支前置 `_require_global_corpus()`，`test_console_chat_missing_corpus_streams_error` 锁死；教训=「显式校验资产存在」必须先于任何 db_connect。
- **deepseek-flash 关键契约轮战绩（D4R2）**：17.5 分钟一次过零提前收话零事故（D1R2~D4R2 连续一次过；对照 kimi-k3 病史 9 次）；分类用非流式 chat() max_tokens=2048，四路 LIVE 分类全对（含口语化「扔火球」判 dictionary、闲聊判 fallback、点歌判 audio）。
- **D4R4+ 契约基线（D4R3 起）**：gen-api 零漂移对照 openapi=`54F7105FE5F0` / schema=`F469D304C646`；build 对照改**三 chunk**：主 274.23kB + play 15.31kB + settings 42.85kB（路由拆分后主 chunk 不再独含全部页面，旧 308.84kB 单值基线废止）；`PROFILE_NOT_FOUND`/`PROFILE_BUSY` 常量在 api/modules/system.py 模块内（不进 core/console/error_codes.py——仅 system HTTP 面消费、core 无消费方，引擎申报理由已核可）。
- **D5 交接（D4R3）**：档案级 store 失效信号 = `profilesStore.epoch` 递增——备团页上传/模组库/NPC 列表实装后复用 `ensureProfile((activeProfile, epoch))` 同款模式全量重取；全局 settings store 与 backend poller ⛔不接 epoch（PRD L80 全局数据不随档案切换变化）。
- **D7 交接（D4R3）**：NPC 窗口可直接复用 `MessageBubble`（含思维链折叠块）/ references 依据区 / `console-core.ts` 的 SSE reducer 形状与 session 映射；红告警弹窗 `api-alert-dialog.tsx` 同为可复用件。
- **第一期 session 口径（D4R3 定案）**：单档案单 canonical `save/<档案>/console/session.json`（无多会话 UI、⛔无客户端 sessionId）；进程中途崩溃丢当轮；error 轮不落盘；aborted 落已生成部分并标 aborted=true；写入路径用任务创建时 params.profile 快照（防中途切档案串台，test_console_session 锁死）。
- **R4 检索调试区交接不变（D4R3）**：/api/retrieval/search 原样未动；alias 通道仍仅接 console 链；R4 若开放直接复用 entities 两函数保持 channel="alias"。
- **「火球术」检索断言口径（D4R4 S3 裁定，扩展 D4R1 先例）**：法术详述页 titlePath 按环阶分组（「玩家手册2024 > 法术详述 > 3环」），**永不含「火球」二字**——「Top-1 titlePath 含火球」类断言必假失败。DB 铁证：Top-3 命中页 chunk 21994 正文以「火球术｜Fireball 三环 塑能（术士、法师）」开头=正确页；Top-1 深狱炼魔（天生施法含火球术）/Top-2 珍稀装饰品（火球类魔法物品页）均为合法内容命中（全库 171 块含「火球术」，怪物/物品页远多于法术页，RRF 排序天然置顶它们）。**权威门槛=retrieval_check 28/28 的 Top-3 目标页命中**；后续 LIVE 断言应写「Top-3 含法术详述页」或「hits 非空+五键齐」。
- **⛔ L1 pytest 复跑勿注入 CURTAIN_RESOURCES_DIR（D4R4 新坑）**：注入后 33 假失败（检索相关测试的 staging/tmp 分支被真库抢占）；RESOURCES_DIR 仅 LIVE 脚本与 in-process 检索/裁定脚本需要注入。柴郡侧 basetemp 每轮换新后缀（本轮 cheshire-d4r4 污染→换 cheshire-d4r4b）。
- **D5 交接（D4R4）**：vault store 的 endpoint 表单/probe 状态机模式可复用于备团页；档案级失效继续走 profilesStore.epoch（检索调试结果已接 epoch 重置）；settings store 已无 llm/llmKeyDraft 形状（迁 vault，单一内存 owner）——⛔勿再往 settings.ts 加 Key 草稿。
- **D7 交接（D4R4）**：vault 页 API 管理错误态与开团页红告警弹窗（api-alert-dialog.tsx）可互链；vault-core.ts 的 PROBE_ERROR_TEXT 五码文案与 errors.ts 口径一致可直接复用。
- **Day6 占位（D4R4）**：全局预设 NPC 库区块仅留占位说明（⛔无上传立绘/删除/json 导入入口）；检索调试区 scope=npc 显示「Day 6 实装」占位文案。
- **M2 收官基线（D4R4 起）**：build 对照=**五 chunk**（主 272.61kB / play 15.35kB / settings 16.99kB / vault 29.05kB / radio-group 25.87kB）；gen-api 零漂移对照仍 54F7105FE5F0/F469D304C646；smoke 基线五件 27+24+8+19+47=125 断言；本地 tag `m2-knowledge-engine`（=D4R4 commit dbb1eb3；Day1~4 累计 15 轮）。
- **_sqlite_failure 解包口径（幕间包A 例外修复，T-108 锁死）**：全局库垃圾字节 → sqlite-vec 初始化阶段底层 sqlite3.DatabaseError 被 db 连接层包成 RuntimeError；knowledge.py 六个 catch 点统一走 `_sqlite_failure()`：isinstance sqlite3.Error 直取 / RuntimeError 且 `__cause__` 为 sqlite3.Error 才解包 / 其余原样上抛（⛔ 不吞环境级 RuntimeError）。后续检索面新增 catch 点复用该函数，⛔ 勿再裸写 `except sqlite3.Error`（会漏连接层包装形态）。
- **幕间包B已并入包A（2026-09-30）**：唯一 fail 修复 + S1/S2/S3/S5 补测试本就是包A提交门（pytest 全绿）的前置条件，同轮同 commit 落地；待办档 A、B 两包同批销账，⛔ 勿再单开包B轮。
- **contracts.py 单一出处（幕间包D，T-110~T-112 锁死）**：`backend/app/api/contracts.py` = HTTP 错误机制唯一出处（ApiErrorResponse / ApiError / error_response / describe_request_error / ContractApiRoute + ERROR_CODE_CONFIG_INVALID canonical 定义）。**D5 新 api 模块接入姿势**：import contracts，写 `ContractApiRoute` 薄子类声明 `validation_error_codes`/`default_validation_error_code` + 按需开 `handle_profile_required`/`handle_session_corrupt` 开关，⛔ 不再复刻六件套；`ApiErrorResponse` ⛔ 勿从 system.py 取（已无 re-export，防双源测试锁死 `assert not hasattr(system, "ApiErrorResponse")`）。异常捕获顺序固定：ApiError → 422 → ProfileRequired → SessionCorrupt → ConfigCorrupt（特定先于通用，改动须过 T-112 接线审计口径）。
- **gpt-6 攻坚轨点火工具（幕间包D 首用验证）**：workspace `tools/run_codex_gpt6_fresh.ps1`（= run_codex_fresh.ps1 心跳范式 + 代理探活失败 exit 90 硬终止无回落 + --profile gpt6 + CODEX_HOME 守卫 + stdin 投喂任务卡）；detached marker waiter 复用 wait_codex_exit_d4r1.ps1 换参数。首航战绩：gpt-6-sol 11.4 分钟一次过零事故（00:38:43 点火→00:50:04 DETECTED_EXIT），六节总结完整，纯重构轮 501 passed 零漂移。

- **D5 消费口径（幕间包F，T-113~T-115）**：法术列举路正常／零行／筛选无法执行三分支的 `done.result.references` 恒恰 1 条四键来源；`docId="spell_meta"` 是结构化表的稳定合成 id，**勿当真实文档 id** 做文档跳转。titlePath 含《5E万法大全》法术属性表与筛选条件，score=1.0 是固定展示值，非检索分；前端既有依据区可直接消费。
- **D5R1 存储口径（新，勿回归）**：全局预设 NPC 库落 `<data_dir>/presets/library.json`（索引 + 人物元数据，**唯一真相源**，camelCase）+ `<data_dir>/presets/portraits/<characterId>.<ext>`（立绘）。characterId = seed 固定可读别名（如 `race-elf`）/ 导入 `uuid4().hex`，两者都满足 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`（⛔ 不含点号 → 立绘文件名天然不可穿越）；**建库后 ⛔ 不补种**（删除人物永久生效、重启不复活）。⛔ 不进 `save/<档案>/`（PRD §1.6 L80 全局数据）。
- **D5R2 交接（备团页右下「预设 NPC 库」使用侧只读）**：只读消费 `GET /api/presets/library`（三组 + 人物 `{id,name,group,builtin,hasPortrait,description(摘要 ≤160 字),note,source,importedAt}`，⛔ 无立绘字节）；立绘用 `GET /api/presets/{characterId}/portrait` 直接作 `<img src>`（前端 `apiUrl(portraitPath(id, revision))` 拼基址 + `?v=` 版本号绕缓存）。全局数据 ⛔ 不接 `profilesStore.epoch`。
- **D6 交接（NPC 装配「代入预设:XX」消费接口）**：人物人格全文在 core 索引里 —— `preset_library.load_library().find_character(character_id).card`（chara_card_v2 `data` 常用字段原样保留：name/description/personality/scenario/first_mes/mes_example/creator_notes/system_prompt/post_history_instructions/alternate_greetings/tags/creator/character_version）。本轮 HTTP 面只透摘要；D6 需全文时建议新增只读端点或直接走 core（⛔ 别让前端解析 library.json）。
- **fsatomic 新增 `atomic_write_bytes`（D5R1，白名单越界已申报）**：与文本版同口径（mkstemp + fsync + os.replace）；立绘落盘唯一入口，⛔ 勿在别处复刻第二份 `os.replace`。文本原子写与既有调用点逐字节未动。
- **立绘换格式写入顺序（D5R1 实锤，测试锁死）**：必须「先原子写新扩展名文件 → 再清旧扩展名 → 最后更新索引」。反过来（先删旧再写新）在写失败时留下「索引说有立绘、文件却没了」的错位（`test_presets_core.py::test_portrait_atomic_write_failure_keeps_old_file` 锁死）。
- **注释里的 `/*` 会打穿前端冒烟的注释剥离（D5R1 实锤）**：`frontend/scripts/smoke-*.mjs` 用 `/\/\*[\s\S]*?\*\//g` 剥块注释，注释正文若写 `/api/presets/*` 会被当成块注释起点并吞掉后续大段代码（表现为静态断言「找不到错误码」的**假失败**）。⛔ 注释里别写 `/*` 序列（本轮 errors.ts 已改文案）。
- **apply_patch 完全失效第三连（D5R1 复证 D3R3/D4R1）**：`apply_patch` 连最小 hunk 都报 `Failed to write file` → 全部写入走 PowerShell `[IO.File]::WriteAllText`（UTF-8 无 BOM）+ `[regex]::Matches().Count` 锚点唯一性校验后 `.Replace`。⚠️ 锚点带 `§` / 全角标点时，缩进空格数必须按 `[IO.File]::ReadAllText` 实测（本轮 `  架构文档 §五` 实为 2 空格，按 3 空格写必 mismatch）。
- **D5R1 build 未触发 EPERM**：本沙盒 `pnpm --dir frontend build` 一次通过（6.04s），chunk 数字见 T-126；L1 可复跑复核（预期 vault 增大、其余基本不变）。
- **D5R1+ 契约/build/smoke 新基线（本轮起，替代 M2 收官基线）**：gen-api 零漂移对照 openapi=**`FFDE016237A6`**（73051B）/ schema=**`254D96252D7B`**（67122B）；build 对照=**五 chunk**：主 **274.32** / play **168.08** / settings 16.99 / vault **40.51** / radio-group 25.87 kB（+ jsx-runtime 42.16、card 1.66、chevron-right 0.17 小 chunk）；smoke 基线=**六件**：既有五件 128 口径（8+27+24+20+49）+ `smoke-presets` **48**；pytest 基线 **584 passed**。
- **⚠️ CURTAIN_RESOURCES_DIR 真身路径（D5R1 LIVE 实测）**：= **`<仓库根>\resources`**（`D:\Projects\curtain-dm\resources`），⛔ 不是 `backend\resources`（不存在）；LIVE/实机自起服务双注入时按此路径。
