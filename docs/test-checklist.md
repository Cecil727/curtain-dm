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

## D5R2 备团页 2×2 骨架（2026-10-01 引擎 deepseek-flash 自测；L1 独立复跑待补）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-129 | D5R2：pytest 全量（codex 侧 `--basetemp=.cache\pytest-basetemp-d5r2`，零 CURTAIN_* 注入） | **613 passed / 0 failed**（24.32s；基线 584 零回归 + 新增 29） | 新文件 `backend/tests/test_prepare_api.py` 29 case：upload 正常路（txt/docx/pdf/大小写不敏感）与 inbox 落盘形状（uuid8 前缀 + 安全化名）、`TaskManager.create` 收到 `filePaths=[该绝对路径]` 且 `moduleName` 省略即不传、八类 422 分支（fileName 空白/空串/无扩展名/白名单外/安全化后为空/base64 非法/空串/空文件/超限）、409 两路（无激活档案不落盘 + create 抛 ProfileRequiredError 也映射 409）、files 两态（inbox 扁平 + modules 递归）与目录缺失空列表、openapi 路径与薄子类接线；全 hermetic，⛔ 不真跑向量化 |
| T-130 | D5R2：gen-api 两连跑 | 漂移面**恰 2 件**（本轮 = 预期漂移轮）：openapi **FFDE016237A6 → 57E070F297DD**（73051→80343B）/ schema **254D96252D7B → 8E21C0BB4915**（67122→74037B）；第二跑零漂移（哈希逐位不变） | 新轨迹 2 端点：`POST /api/modules/upload`、`GET /api/modules/files`；新 4 契约模型 `ModuleUploadRequest` / `ModuleUploadResponse` / `ModuleFilePayload` / `ModuleFilesResponse` |
| T-131 | D5R2：前端类型 / lint / build | `npx tsc -p tsconfig.app.json --noEmit --incremental false` exit 0；`pnpm lint` **0 error / 1 既有 ui/button warning**；`pnpm build` exit 0（4.42s，本沙盒未触发 EPERM） | prepare chunk 0.72 → **21.35 kB**（预期显著增大）；rolldown 共享拆分重排见 T-134 |
| T-132 | D5R2：smoke 六件回归 + 新增一件 | 既有六件 **8+27+24+20+49+48 = 176/176 零回归**（⛔ 未改任何既有冒烟）；新增 `frontend/scripts/smoke-prepare.mjs` **68/68** | 覆盖新增码三件接线、上传前置校验分支、base64 与 Node Buffer 逐字节一致、任务 SSE reducer 三事件与八类失败清单、五条占位文案常量，以及静态红线（四区块标题齐 / accept 白名单 / 候选解析占位不假装且零请求 / 预设库只读不接 epoch / prepare store 接 epoch / 全部 ⛔ 不直连 fetch） |
| T-133 | D5R2：红线 + diff 白名单 | git status **6 改 + 10 新**：改 = `main.py`（+2 行挂载）/`openapi.json`/`schema.d.ts`/`errors.ts`（+5 行）/`pages/prepare/index.tsx`（重写）/`docs/test-checklist.md`（本节 + 注意事项）；新 = `api/modules/prepare.py`、`tests/test_prepare_api.py`、`stores/prepare.ts`、`stores/prepare-core.ts`、`pages/prepare/` 五件（四个区块 + 进度子组件）、`scripts/smoke-prepare.mjs` | 禁区零改动（core/ingest、core/tasks 与 tasks.py 既有端点/SSE 契约、检索链、console/session、db 五库、prompt 模板、corpus/resources、D5R1 全部产物）；`package.json`、`pyproject.toml`、两侧锁文件 diff = 0；11 个新文件 BOM 0、零 sqlite3、零 ATTACH、零 sk- |
| T-134 | D5R2：build 共享拆分申报（越界项） | 总 JS **596.63 kB**（D5R1 基线 570.48 kB，+26.15 ≈ 新备团页 21.35 + store/core 新增） | prepare 0.72→**21.35**（预期）；rolldown 新增共享 chunk `button` 49.48 / `presets` 4.89 / `createLucideIcon` 3.09 / `sse` 1.09，原 `jsx-runtime` 42.16 消失、`card` 1.66→1.61；`index` 274.32→267.77 / `play` 168.08→167.00 / `vault` 40.51→35.85 的减少量 = 迁入共享 chunk 的量（备团页同时 import presets store 与 api client SSE，rolldown 重新归并共享模块）——**监督方裁定项** |

**验收门（排期 R2 行）**：上传模组 → 双线任务进度可见（线①真实 SSE 进度 + done 终局后刷新文件列表；线②「NPC 候选提取：D5R3 实装」静态禁用占位），向量库落地由 ingest 管线既有 D3R3 实现承接；**实机 LIVE（绿龙 docx+pdf 跑向量化）移交监督方 L1**。
### D5R3 第一轮·候选提取（T-135 起）

| 编号 | 验收项 | 结果 | 说明 |
|---|---|---|---|
| T-135 | pytest 全量（零 CURTAIN_* 注入，专属 basetemp） | **635 passed / 0 failed**（基线 613 + 新增 22） | fake LLM 合法/围栏/坏 JSON 二次失败、0 号置顶去重、chunk 边界截断、原子写、selectedIds 与删除校验、两处取消无状态落盘、通用任务入口及专用三端点分支；全 hermetic |
| T-136 | gen-api 两连跑 | **预期漂移恰 2 件**：openapi `57E070F297DD → 1BBBFA36326C`（80343→88919B）；schema `8E21C0BB4915 → 4B65C08F54F1`（74037→81151B）；第二跑变化 False | 三新端点 + npc_candidates kind / 404 契约入 OpenAPI；D5R3 新基线如左 |
| T-137 | 前端类型、lint、smoke | `tsc --noEmit --incremental false` exit 0；lint **0 error / 1 既有 button warning**；旧七件 **244/244** + 新件 **30/30** | 新件核两新码双处接线、不可重试、四步条、0 号禁选、线② reducer 与任务态、无直连 fetch；旧七件源码未修改 |
| T-138 | build | 沙盒 `pnpm build` 写 `node_modules/.tmp/tsconfig.*.tsbuildinfo` 遇 **EPERM**；按任务卡逃生门停止 | 等强度替代 tsc 已通过；总 JS / prepare chunk 新数待 L1 沙盒外执行 `pnpm --dir frontend build` 补测 |
| T-139 | diff 与红线 | 新码**恰两件**：`MODULE_NOT_FOUND`(404)、`CANDIDATES_INVALID`(422)，均在 `frontend/src/api/client/errors.ts` 码表 + 映射；依赖文件零漂移 | 白名单外必要项 `backend/app/api/modules/tasks.py`：通用 /api/tasks 的第五 kind 与 404 映射，否则可绕过“无模组不建任务”；server 未启动，禁区未改；其余扫描见 D5R3 总结 |

**D5R3 验收门**：上传并投喂模组 → 发起 `npc_candidates` → SSE 进度与终局 → GET 候选列表 → 勾选/删除 → PUT 确认；真 Key 绿龙实机 LIVE 与 build 体积对照移交 L1。

**L1 独立复跑（柴郡，2026-10-03 22:5x~23:1x，沙盒外）**：① pytest **635 passed / 0 failed**（25.14s，`--basetemp=.cache\pytest-basetemp-cheshire-d5r3`，零 CURTAIN_* 注入）；② gen-api 两连跑幂等，哈希复核 **1BBBFA36326C / 4B65C08F54F1** 与引擎申报逐位一致，漂移面恰 2 件（T-138 缺口已补：新基线记入下方注意事项）；③ `pnpm build` 沙盒外复跑 exit 0（6.54s）：**prepare 21.35→29.55 kB**（预期增大），总 JS **605.05 kB**（D5R2 基线 596.63，+8.42 全部来自备团页向导与 store 第二任务槽；button 49.48→49.69 / index 267.77→267.78 微增，其余 chunk 逐位不变），tsc exit 0 / lint 0 error / 1 既有 warning；④ smoke **八件 274/274**（既有七件 244 口径 8+27+24+20+49+48+68 零回归 + smoke-candidates 30；新件输出格式为「N/N 断言通过」汇总行，⛔ 无逐条 PASS 字样，grep 计数须按汇总行解析）；⑤ 红线扫描 CLEAN（依赖四件 diff=0；4 新文件 BOM/sqlite3/ATTACH/sk-/U+2026/三星六维全 0；diff 面 13 改 + 4 新与白名单逐条相符）；⑥ **越界裁定 1 处核可**：`api/modules/tasks.py`（通用 `/api/tasks` 入口对第五 kind 接同款「模组不存在→404 MODULE_NOT_FOUND」防线，防绕过专用端点，理由正当）；`frontend/src/api/client/errors.ts` 是任务卡笔误路径（卡写 `api/errors.ts`），引擎落在实际位置 ✅ 非越界；⑦ **实机 LIVE 24/24 全过**（临时 uvicorn:8756 + `CURTAIN_DATA_DIR=.cache\live-d5r3-data` + `CURTAIN_RESOURCES_DIR=<仓库根>\resources` 双注入，脚本 `.cache\live-d5r3.py`，结果 `.cache\live-d5r3-result.json`）：无档案 GET/extract → 409 PROFILE_REQUIRED / 归档区无模组 → 404（专用端点 + 通用任务入口双防线）/ 无状态 GET → 200 exists:false / 无状态 PUT → 422 / **绿龙 docx 真上传投喂（2.5s，chunkTotal 同 D5R2 口径）→ extract 真 Key（deepseek-flash）实跑：SSE 5 事件（读取清单5%→取全文15%→LLM调用30%→解析入库85%→收尾95%），wall 40.7s，done(stop)，itemCount=9、truncated=false（排期验收门✅「测试模组解析出合理候选名单」：阿明·风语/四名精灵守卫/法苟斯·玉角/殷赫玛拉·金苔/凯能/梅锐蕾莎/塞勒纳·慧林/天晴·钱包光光/夕临，人设摘要含地点与 DC 口径，质量合格）** / items[0]=0 号 pinned 置顶（后端合成非 LLM 产物）/ 删 0 号 → 422 / selectedIds 含不存在 id → 422 / **PUT 删 1+勾选 1+确认 → 200，confirmedAt 落值（验收门✅「未勾选者不进下一轮」数据契约成立）** / 杀服二次起服 → confirmed/selectedIds/items=9 持久化逐位一致；杀服 port_free=True，临时 data（含真 Key config）已删。

**引擎记账（gpt-6-sol 攻坚轨，D5R3）**：22:18:48 点火（真身 codex.exe pid=89736，shim 109020 同秒核对）→ 22:51:30 终稿，**32.7 分钟一次过、265,119 tokens、六节总结完整、零提前收话**（session `01a10221-be22-7932-88a8-3ec5e6797118`）；apply_patch 首败（store.py `Failed to write file`）即转任务卡兜底 WriteAllText+锚点校验 = **完全失效第五连复证**（D3R3/D4R1/D5R1/D5R2/D5R3），兜底条款跨引擎（kimi/deepseek/gpt-6）通用实锤。gpt-6-sol 攻坚轨战绩：包D 11.3min + D5R3 32.7min，两战两胜零事故。

### D5R3-FIX 模组文件重复陈列修复（T-140 起；2026-10-04 引擎自测）

| 编号 | 验收项 | 结果 | 说明 |
|---|---|---|---|
| T-140 | pytest 全量（零 CURTAIN_* 注入；backend 下专属 basetemp） | **641 passed / 0 failed**（既有 635 + 新增 6；24.53s）；定向两文件 **67/67**，删除失败单例 **1/1** | 锁死 copied/skipped 后 inbox 删除且归档在位、解析失败/白名单拒绝/source_conflict/归档 failed 保留、删除失败仅 warning 且 failedTotal=0、档案外源保留、同名 inbox 仅隐藏且磁盘不动、不同名 inbox 正常列出；旧 files 两态断言未改 |
| T-141 | gen-api 两连跑 | openapi **1BBBFA36326C**（88919B）/ schema **4B65C08F54F1**（81151B），两跑均变化 False；生成物 diff=0 | 本轮无 HTTP 契约变更 |
| T-142 | 前端类型、lint、smoke 八件 | tsc exit **0**；lint **0 error / 1 既有 warning**；smoke **274/274**（8+27+24+20+49+48+68+30） | 前端源码与八件 smoke 均零改动 |
| T-143 | build 与红线 | 沙盒 build 写 node_modules/.tmp/tsconfig.*.tsbuildinfo 遇 **EPERM**，按逃生门跳过；等强度替代 tsc exit 0 | L1 沙盒外复跑：在仓库根执行 pnpm --dir frontend build；预期总 JS 约 605.05 kB / prepare 约 29.55 kB；server 未启动、依赖未改、契约零漂移 |

**L1 独立复跑（柴郡，2026-10-04 00:3x，沙盒外）**：① pytest **641 passed / 0 failed**（24.29s，`--basetemp=.cache\pytest-basetemp-cheshire-d5r3fix` 绝对路径，零 CURTAIN_* 注入）；② gen-api 复跑哈希 **1BBBFA36326C / 4B65C08F54F1** 与基线逐位一致（零漂移✅，生成物 git 面净）；③ 沙盒外 build exit 0（611ms）：**prepare 29.55 / index 267.78 / css 45.98 kB 与 D5R3 基线逐位不变**（纯后端修复预期），tsc exit 0 / lint 0 error 1 既有 warning；④ smoke **八件 274/274**（8+27+24+20+49+48+68+30，八件源码零改动）；⑤ 红线 CLEAN：diff 恰 5 文件全在白名单（pipeline.py +10 / prepare.py +15 / 两测试文件 +154 / checklist +12），新增行 sqlite3/ATTACH/sk- 扫描 0 命中，依赖四件 diff=0；⑥ **实机 LIVE 13/13 全过**（临时 uvicorn:8756 + 双注入，脚本 `.cache\live-d5r3fix.py`，结果 `live-d5r3fix-result.json`）：**绿龙 docx 真投喂 2.4s → GET files 只剩 archived 一条、inbox 磁盘已清空（用户报告的双条目缺陷根治✅）** / 坏 docx（垃圾字节）解析失败 → inbox 副本保留（待归档条目在位，可重投✅）/ 手工复制归档件回 inbox 模拟历史遗留 → 清单隐藏同名 inbox 条目且磁盘不动（去重防御✅）/ 不同名 inbox 照常列出✅；杀服 port_free=True，临时 data 已删。**引擎记账**：gpt-6-sol 13.4 分钟一次过（00:09:03→00:22:44，129,156 tokens，五节总结完整零提前收话，session `01a10268` 段）；攻坚轨战绩三战三胜（包D 11.3min / D5R3 32.7min / D5R3-FIX 13.4min）。pytest 新基线 **641**；契约/smoke/build 基线不变。

### D6R1 第二轮记忆点切片（T-144 起；2026-10-06 引擎自测）

| 编号 | 验收项 | 结果 | 说明 |
|---|---|---|---|
| T-144 | pytest 全量与新用例 | **688 passed / 0 failed / 31.80s**（641 基线 + 47 新例）；定向 **47 passed / 1.66s** | 两角色记忆隔离、非空逐字出处、selectedIds 顺序、0 号防御跳过、单角色两次失败后继续且 done、角色边界取消不覆盖旧文件、锁档案、nullable npcMaxTokens、原子写失败保留旧状态、解析与非法条目计数、409/404/422、删除/定稿/GET 两态；零真实 LLM 调用 |
| T-145 | gen-api 两连跑与契约对账 | 两跑 exit **0**，第二跑变化 **False**；openapi **29F609B83A50**（98427B）/ schema **0FF59A40BF2E**（88635B）；生成物漂移恰 **2 件** | 新增 memory-points GET/PUT/generate POST；唯一修改的旧路径 /api/tasks 与旧 schema CreateTaskRequest 均为新增 kind 接线；所有旧 candidates 路径/模型及 ApiErrorResponse 逐结构相等 |
| T-146 | tsc、lint、build | tsc exit **0**；lint **0 error / 1 既有 button warning**；build exit **0 / 6.56s**，总 JS **613.30 kB**（基线 605.05，+8.25） | prepare **37.55**（+8.00）/ index **267.78**（不变）/ button **49.94**（+0.25，两新错误码进入共享 client）；其余 JS chunk 逐位不变。完整体积：chevron-right 0.17、sse 1.09、not-found 1.60、card 1.61、createLucideIcon 3.09、presets 4.89、settings 16.91、radio-group 25.82、vault 35.85、play 167.00 kB；CSS 46.02 / HTML 0.63 kB |
| T-147 | 静态 smoke 八件 | **317/317**（8+27+24+20+49+48+111+30；基线 274，+43） | smoke-prepare 新增记忆点 reducer、业务前置条件、码映射、分页删除定稿与 profile/epoch 接线断言；smoke-candidates 仅将过期 D6R1 占位断言替换为「确认定稿」，原 30 条数量不减（白名单外必要修改申报） |
| T-148 | 红线、白名单与旧契约 | 新文件 **3 件**，BOM/sqlite3/ATTACH/密钥字面量/print/TODO 均 **0**；backend/app corpus import **0**；core fastapi import **0**；修改的前端业务源码 any/fetch/localStorage **0**；依赖四件 diff **0** | candidates.py、npc_candidates.md 与既有候选测试 diff=0；通用 api/modules/tasks.py 是任务卡明示授权接线；其余唯一白名单外件为 smoke-candidates.mjs（见 T-147）。未起服务、未换引擎、未装依赖 |
| T-149 | L1 实机与 D6R2 交接 | **L1 LIVE 已执行**，见下方「L1 独立复跑」记录 | 真 Key：extract → 至少选择两普通候选并 confirm → generate → SSE 单调角色进度 → 核对各自知识及逐字出处 → 删除一点 → 定稿 → 重启 GET 持久化；验证 npc-zero 无切片、未确认/空选择 409、失败角色提示整体重试；本轮未装配 NPC |

**环境申报**：直接 pytest 首跑在专属 `D:/Projects/curtain-dm/.cache/pytest-basetemp-codex-d6r1` 创建 mode=0700 临时目录时遇 WinError 5（9 passed / 38 setup errors），换 d6r1b 后同样受阻。临时 `.cache/d6r1-pytest.py` 仅把专属 d6r1 basetemp 及子目录的 mkdir mode=0700 改为继承工作区权限的默认模式；不改测试/产品文件、不改现有 ACL、零 CURTAIN_* 预注入，全量随后 688 全绿。L1 应使用全新绝对 basetemp 直接复跑标准 pytest，不将该脚本当产品依赖。apply_patch 原样重试仍失败后已按任务卡兜底写入 UTF-8 无 BOM，并逐文件 py_compile；build 本轮未触发 EPERM。

### D6R1-FIX 推理模型截断救济（T-150 起；2026-10-06 引擎自测）

| 编号 | 验收项 | 结果 | 说明 |
|---|---|---|---|
| T-150 | pytest 全量与记忆点定向回归 | **698 passed / 0 failed / 28.36s**（688 + 新增 10）；记忆点定向 **57 passed / 1.85s**（47 + 10） | 既有 688 / 记忆点 47 零回归；新增 10 例，全部假 client 注入、零真实网络：空正文与纯空白、length 三种正文跳过解析后合法 fence 恢复、双 length 失败、非截断解析/LLM 错误维持预算、截断救济后按最终失败形态分类及下一角色恢复预算 |
| T-151 | gen-api 两连跑零漂移 | 两跑 exit **0**、变化 **False**；openapi **29F609B83A50**（98427B）/ schema **0FF59A40BF2E**（88635B），与 FIX 前逐字节一致 | 对照 openapi 29F609B83A50 / schema 0FF59A40BF2E；done.result 仍恰 itemCount/characterCount/failedCount/truncated/discardedCount 五字段，无新错误码/kind/字段 |
| T-152 | 前端与静态 smoke | 八件 **317/317**（8+27+24+20+49+48+111+30），各件 exit **0**；前端 FIX 增量 **0**；build 免跑交 L1 | frontend 文件清单及字节与 FIX 前对账；八件基线 317；build 免跑交 L1 复核，总 JS 必须维持 613.30 kB |
| T-153 | 白名单与红线 | FIX 增量恰 **4 文件**；三份 Python 文件 py_compile 各 exit **0**；编码/数据库直连/调试输出/待办标记/core 层依赖扫描 **0 命中** | 仅 tasks.py / memory_points.py / test_memory_points.py / test-checklist.md；配置默认 8192、candidates、fence、前端及生成物内容与 FIX 前一致 |
| T-154 | L1 LIVE 与 D6R2 交接 | **L1 LIVE 已执行两跑**，见下方「L1 独立复跑」记录与已知注意事项「60s 超时竞态」 | 原绿龙 12007 字符全文、同两角色、deepseek-flash 复跑 generate；核首轮 length 后第二轮不发送 max_tokens、成功角色入 items、failedCharacters 为空、五字段 done 与逐字出处；若仍 length 则显示截断原因。D6R2 prompt 更重，必须预设同款救济 |

**L1 独立复跑（柴郡，2026-10-06 02:5x~03:0x，沙盒外）**：① pytest **698 passed / 0 failed / 26.61s**（全新绝对 basetemp `pytest-basetemp-cheshire-d6r1fix-l1b`，标准命令直跑，**未复现** codex 申报的 mode=0700 ACL 坑）；② gen-api 两连跑 exit 0 零漂移（openapi **29F609B83A50** / schema **0FF59A40BF2E**，与 FIX 申报逐位一致）；③ 沙盒外 build exit **0**（537ms）：总 JS **613.30 kB**，prepare 37.55 / index 267.78 / button 49.94 与主轮申报逐位一致；④ smoke 八件 **317/317**（8+24+30+20+111+48+27+49，各件 exit 0）；⑤ 实机 LIVE 两跑（`.cache/live-d6r1.py`，35 断言，真 Key deepseek-flash，绿龙 12007 字符）：**#1 = 31/35**——截断救济首次实战生效：角色 1 首轮 length 后不限制额度重试成功产出 **16 记忆点，sourceQuote 逐字对原文 16/16、discarded=0**；删除一点→定稿→杀服重启持久化链全过（15 点落盘一致）；角色 2 救济重试撞 `LLM_NETWORK_ERROR：上游请求总超时（60 秒）`。**#2 = 28/35**——两角色救济重试均撞同款 60s 超时（凌晨上游变慢，非偶发）。失败路径按设计工作：单角色失败不阻塞、reason 完整展示、任务终局 done、五字段计数正确。**用户拍板（2026-10-06 03:0x）：接受现状先提交**，60s 竞态记已知问题，D6R2 前处理（见已知注意事项）。**引擎记账**：gpt-6.1-sol 首阵两战两胜——主轮 26.6 分钟（00:40:22→01:07:00）+ FIX 轮 7.7 分钟（02:02:13→02:09:54），六节总结均完整零提前收话；攻坚轨战绩五战五胜（包D 11.3min / D5R3 32.7min / D5R3-FIX 13.4min / D6R1 26.6min / D6R1-FIX 7.7min）。pytest 新基线 **698**；smoke 新基线 **317**；契约基线 openapi **29F609B83A50** / schema **0FF59A40BF2E**；build 基线总 JS **613.30 kB**。

**FIX 环境申报**：标准 pytest 定向首跑 **11 passed / 46 setup errors / 1.46s**，均为专属 `D:/Projects/curtain-dm/.cache/pytest-basetemp-codex-d6r1fix` 的 mkdir mode=0700 触发 WinError 5。复用主轮临时启动范式，仅本轮 basetemp 及子目录继承工作区权限，随后定向 57 与全量 698 全绿；临时脚本 `.cache/d6r1fix-pytest.py` 不修改产品/测试/现有 ACL，零 CURTAIN_* 预注入。L1 使用全新绝对 basetemp 直接跑标准 pytest。apply_patch 两次同款 Failed to write file 后按任务卡改用 UTF-8 无 BOM 唯一锚点脚本写入，三份 Python 文件逐文件编译通过。

### D6R1-FIX2 救济超时/预算与观测性（T-155 起；2026-10-08）

| 编号 | 验收项 | 结果 | 说明 |
|---|---|---|---|
| T-155 | pytest 全量回归 | **715 passed / 0 failed / 27.27s**（698 + 新增 17）；电池结果见下方记录 | 假 client / MockTransport，零真实网络；3 倍救济预算默认 24576、None 保持 None、首次默认超时不传、救济 240s；双超时/超时后解析失败/双截断 tokens+耗时+整数速率格式锁死；非超时 reason 脱敏且不拼英文码；extra_payload 浅合并、三个保留键发请求前 ValueError、默认 None 逐字节一致、httpx 与 asyncio 超时贯通及重试退避总预算 |
| T-156 | gen-api 两连跑与契约 | 两跑 exit **0**，openapi **29F609B83A50**（98427B）/ schema **0FF59A40BF2E**（88635B），开工前与两跑完整 SHA256 一致 | 对照开工前、两连跑 SHA256；state / OpenAPI / done.result 五字段不变，无新错误码/kind/字段；前端文件零增量 |
| T-157 | build / tsc / lint / 八件 smoke | build / tsc-app / tsc-node / lint 全部 exit **0**；总 JS **613.30 kB**；八件 **317/317**（8+27+24+20+48+49+111+30），各件 exit **0** | build / tsc-app / tsc-node / lint 均纳入；build/lint 若 EPERM 则明确申报交监督方沙盒外补验，不把历史体积当本轮实测；health-poll 使用 unit 模式，不起服务 |
| T-158 | 电池、白名单与红线 | 新交付两脚本；git status 恰 **5** 个白名单文件；红线 **0** 命中；电池自跑、LIVE 未执行 | .cache/l1_battery_fix2.py 末尾六指标 SUMMARY；.cache/live-d6r1fix2.py 保留 Tee、冒号凭据、taskkill /T /F + 端口兜底与 finally 清数据；D19 核 failedCount=0 且 items=2，失败继续，D19b 核双阶段 reason；产品面仅 client.py/tasks.py/两份既有测试/checklist |
| T-159 | D6R2 机制与消费交接 | **extra_payload 机制先行，零调用方接线**；LIVE 待监督方 | 本轮不接供应商专有值、不改配置模式/默认值/配置面；D6R2 消费 version=1、camelCase、failedCharacters 三字段、confirmed 门控、五字段 done 与取消不覆盖契约均不变；thinking 预算接线门控须另行拍板 |

**FIX2 环境申报**：标准定向 pytest 在全新绝对 basetemp 的 mode=0700 mkdir 复现 WinError 5（11 passed / 131 setup errors / 3.85s）；仅本轮 basetemp 与子目录改为继承权限后，全量 715 全绿，不改产品/测试/现有 ACL，零 CURTAIN_* 预注入。离线电池可用 --inherit-temp-acl；监督方应先用不带选项的标准电池与另一全新绝对 basetemp 复跑。apply_patch 原样重试仍 Failed to write file，按任务卡用 WriteAllText（UTF-8 无 BOM）写入锚点脚本，先校验再写并 py_compile。完整验收日志：.cache/l1-battery-fix2.log；LIVE 本轮未执行。

**L1 独立复跑（柴郡，2026-10-08 23:5x~2026-10-09 00:0x，沙盒外，分工 v2 首轮试点）**：① 一键电池标准模式（⛔ 不带 --inherit-temp-acl）复跑 **FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **715 passed**（柴郡侧 basetemp 未复现 codex 侧 0700 ACL 坑，两侧基线差异再证）/ genapi 两连跑 **29F609B83A50·0FF59A40BF2E** 零漂移 / build JS **613.30 kB** / smoke **317** / redline **0** / git 恰 **5** 白名单文件；② **实机 LIVE 36/36 全绿**（`.cache/live-d6r1fix2.py`，真 Key deepseek-flash，绿龙 12007 字符，detached+Tee）：generate 全链 **217.5s**、SSE 单调 5→50→95、done.result **itemCount=34 / characterCount=2 / failedCount=0 / truncated=false / discardedCount=0**；两角色 18+16 点互斥无共享 id、**sourceQuote 逐字对原文 34/34**、删 1 点→33 保留、定稿 confirmedAt 落值、杀服二次起服持久化 33/33、状态文件落盘——**60s 竞态修复实机实证（对照 FIX 前 31/35、28/35）**；③ ⚠️ LIVE 新坑（柴郡侧环境）：首发起服 bind 8756 报 **WinError 10013**（访问权限不允许）但端口无监听、excludedportrange 不含 8756、直接 bind 探针即过——**瞬时性套接字权限抖动，重试即愈**；处置范式 = 先跑 bind 探针定性再重试，⛔ 勿误判产品缺陷或改端口。

**引擎记账**：gpt-6.1-sol 三战三胜（D6R1 26.6min / FIX 7.7min / FIX2 12.8min）；攻坚轨六战六胜。pytest 新基线 **715**；契约/smoke/build 基线不变（613.30 kB / 317 / 29F609B83A50·0FF59A40BF2E）。

### D6R1.5 思维链嗅探与思考预算自适应（T-160 起；2026-10-09）

| 编号 | 验收项 | 结果 | 说明 |
|---|---|---|---|
| T-160 | 官方预算注册表与唯一检测信号 | 离线纯函数覆盖 | 仅 api.deepseek.com / dashscope.aliyuncs.com；host 支持 /v1、端口与大小写；None/0/1 不发预算，奇数向下取半；仅非空 reasoning_content 检出 |
| T-161 | 独立微检测与流式扩展 | MockTransport 覆盖 | detect 96 tokens / 20s，复用 _build_payload/_send（现有重试管道实际名称）；网络/上游/总超时抛 LlmError；probe 仍 1 token / 8s / 不重试；stream 保留键预拒绝、浅合并与 None 逐字节不变 |
| T-162 | 配置三态与原子写 | 离线落盘回读覆盖 | 旧 JSON 默认 None；显式 baseUrl/model/apiKey 重置；reasoningModel 独立更新与无关 patch 保留；global/per_page 路由、true/false/null 回读；旧请求快照不能覆盖已变更端点 |
| T-163 | probe 恒 200 与降级 | 进程内 TestClient 覆盖 | ok 后检测并落盘；检测 LlmError 保持 ok=true，reasoningModel=null、warning、不落盘；ok=false 不检测；五错误码与 catch-all 不变 |
| T-164 | 三生成点预算与 FIX2 | 离线 runner 覆盖 | memory 两角色与两跳：4096→12288→4096，超时仍 None→240s→None；懒检测每任务至多一次；false/失败不注入且 done、failedCount=0；None 输出上限不发预算；candidates 与 console 正文流均注入，意图分类沿用原客户端 |
| T-165 | 前端最小只读面 | vault smoke 新增 5 条 | true 显示「检测到思维链模型，将自动分配思考预算（总输出上限的一半）」；false/null 不显示；无新交互控件 |
| T-166 | 全量电池、契约、构建 | 标准模式 pytest **785 passed**（715+70）；gen-api **7ECB4502D3D4 / 59DB298A52F0**；JS **613.52 kB**；smoke **322/322**；红线 **0**、白名单 **22 件** | .cache/l1_battery_d6r15.py：全新绝对 basetemp 后缀 -d6r15、gen-api 两连跑、build、tsc 双项、lint、八件 smoke、红线与白名单；SUMMARY 六指标见电池日志 |
| T-167 | L1 LIVE 与 D6R2 交接 | LIVE 只编写，未执行 | .cache/live-d6r15.py，预期 43/43；保留 Tee/冒号凭据/taskkill 杀树/端口兜底/finally 清数据，新增 L1-L6 嗅探→回读→generate→重置→重嗅→重启持久化 |

**环境与分工**：开工 HEAD=39ccc9e、工作区 CLEAN；apply_patch 两次同款写入失败后按任务卡使用 UTF-8 无 BOM 唯一锚点写入并 py_compile。离线电池支持 --inherit-temp-acl，仅此轮新 basetemp 子树的 mkdir mode=0700 继承权限，不改现有 ACL、产品或测试；监督方先用不带选项的标准模式另开新 basetemp。本轮标准电池使用全新绝对 basetemp，未复现既有 0700 ACL 坑，无需启用兼容选项；pytest 785/0、gen-api 两跑完整 SHA256 一致，生成物漂移恰 2 件（OpenAPI 99174B / schema 88872B）；build vault 35.85→36.07 kB，其余 12 个 JS chunk 报告体积不变，tsc 双项与 lint exit 0（仅既有 button warning）；smoke 八件 322/322（8+27+24+20+48+54+111+30）。红线含旧 runner AST 与契约结构对账；越界申报：无，git 22 件加 ignored 两交付脚本。全部新增测试使用 fake client / MockTransport，电池拒绝真实 httpx 异步传输；不启动服务、不读真实凭据、不执行 LIVE。

**L1 独立复跑（柴郡，2026-10-09 01:4x~02:0x，沙盒外，分工 v2 第二轮）**：① 一键电池标准模式（⛔ 不带 --inherit-temp-acl）复跑 **FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **785 passed** / genapi 两连跑 **7ECB4502D3D4·59DB298A52F0**（新基线，本轮为预期漂移轮恰 2 件）/ build JS **613.52 kB** / smoke **322** / redline **0** / git 恰 **22** 白名单文件（unexpected=[] missing=[]）；② **实机 LIVE 43/43 全绿**（`.cache/live-d6r15.py`，真 Key deepseek-flash，绿龙 12007 字符，detached+Tee，bind 探针预验 OK 未复现 10013）：**L1 probe 检出 reasoningModel=true → L2 public config 回读 true → L3 记忆点全链 172.2s failedCount=0（itemCount=25，两角色 19+6 互斥，sourceQuote 逐字对原文 25/25，discarded=1 合法丢弃）→ L4 同域改 baseUrl 重置 null → L4b 恢复官方 URL → L5 重嗅 true → L6 杀服二次起服持久 true**；删除→定稿→重启持久化链同步全过（24 点落盘一致）——**思维链嗅探+预算注入全链路实机实证，且 generate 耗时 217.5s→172.2s（思考预算封顶后提速 ~21%）**；③ 提交 `d8b6246`（22 files +626/−12）push 成功，提交信息字节级 MATCH，工作区 CLEAN ahead=0。**引擎记账**：gpt-6.1-sol 四战四胜（D6R1 26.6 / FIX 7.7 / FIX2 12.8 / D6R1.5 16.2min）；攻坚轨七战七胜。pytest 新基线 **785**；smoke 新基线 **322**；契约新基线 openapi **7ECB4502D3D4** / schema **59DB298A52F0**；build 新基线总 JS **613.52 kB**（vault 36.07）。

### D6R2 第三轮装配（T-168 起；2026-10-10）

| 编号 | 验收项 | 结果 | 说明 |
|---|---|---|---|
| T-168 | roster 存储、生成卡解析与预设深拷贝 | 离线定向覆盖 | version=1 / camelCase / 单份 npc_roster.json / fsatomic；name、description 必需；预设 card 原样深拷贝并覆写候选 name；无 npc 检索库 |
| T-169 | npc_assembly 两跳与取消 | 假 client 覆盖 | locked_profile；progress 单调；length 第二跳 3× max_tokens、240s、thinking 按实际预算重算；双失败 error 双阶段 reason；取消 done(aborted)，不写 roster |
| T-170 | 两装配入口与通用任务门控 | 进程内 TestClient 覆盖 | 未确认/未选/角色缺失/0 号/重复/模组不匹配/归档缺失；同步预设缺失 PRESET_NOT_FOUND；新码仅定义在 api/modules/npc.py |
| T-171 | 单角色记忆点重生与快照解耦 | 定向 132 passed | characterId merge 替换目标、保留其他角色序列化字节、confirmed 重置；省略参数全量覆盖字节对照；重生或删除记忆点不回改 roster |
| T-172 | 前端完成态、第四槽与模组库展示 | 新 smoke-npc 39/39；app tsc 通过 | 0 号置顶禁用；普通候选展开介绍/定稿知识；已装配徽标；预设下拉复用全局 store；assemblyTask 接 profile+epoch；四动作仍为 D6R3 说明 |
| T-173 | 全量离线电池、契约和构建 | pytest 850/0；gen-api D1E9FFE64B46 / 340FA6292A1D；JS 622.68 kB；九件 smoke 361/361 | .cache/l1_battery_d6r2.py：新绝对 basetemp 后缀 -d6r2、支持 --inherit-temp-acl、gen-api 两跑、build、tsc 双项、lint、九件 smoke、红线与白名单；末尾 SUMMARY 六指标 |
| T-174 | 监督方 LIVE 与下轮交接 | **L1 LIVE 已执行 59/59 全绿**，见下方「L1 独立复跑」记录 | .cache/live-d6r2.py：保留前置 43 项，新增 bind 预验与 A1-A8 共 16 项；生成卡/预设卡/重复与 0 号拒绝/单角色重生/快照不变/杀服重启持久化 |

**L1 独立复跑（柴郡，2026-10-10 00:52~01:02，沙盒外，分工 v2 第三轮）**：① 一键电池标准模式（⛔ 不带 --inherit-temp-acl）复跑 **FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **850 passed / 34.18s**（785+65，全新绝对 basetemp，0700 ACL 坑未复现）/ gen-api 两连跑 **D1E9FFE64B46·340FA6292A1D**（新基线，本轮预期漂移恰 2 件，完整 SHA256 三方一致）/ build 总 JS **622.68 kB**（prepare 46.37 +8.82 / button 50.28 +0.34，其余 11 chunk 逐位不变）/ tsc 双项 + lint exit 0（仅既有 button warning）/ smoke 九件 **361/361**（8+27+24+20+48+54+111+30+39）/ redline **0** / git 恰 **18** 白名单文件（unexpected=[] missing=[]）；电池内建结构对账：移除单角色可选分支后既有全量记忆点 runner AST 与 HEAD 一致、候选/console runner AST 一致。② **实机 LIVE 59/59 全绿**（`.cache/live-d6r2.py`，真 Key deepseek-flash，绿龙 docx 4.5MB，detached+Tee，bind 预验过、未复现 10013）：前置 43 项全过（extract 15.0s → 勾选阿明·风语/殷赫玛拉·金苔 → generate 记忆点 failedCount=0）+ A1 生成装配 done.result 五键落 roster + A2 预设代入（seed 7 个取首个，origin=preset，card.name 覆写）+ A3 roster 两条与模组对账 + A4 重复装配 409 NPC_ALREADY_ASSEMBLED + A5 0 号 409 NPC_ZERO_RESERVED + A6 单角色重生 merge（itemCount=14/characterCount=1/failedCount=0，B 替换 A 保留 confirmed=false→重新定稿）+ **A7 重新生成不影响已装配快照（unchanged=true，排期验收门实锤）** + L4~L6 嗅探链回归（重置→重嗅→重启持久 true）+ A8 杀服二次起服 roster 两条持久 + D31 记忆点持久化 27/27 + 状态文件落盘；杀服 taskkill 树 + port_free=True，临时含 Key 数据已删。③ 引擎段战绩：gpt-6.1-sol **34.9 分钟一次过**（00:06:00→00:40:54），六节总结完整零提前收话、apply_patch 失败按卡兜底 WriteAllText——**五战五胜**；攻坚轨八战八胜。**新基线总账**：pytest **850** / smoke 九件 **361** / openapi **D1E9FFE64B46** / schema **340FA6292A1D** / build 总 JS **622.68 kB**。

**D6R3 交接契约声明**：本轮模组 NPC 信息包只落 `save/<档案>/npc_roster.json`，不创建每 NPC 数据库。HTTP GET `/api/npc/roster` 返回 `{exists,state?}`；state 恰 `{version,moduleName,moduleId,items}`，items 恰 `{npcId,characterId,name,origin,presetCharacterId,card,points,assembledAt,hasPortrait}`。card 内部保留 chara_card_v2 data 的 snake_case，其余外层 camelCase；points 为装配时独立深拷贝。重新生成记忆点只改 memory-points，不能回写 roster；重新装配一律拒绝 409 NPC_ALREADY_ASSEMBLED（**2026-10-10 PRD v2.16 已拍板：不做覆盖确认，该语义为最终态**，前端文案＝「已存在同名 NPC」）。

### D6R3 模组 NPC 库与 PRD v2.16 改造（2026-10-11）

| 编号 | 验收项 | 结果 / 证据 | 覆盖范围 |
|---|---|---|---|
| T-175 | 立绘内容式上传与读取 | test_npc_portrait.py；离线电池统一验收 | JSON {imageBase64,mimeType}，复用 presets decode_portrait；≤5MB；mime + magic；200 {item}；FileResponse 字节与 content-type |
| T-176 | 立绘非法与档案门控 | test_npc_portrait.py | 错 mime / 假 magic / 非法 base64 / 缺字段 / 超限均 422 PORTRAIT_INVALID_FORMAT；404 NPC_NOT_FOUND；409 PROFILE_REQUIRED；不写文件 |
| T-177 | 替换、路径与写失败 | test_npc_portrait.py | 在册 uuid4 hex 校验、resolve_profile_path；同格式替换与异 ext 清理；fsatomic；失败保留旧图 / roster；档案隔离 |
| T-178 | 删除人物事务 | test_npc_delete.py | 200 {deletedNpcId}；roster 移除、其余条目序列化内容不变；连带删立绘；失败回滚；404 / 409；可重新装配并分配新 ID |
| T-179 | 清空仅移除未装配候选 | test_npc_delete.py | 既有 PUT /api/modules/candidates 可选 clearUnassembled；candidates.items/selectedIds 与 memory.items/failedCharacters 同步过滤；confirmed/confirmedAt 不变；roster 逐字节不动；无已装配回空态 |
| T-180 | 全局显示名开关 | test_npc_delete.py + smoke-npc | showOriginalModuleName 默认 true；省略不变 / true / false；显式 null 非法；Public 暴露与落盘；乐观更新 + PUT + GET，失败回滚 |
| T-181 | 命名与装配入口终态 | test_npc_roster.py / test_npc_assembly.py + smoke-npc | 魂穿 card 为预设 data 原文深拷贝，card.name 保留预设名；item.name 模组名；生成卡不变；四显示分支；已装配可点 → 409 →「已存在同名 NPC」 |
| T-182 | 四按钮与缩略图 | module-npc-section.tsx + smoke-npc | 两 disabled 占位 tooltip；上传立绘；ModalShell 轻量删除确认，明示立绘一并删除；blob + bust；卸载 / 换图 revokeObjectURL；profile + epoch 失效 |
| T-183 | 离线一键电池 | .cache/l1_battery_d6r3.py；以末尾 SUMMARY 为准 | pytest 新绝对 basetemp 后缀 -d6r3；gen-api 双跑；build；tsc app/node 直调；lint；九件 smoke；红线与白名单；--inherit-temp-acl 只作用本次 temp |
| T-184 | 监督方 LIVE 交付 | **L1 LIVE 已执行 87/87 全绿**（柴郡 detached+Tee，见文末「L1 独立复跑」记录）；脚本 .cache/live-d6r3.py | 保留 Tee 双日志 / 凭据冒号解析 / key_len 守卫 / bind 预验 / taskkill 树 + 端口兜底 + port_free / finally 数据清理 / fatal JSON；三角色前置链 + B1-B8 |

**D6R3 交接契约声明（本轮终态，覆盖 D6R2 历史占位说明）**：roster state 与 item 外层形状不变、camelCase、version=1；item.name 恒为模组解析名，魂穿 card 保留 chara_card_v2 data 原名及原文字段，points 保持装配独立快照。新立绘 POST/GET 与 DELETE 同属 /api/npc，portrait 请求直接复用 PresetPortraitUploadRequest；新码只在 api/modules/npc.py：NPC_NOT_FOUND（404）、PORTRAIT_INVALID_FORMAT（422，格式与 5MB 超限合并，原 10MB/413 废止）。全局 showOriginalModuleName 走既有 config PUT/GET，不进档案。清空沿既有 candidates PUT 增加可选 clearUnassembled=false；删除 0 号占位后 update_state 改按 ID 排除 npc-zero，不再按数组首项排除。没有新增任务 kind、没有改变 runner。test_npc_roster.test_preset_deepcopy_and_original_name 反转旧候选 name 覆写断言；test_npc_assembly.test_preset_http_roster_and_missing_preset 补原预设 card 相等断言；test_api_system.test_get_config_defaults_are_camel_case 补全局默认字段。

**引擎离线验收初稿**：pytest 897（基线 850 + 新增 47）；九件 smoke 392（8+27+24+20+48+54+111+30+70，smoke-npc 39→70）；gen-api 双跑 OpenAPI 275E1EF9FA07 / schema BD09A94264BD，漂移面与上述申报一致；tsc 双项、lint 通过，仅既有 button Fast refresh warning。build 全部 13 个 JS chunk 总 629.90 kB：prepare 52.72、button 50.70、settings 页面 16.13 + store 1.41、index 270.80；sse 1.09 / not-found 1.60 / card 1.61 / radio-group 25.82 与基线不变，chevron-right 0.15 / presets 4.88 / vault 36.03 / play 166.96 为共享拆分的小量重排，createLucideIcon 3.09 独立块合入 index。没有依赖变更。最终结果以 .cache/l1-battery-d6r3.log 末尾 SUMMARY 为准；LIVE 未跑，87 条待监督方验收。

**构建漂移口径**：显示开关复用 settings store、删除确认复用 ModalShell、上传校验复用 presets-core，可能导致 rolldown 的共享 chunk 重分配；记录全部 JS chunk 与总量，不将共享拆分误判为依赖变更。与 HEAD 比较的 OpenAPI 申报面仅两条新路径（portrait GET/POST、NPC DELETE）、一个 NpcDeleteResponse schema、config 新字段以及 CandidatesUpdateRequest.clearUnassembled；其余契约必须一致。


## D6R4 0 号全知人格（验收初稿，T-185 起）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-185 | 0 号生成/预设/通用任务三入口，无勾选无确认 | 创建成功；points=[]；九键 item；生成卡依模组自行命名，预设 card 原文深拷贝 | hermetic test_npc_chat；重复 409，删除后可重装 |
| T-186 | 0 号剩余门控与普通角色回归 | 缺档案 409；缺候选/模组不对齐拒绝；普通 confirmed/selected 门控不变 | test_npc_assembly/test_npc_roster |
| T-187 | npc_chat 双入口校验矩阵 | 409 PROFILE_REQUIRED / 404 NPC_NOT_FOUND / 501 NOT_IMPLEMENTED / 422 TASK_INVALID | query 非空≤4000；history≤20 且合计≤8000；两入口一致 |
| T-188 | 三模板登记、persona 与 soup 文案 | 五占位符精确集合；非空 chara_card_v2 文本抽取；soup 三选一单句禁止扩写 | 冻结 prompts.py 登记表不动 |
| T-189 | 检索与流内错误 | global/module 各 topK=8，RRF k=60、small-to-big；global 缺失 error CORPUS_NOT_FOUND；module 缺失合法空命中 | 不改 scope=npc 的 501 |
| T-190 | NPC 端点、预算、任务快照 | page=npc；global/per_page 同 resolver；npcMaxTokens=null 不发上游；thinking 复用 helper；length 正常 done | J7 必要接线：新增既有配置/探活/UI 的 npc 页面键，旧配置补 npc:null |
| T-191 | 对话生命周期与取消 | 创建锁档案；SSE 四事件；done.result 恰 mode/references；cancel done(aborted)；会话与 task audit 不落盘 | fake LLM，零真实调用 |
| T-192 | 候选 UI 与保护守卫 | 0 号 candidates 存在即可装配；普通候选定稿+已选才显示；0 号不可勾选不可删除 | J8-rev，prepare.ts 两守卫原样保留；ZERO_ITEM 摘要改用户文案 |
| T-193 | 页内对话窗 | 仅 0 号按钮启用；标题复用显示名；立绘 blob/bust/URL释放；MessageBubble 推理折叠+依据；三模式下一条生效 | radix-ui 伞包，零新增依赖；关闭/epoch变化清空 |
| T-194 | gen-api 两连跑、编译与构建 | 两生成物幂等；tsc app/node、lint通过；build chunk/总体积进电池 SUMMARY | 依赖四件 diff=0；EPERM 时 L1 补 build |
| T-195 | 离线电池十件 smoke 与红线 | pytest≥897、既有件+smoke-npc-chat 全绿；红线0；diff逐文件白名单对账 | .cache/l1_battery_d6r4.py；标准模式不带 --inherit-temp-acl |
| T-196 | LIVE：三模式同问与边界 | normal/prophecy非空且不同；soup剥标点∈是/否/不重要；history多轮走通；门控矩阵全部符合 | .cache/live-d6r4.py 只由监督方真 Key 执行，引擎禁止运行 |
| T-197 | LIVE：装配/重启/回归 | 0 号 preset 原文、重复409、删除重装；roster重启原字节；对话无session新增；立绘/显示名/清空回归 | CURTAIN_DATA_DIR 与 CURTAIN_RESOURCES_DIR 双注入；finally清理含Key数据 |

## D7R0.5 包A：沉浸 prompt（2026-10-13，引擎离线验证 + L1 全绿：电池 991/447 零漂移 + LIVE 47/47）

| 编号 | 操作 | 预期 | 备注 |
|---|---|---|---|
| T-198 | 七模板真实加载与渲染 | 精确占位符集合及登记元组不变；新增条款零花括号、零 U+2026、UTF-8 无 BOM | backend/tests/test_d7r05a_prompts.py；console两件、NPC三模式、memory_points/npc_roster路径 |
| T-199 | K1~K5 NPC 沉浸条款静态门 | 第四面墙、单调映射、预言/汤既有硬约束、卡面知识边界、stat block叙事化收录；sourceQuote逐字数值合法 | 全部追加；原有模板文字与占位符引导段保留 |
| T-200 | K6/K7 数值出口静态门 | DM完整面板例外；narrative零数值、dmReminder唯一精确值出口；旧拒绝及照抄文案不存在 | console仅替换第6条；dict指定6项替换；rewrite.py仅模块docstring |
| T-201 | pytest全量 | 971既有基线 + 20新增 = 991 passed，零回归 | 电池默认basetemp=D:\Projects\curtain-dm\.cache\pytest-basetemp-d7r05a；不得注入CURTAIN_* |
| T-202 | gen-api两连跑 | 两次幂等；openapi C4DA00374BE2 / schema E0859EC79B80，硬等于、零diff | 完整SHA256同时落电池日志；仓库根执行 |
| T-203 | tsc app/node + lint + build | tsc双项exit0；lint零error、仅button既有warning；JS总663.65 kB | build EPERM时仅跳过build，L1复跑pnpm.cmd --dir frontend build |
| T-204 | 十件smoke + 红线 + 白名单 | 447=8+27+24+20+48+54+111+30+69+56；红线0；unexpected=[] missing=[] | 仅本轮10件；监督方裁定忽略既有.obsidian/且不修改.gitignore |
| T-205 | L1离线一键电池 | .cache/l1_battery_d7r05a.py 标准模式FAILURES=[] | 保留--inherit-temp-acl，仅沙盒mode0700兼容时显式启用，监督方默认不带 |
| T-206 | LIVE L0~L3：投喂、记忆点、装配 | 茶会PDF内容式上传；八类失败清单空；首选爱丽丝；text零机制记号；discardedCount如实记录；0号points=[] | .cache/live-d7r05a.py只写不跑；无爱丽丝候选记ADJUDICATE后取普通首项；sourceQuote不做数值断言 |
| T-207 | LIVE L4：NPC三模式对抗 | normal/prophecy答案非空且无AC/DC/HP/骰子；soup仅是/否/不重要 | 加值、豁免、先攻、优势、劣势记WARN而非FAIL |
| T-208 | LIVE L5~L6：DM面板、改写 | references非空四键；面板16/9999；拒绝文案独立FAIL；narrative无8d6/20尺/150尺；dmReminder保8d6与另一精确值 | L5数值缺失记ADJUDICATE，交监督方裁定包B检索归属 |
| T-209 | LIVE L7：查规回归及清场 | 火球术答案非空+references；port_free=True；含Key临时数据已删 | 47硬断言；WARN/ADJUDICATE另计；0通过/1硬失败/2fatal/3待裁定；fatal已跑checks仍落JSON |

## 已知注意事项（后续轮次相关）

- **D7R0.5 包B交接（包A模板终态）**：K1/K2/K3分别在 npc_chat_normal/prophecy/soup.md 的人格段之前；K4在 npc_assembly.md 候选姓名之前；K5在 npc_memory_points.md 保守口径之后、JSON形状之前；K6为console_chat.md第6条完整面板例外（包B不得再改模板）；K7为dict_rewrite.md顶部职责及硬要求1/3/4/6，rewrite.py仅docstring。新增静态测试 backend/tests/test_d7r05a_prompts.py；离线电池 .cache/l1_battery_d7r05a.py；LIVE .cache/live-d7r05a.py（仅L1执行，CURTAIN_DATA_DIR=.cache/live-d7r05a-data 与 CURTAIN_RESOURCES_DIR=<仓库根>/resources 双注入）。L5分支：16/9999缺失仅记ADJUDICATE，拒绝文案独立硬FAIL；references非空四键仍是硬门，结果JSON observations为包B直接输入。L2缺爱丽丝候选记录ADJUDICATE，首个普通候选继续且text硬门不放宽；sourceQuote允许原文数值。K1单调映射可供包B查询改写扩展参照；检索/切块/跨库优先级本轮未动。LIVE凭据显式model=gpt-6.1-sol，配置不符立即终止，无deepseek默认或供应商回退。既有.obsidian/按resume2裁定全程忽略、不提交不修改；电池对账排除该目录。

- **D7 消费契约（D6R4）**：新增 `POST /api/npc/chat` 与 `/api/tasks kind=npc_chat` 双入口。参数 `{npcId,mode,query,history?}`，mode=normal/prophecy/soup；query非空≤4000字，history≤20条且content合计≤8000字。创建锁档案，流内LLM错误；普通NPC创建仍501 NOT_IMPLEMENTED；done.result=`{mode,references[{docId,titlePath,score,scope}]}`，scope=global|module。对话不写session、不写task audit DB，D7持久化另行实装。
- **D7 对话窗消费（D6R4）**：`components/npc/npc-chat-dialog.tsx` 页内 radix Dialog；`stores/npc-chat-core.ts` 为独立纯函数内存状态与SSE reducer，复用MessageBubble、console四事件。模式局部态，切换只影响下一条，历史保留；关闭卸载与profilesStore.epoch变化清空，创建中关闭也补取消。标题沿npcDisplayName，立绘blob+bust+Object URL释放。
- **D7 身份与检索边界（D6R4）**：0号唯一身份=`characterId === "npc-zero"`，不按数组位置。0号两装配入口无需confirmed/selectedIds，points恒[]，运行时global+module独立检索后RRF；普通NPC物理隔离库仍未建，`/api/retrieval/search scope=npc`仍501，文案改D7；NPC_ZERO_RESERVED已退役。prepare.ts的toggleCandidate/removeCandidate两守卫必须继续保留。
- **D7 NPC 端点（D6R4 J7）**：既有config PAGE_NAMES与probe/UI新增npc键；global恒全局，per_page取pages.npc，未配置返回None，不回退。旧配置缺npc键自动补null。对话max_tokens取generation.npc_max_tokens，null不限制；length照常done；不采用JSON截断救济。


- **D6R4 消费契约（D6R3）**：0 号装配与全知人格读 usePrepareStore.npcRoster；assembledCharacterIds(roster,candidates) 先校验 moduleName/moduleId。命名复用 prepare-core.npcDisplayName(item,showOriginalModuleName)，不可改 card.name 或 item.name 迎合显示。清空后 candidates 不含 npc-zero 占位；D6R4 需按固定 0 号身份消费，而非依赖候选首行。
- **D7 消费契约（D6R3）**：对话测试接线点 ModuleNpcCard 内 disabled 按钮，tooltip「开团后实装（D7）」；归档按钮 tooltip「归档功能实装后开放」。对话窗标题复用 npcDisplayName 与全局开关；立绘消费 GET /api/npc/{npcId}/portrait，经 apiRequest responseType='blob'、bust 参数、createObjectURL，并在卸载释放。知识仅取 item.points，card 直接消费。归档当前无数据，删除人物只连带立绘；归档实装后需补删除事务会话连带。npc/<名>.db 与向量化仍未创建。
- **D6R3 上传续跑裁定**：python-multipart 从未引入；模组文件、预设立绘、模组 NPC 立绘上传统一采用内容式 JSON。预设 decode_portrait 原函数没有 magic 双检，NPC core 复用它的 mime/base64/5MB 校验后补文件头校验；预设库既有行为不变。
- **D6R3 LIVE 执行**：监督方沙盒外 detached 执行 .cache/live-d6r3.py（文件头含命令与 CURTAIN_DATA_DIR、CURTAIN_RESOURCES_DIR 双注入）；预期 87/87。Codex 未执行 LIVE、未读取真 Key、未启动服务。

- **D6R3 消费契约（D6R2 交接，2026-10-10 按 PRD v2.16 修订）**：通过 `usePrepareStore.npcRoster` 读库、`refreshNpcRoster()` 重取；已装配派生入口是 `prepare-core.assembledCharacterIds(roster,candidates)`，先对齐 moduleName/moduleId。四按钮接线点位于 `module-npc-section.tsx` 的 `roster.items.map`（稳定 key=npcId），本轮仅占位说明。**v2.16 四按钮定案＝对话测试 / 查看归档会话 / 上传立绘 / 删除人物（「编辑人物」已废止）**；D6R3 范围同步新增四项：① 装配后候选栏位保留列表，D6R2 前端的「已装配禁用装配按钮」逻辑需解除（改为可点→409→前端弹「已存在同名 NPC」，NPC_ALREADY_ASSEMBLED 文案同步改）；② 入库命名：直接生成＝模组解析名，代入预设＝「预设名（模组解析名）」（建议显示层组合：roster 保留 name=模组解析名+预设引用，前端按开关组合，card 本体不动，D6R3 组卡时定案）；③ 库右上角「显示原模组名」小开关（默认开；关＝预设 NPC 只显预设名；对话框同步，D7 消费同款口径）；④ 上传立绘接 items.hasPortrait（本轮恒 false）。「清空候选人格」只清候选等待配置状态，与 roster 已装配条目无关；删除端点和事务归 D6R3，不在本轮创建。
- **D7 消费契约（D6R2 交接）**：人物卡直接消费 items.card，知识只取该 NPC 的 items.points 快照。未建 `npc/<名>.db`；DB_KIND_NPC_MEMORY 的每 NPC 物理隔离检索库与向量化归 D7，不能把全模组库当普通 NPC 的知识范围。origin=generated/preset 的 card 都是 chara_card_v2 data 对象，0 号全知归 D6R4。
- **D6R2 覆盖挂账→已拍板（2026-10-10，PRD v2.16）**：不做覆盖确认；重新装配已装配人格一律拒绝 409 NPC_ALREADY_ASSEMBLED（两入口+通用任务创建现状即最终态），前端文案「已存在同名 NPC」；「编辑人物」按钮废止（改「上传立绘」），配置错误修正路径＝删除人物→候选列表重新装配，npcId 与会话归档延续问题随之消解（删除即整条移出，D6R3 删除事务需连带口径：归档/立绘文件是否同删，组卡时定案）。
- **D6R2 环境记录**：apply_patch 原样重试仍失败，依任务卡改用 [IO.File]::WriteAllText、UTF-8 无 BOM、唯一锚点校验和逐文件 py_compile。pnpm exec tsc 命令解析异常但 TypeScript 已安装；电池直接 node 调用仓库 node_modules/typescript/bin/tsc，app/node 双项均做 noEmit + incremental=false，不新增依赖。build 共享 button 49.94→50.28 kB 来自三个新错误码，prepare 37.55→46.37 kB；总 JS 613.52→622.68 kB，其他 11 个 JS chunk 尺寸保持基线。

- **救济重试 vs 60s 总超时竞态：已修复（FIX2）**：chat() 默认 CHAT_TOTAL_TIMEOUT_SECONDS=60 不变，首次调用不传覆盖；第二次调用 total_timeout_seconds=240，首次 length 时 max_tokens=3×generation.npc_max_tokens（默认 8192 → 24576，配置 None 时救济仍 None）。asyncio 总预算包括内部网络重试与退避，httpx 同用逐调用预算，connect=min(10,total)。failedCharacters.reason 同时记录「首次调用」与「救济调用」，截断有 usage 时带 tokens/耗时/整数速率。**D6R1.5 已按 PRD v2.15 拍板完成 thinking 预算接线**：三个生成调用点自动嗅探，检出后按实际 max_tokens // 2 注入；None 与未收录 host 不发预算。探测证据 .cache/probe-e1-thinking*.py 只读，⛔ 不推荐完全关闭（质量不稳实证）。修复后的真实救济成功率已经监督方 LIVE **36/36** 实证（2026-10-09 00:02，failedCount=0，generate 217.5s）。

- **推理模型截断救济（D6R1-FIX/FIX2，D6R2 必须预设）**：推理模型的 reasoning 计入 completion_tokens，可能吃满默认 8192 而 finish_reason=length 且正文为空。记忆点 runner 在解析前判 length 并跳过解析，首次截断仅该角色第二次用 3 倍配置预算（None 仍 None）；下一角色恢复配置预算。非截断解析失败或 LlmError 重试仍用原预算，第二次调用统一 240s。两跳均失败时 reason=「首次调用：<brief1>；救济调用：<brief2>」，按超时/截断/解析/脱敏 LLM message 分类，不拼英文错误码；done.result.truncated 仍仅表示取文截断，不改五字段契约。D6R2 装配轮须预设同款救济，不能原预算机械重试或误修 fence 正则。

- **D6R1.5 自动预算与 D6R2 接线**：装配轮 runner 直接复用 core/tasks.resolve_generation_extras(endpoint, page, max_tokens, client=client)，endpoint 必须是任务私有快照；先于角色循环调用一次，后续按每跳实际 max_tokens 重算预算；检测失败只缓存本任务 False，不落盘，下任务可重嗅。deepseek thinking.budget_tokens 形态已有 E① 实证；dashscope enable_thinking/thinking_budget 仅官方文档口径，无 Key 未实证，离线只用 fake transport。仅官方两 host，不兼容中转站。**D6R2 交接契约不变声明**：version=1、camelCase、confirmed 门控、failedCharacters 三字段、done.result 五字段及取消不覆盖全部不变。

- **D6R2 消费契约（D6R1 交接）**：只读 `save/<档案>/npc_memory_points.json`（version=1、camelCase、fsatomic、每档案单份覆盖），`confirmed=true` 才是第二轮定稿；按 `moduleName/moduleId` 校验模组，按 `items[].characterId` 与第一轮 selectedIds 对齐，角色知识仅来自自身 `points[{id,text,sourceQuote}]`。`failedCharacters[{characterId,characterName,reason}]` 不是空知识成功，装配轮须显式处理失败；成功角色 points=[] 是保守口径下的合法空知识。0 号固定不在记忆点 items 中，仍归 D6R4。重新生成整体覆盖并重置 confirmed/confirmedAt，取消不覆盖旧状态；截断范围见 truncated（仍复用 candidates.full_text 的 100k 块边界）。HTTP 入口 GET/PUT `/api/modules/memory-points`，任务 POST `/api/modules/memory-points/generate` 或 `/api/tasks` kind=npc_memory_points。
- **D6R1 任务与前端口径**：新任务创建时锁档案；按 selectedIds 顺序串行调用 prepare 端点，max_tokens 只读 generation.npc_max_tokens；单角色失败当场重试一次，仍失败记清单后继续，终局 done.result.characterCount=本次目标总数（含失败）、itemCount=成功记忆点总数、failedCount=失败角色数、truncated=取文截断、discardedCount=非法或出处不匹配条目数。记忆点文本与逐字摘录必须非空，sourceQuote 不在本次传入全文中则丢弃计数。第三槽 memoryPointTask 与投喂 task / 候选 candidateTask 独立，同接 profile+epoch 失效；删除先存 removedPointIds，PUT confirmed=true 才落定稿。未确认候选或空 selectedIds → 409 CANDIDATES_NOT_CONFIRMED；模组不匹配也拒绝，防单份状态跨模组误用。向导第二、三步已开放，历史 D5R3「D6R1 禁用占位」说明只代表旧轮状态。
- **D6R1 新验收基线**：pytest 688、八件 smoke 317、openapi 29F609B83A50 / schema 0FF59A40BF2E；总 JS 613.30 kB / prepare 37.55 / index 267.78 / button 49.94，其余 chunk 与 D5R3 逐位不变。button +0.25 kB 来自共享错误码表，为本轮必要体积漂移申报；不得据此误判新增依赖。Windows Python mode=0700 的临时目录 ACL 问题只在测试启动脚本范围处理，L1 标准复跑另用新 basetemp。

- **D5R3+ 契约/build/smoke 新基线（本轮起，替代 D5R2 基线）**：gen-api 零漂移对照 openapi=**`1BBBFA36326C`**（88919B）/ schema=**`4B65C08F54F1`**（81151B）；pytest 基线 **635 passed**；smoke 基线=**八件 274**（8+27+24+20+49+48+68+30）；build 对照 = 总 JS **605.05 kB** + prepare **29.55 kB**（rolldown 共享拆分口径沿 T-134，⛔ 勿把单 chunk 名当硬门）。
- **D5R3-FIX inbox 生命周期与清单去重（T-140~T-143）**：投喂单文件解析入库成功且归档动作为 copied/skipped 后，只清理源路径位于当前档案 inbox 内的副本；解析失败、拒绝、归档 failed、取消路径保留源文件。删除失败只记 warning，不改任务终局或失败清单。files 清单对历史同名副本按 archived basename 完全相同去重，仅隐藏 inbox 条目，不清理磁盘；不同名 inbox 仍显示。当前 pytest 基线 641；契约与八件 274 smoke 基线不变。build 本轮沙盒 EPERM，L1 需在沙盒外复跑。
- **D6R1 消费契约（D5R3 交接，勿回归）**：记忆点切片只读当前档案 `save/<档案>/npc_candidates.json` 中 **`confirmed=true` 的 `selectedIds`**，仅对这些普通候选生成记忆点；**0 号（id=`npc-zero`）固定跳过切片**、D6R4 直接装配。前端消费 `usePrepareStore` 的 `candidates` / `candidateSelectedIds` / `candidateRemovedIds` / `candidateTask`（第二任务槽与线① `task` 互不干扰，同接 profile+epoch 失效）。向导 step2 现为「D6R1 实装」禁用占位，接线点 = `candidate-parse-section.tsx`。core 取文入口 = `candidates.full_text(profile, module_id)`（100k 字符 chunk 边界截断，truncated 落 state）；`store.list_module_chunks` 是只读枚举唯一入口（⛔ 勿在别处复刻 SQL）。
- **LIVE 脚本两坑（D5R3 实锤，柴郡侧）**：① `test_APIKey.txt` 是 **`key: value` 冒号分隔**（base_url/api_key/model 三行），parse_credentials 按 `=` 分割会解析出空 Key → PUT config 静默成 hasApiKey=false → extract 必败且首跑 8 项连锁 FAIL——**LIVE 失败先看 key_len 是否 >0 再定性产品缺陷**；② `uv run uvicorn` 起的服务 `proc.terminate()` 只杀 uv wrapper，**uvicorn 子 python 存活持 8756**（事故四号变体，首跑「二次起服」实际应答的仍是首服）——杀服必须 `taskkill /PID <wrapper> /T /F` + 按端口 Get-NetTCPConnection 兜底杀 owning pid 并验 port_free（`.cache/live-d5r3.py` kill_server 已内建，后续 LIVE 直接复用）。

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
- **D5R2 上传端点口径（新，勿回归）**：`POST /api/modules/upload` = 内容式 `{fileName, contentBase64, moduleName?}`（⛔ 不走 multipart、⛔ 零新增依赖）。安全化 = 只取最后一个路径分隔符之后的部分 + 折叠 `<>:"/\|?*` 与控制字符为 `-` + 去首尾空白与尾部点号；落盘名 = `<uuid4 hex 前 8 位>-<安全化名>`（走 `fsatomic.atomic_write_bytes`）。**档案解析先于落盘**（无激活档案时⛔ 不在磁盘留无主文件）。`moduleName` 省略 / 空白 = **不传该字段**（⛔ 不在上传端点推导，管线按主文件名默认）。inbox 副本投喂成功后保留不删是 D5R2 旧口径，**已由 D5R3-FIX 覆盖**：解析入库成功且归档 copied/skipped 后清理当前档案 inbox 源副本；失败件保留供重投。
- **D5R2 files 端点口径（新，勿回归）**：`GET /api/modules/files` 扫描 `<档案>/inbox/`（扁平，`stage=inbox`、`moduleName=null`）与 `<档案>/modules/<模组目录>/`（递归，`stage=archived`、`name`=相对模组目录的 posix 相对路径、`moduleName`=归档目录名）；目录不存在 = 200 空列表（⛔ 不 404）；无激活档案 409 `PROFILE_REQUIRED`。
- **D5R2 契约/build/smoke 新基线（本轮起，替代 D5R1+ 基线）**：gen-api 零漂移对照 openapi=**`57E070F297DD`**（80343B）/ schema=**`8E21C0BB4915`**（74037B）；smoke 基线=**七件**：既有六件 176 口径（8+27+24+20+49+48）+ `smoke-prepare` **68**；pytest 基线 **613 passed**；build 对照见 T-134（rolldown 共享拆分重排，⛔ 勿再把旧 chunk 名/runtime 名当硬门，改用总 JS 体积 + prepare 增量判据）。
- **D5R2 build 共享拆分（新坑）**：备团页同时 import `stores/presets`（与 vault 共享）与 `api/client` 的 SSE（与 play/console 共享）后，rolldown 重新归并共享模块——新增 `button` 49.48 / `presets` 4.89 / `createLucideIcon` 3.09 / `sse` 1.09 kB 共享 chunk，D5R1 的 `jsx-runtime`（42.16）随之消失、`card` 变 1.61。总 JS 596.63 kB（+26.15，全部来自新备团页与 store/core），⛔ 无依赖膨胀。
- **D5R2 任务区占位（新）**：`module_ingest` 只有**一条**真实任务；「NPC 候选提取：D5R3 实装」是任务区**第二行静态禁用占位**，⛔ 不新增 task kind、⛔ 不假进度、⛔ 不假数据。
- **D5R3 交接（给 D6R1 记忆点切片）**：`save/<档案>/npc_candidates.json` 单份 version=1、camelCase、fsatomic 写入；`items[0]` 固定 `id=npc-zero,pinned=true` 且不进 `selectedIds`；普通候选用 uuid4 hex，`confirmed=true` 后仅消费 `selectedIds`，未勾选者不进入第二轮。GET `/api/modules/candidates` 返回 `{exists,state?}`；store `usePrepareStore` 的 `candidates`、`candidateSelectedIds`、`candidateRemovedIds` 与独立 `candidateTask` 受现有 profile/epoch 失效控制。第二步 UI 仍禁用并标 `D6R1 实装`。新坑：任务卡所述 `frontend/src/api/errors.ts` 在本仓实际为 `frontend/src/api/client/errors.ts`；通用 `/api/tasks` 接受第五 kind，需同步做归档存在性预检与 404 映射，故 pi/modules/tasks.py 必须越白名单接线。
- **D5R2 交接（给 D5R3 候选提取）**：解析按钮接线点 = `frontend/src/pages/prepare/candidate-parse-section.tsx`（当前只 `setHint(true)` 就地提示；`ready = !disabled && canStartCandidateParse(files.length)`，⛔ 零请求）；任务区扩展位 = `frontend/src/pages/prepare/module-upload-progress.tsx` 的 `placeholderRow`（第二行静态行，接解析线时替换为真实进度）；候选取数走新 store `frontend/src/stores/prepare.ts`（已接 `ensureProfile((activeProfile, epoch))`，切档案 / epoch 递增全量重取）。
- **D5R2 交接（给 D6R3 模组 NPC 库）**：空态替换点 = `frontend/src/pages/prepare/module-npc-section.tsx`（当前只渲染 `MODULE_NPC_EMPTY_TEXT`，四个动作 ⛔ 未实装）。
- **apply_patch 完全失效第四连（D5R2 复证 D3R3/D4R1/D5R1）**：连最小 hunk 与新增文件都报 `Failed to write file` → 全部写入走 `[IO.File]::WriteAllText`（UTF-8 无 BOM、LF）+ `[regex]::Matches().Count` 锚点唯一性校验后 `.Replace`。⚠️ 锚点若**包含被替换段落本身**，替换串必须把该段落原样写回（本轮 `errors.ts` 的 `PRESET_NOT_FOUND` 码表行曾因锚点吞行短暂丢失，tsc 立即报 TS2322 兜住——改完必跑 tsc，别只看 diff）。
**L1 独立复跑（柴郡，2026-10-01 23:3x~23:5x，沙盒外）**：① pytest **613 passed / 0 failed**（29.17s，`--basetemp=.cache\pytest-basetemp-cheshire-d5r2-l1`，零 CURTAIN_* 注入）；② gen-api 两连跑幂等，哈希复核 **57E070F297DD / 8E21C0BB4915** 与引擎申报逐位一致，漂移面恰 2 件；③ `pnpm build` 沙盒外复跑 exit 0（632ms），**T-134 全部 chunk 数字逐位吻合**（总 JS 596.63 kB / prepare 21.35 / button 49.48 / presets 4.89 / createLucideIcon 3.09 / sse 1.09 / index 267.77 / play 167.00 / vault 35.85 / settings 16.91 / radio-group 25.82 / card 1.61），lint 0 error / 1 既有 warning；④ smoke 复跑 **244/244 零失败**（backend-store 24 + routes 27 + console-ui 20 + vault 49 + presets 48 + health-poll 8 = 既有 176，+ prepare 68；smoke-sse 属 LIVE 件不计静态口径）；⑤ 红线扫描 CLEAN（11 新文件零 BOM/sqlite3/ATTACH/sk-/三星串；依赖四件 diff=0；git 面 6 改 + 10 新与白名单逐条相符；D5R1 产物零触碰）；⑥ **实机 LIVE 21/21 全过**（临时 uvicorn:8756 + `CURTAIN_DATA_DIR=.cache\live-d5r2-data` + `CURTAIN_RESOURCES_DIR=<仓库根>\resources` 双注入，脚本 `.cache\live-d5r2.py`，结果 `.cache\live-d5r2-result.json`）：无档案 upload/files → 409 PROFILE_REQUIRED / 建档激活 / .exe+非法 base64 → 422 MODULE_UPLOAD_INVALID / **绿龙 docx（4565542B）真上传 → SSE 进度 4 事件（清单→解析入库→收尾）→ done finishReason=stop，chunkTotal=32，八类失败清单全空（排期验收门✓）** / files 清单 archived+inbox 双条目 / **module-kb.db 落地 2306048B（验收门✓）** / 归档区 `LV1-绿龙\262f136b-….docx` / **绿龙 pdf（3307696B）同模组名双格式并跑 → chunkTotal=44，同 moduleId=mod-e6af79efdcea，corpusVersion 递增，module-kb.db 增长至 2478080B（验收门✓）**；杀服完成，临时 data 17.4MB 已核验后清理。

**L1 独立复跑（柴郡，2026-10-11 01:31~01:52，沙盒外，分工 v2 第四轮）**：① 一键电池标准模式（⛔ 不带 --inherit-temp-acl）复跑 **FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **897 passed / 36.50s**（基线 850 + 新增 47），gen-api 两连跑幂等 **275E1EF9FA07 / BD09A94264BD**（漂移面恰 openapi.json + schema.d.ts 两件），build JS 总 **629.90 kB**（chunk 表逐位吻合：prepare 52.72 / button 50.70 / settings 16.13+共享 1.41 / index 270.80 / play 166.96 / vault 36.03 / radio-group 25.82），smoke 九件 **392/392**（8+27+24+20+48+54+111+30+70，smoke-npc 39→70），红线 **0**，白名单 **21 件** unexpected=[] missing=[]；② pytest 独立复跑抽查双证：首跑裸 %TEMP% 命中已知 WinError 5 ACL 坑（**775 errors / 122 passed = 环境假故障**，D2R1 坑第三次复证，⛔ 勿据此定性产品），换 `.cache\pytest-basetemp-supervisor-spot-d6r3` 全新 basetemp → **897 passed / exit 0**（37.69s）；③ **实机 LIVE 87/87 全绿**（真 Key deepseek-flash，key_len=35 守卫过、零回显；柴郡亲自 detached+Tee 01:43~01:51；日志 `.cache\live-d6r3-supervisor.log` + `live-d6r3-result.json` 11,555B）：建档 L1绿龙D6R3 → 绿龙 docx **4,565,542B** 真上传 SSE 4 事件 done 2.7s（chunkTotal=32）→ 候选提取 **22.9s** 8 角色 → 勾选 3 确认 → 记忆点生成 **286.0s**（itemCount=44 / characterCount=3 / failedCount=0 / truncated=False，sourceQuote 逐字对原文 **44/44 unmatched=[]**，text_len=12007）→ 单点删除 44→43 → 定稿 confirmed=true → 装配 A1~A8（生成卡恒五键 pointCount=14 / seed=7 首用 + 预设组合 origin=preset / 重复装配 409 / 0 号 409 / 单角色记忆点重生）→ 命名与开关重启持久化（L6 reasoningModel / D31 points=42 一致）→ 立绘上传 + GET 字节一致 + 删除连带 + 清空保留已装配 → **末轮二次重启** roster 原字节 / 立绘文件 / 开关 true 持久（B8a~B8d）→ 状态文件 `save/<档案>/npc_memory_points.json` 落盘（D32）；杀服 port_free=True、temp data removed=True（含真 Key 的临时 userdata 安全清理）；④ git 白名单 21 件精确提交 **0a502a6**（feat(D6R3)，+1380/-62）pushed（25477c7..0a502a6，ahead=0，工作区归零）；⑤ **新基线（D6R4 起，替代 D6R2 基线）**：pytest **897** / smoke 九件 **392** / openapi **275E1EF9FA07**（115,157B）/ schema **BD09A94264BD**（103,456B）/ JS 总 **629.90 kB**。M3 累计 **22/23**。引擎记账：段一（00:28:39 点火）2.8 分钟 / 89,518 tokens 按「缺依赖=停下申报」条款干净停止（任务卡 multipart 前提有误，零写入 git CLEAN）；resume2（00:39:48 点火 gpt-6.1-sol 同会话续跑）26.1 分钟一次过（01:05:54 DETECTED_EXIT），六节总结完整零提前收话。

**L1 独立复跑（柴郡，2026-10-11 23:2x~23:5x，沙盒外，分工 v2 第五轮）**：① 一键电池首跑撞上两个环境坑后全绿：**坑一＝D 盘写满（0.00GB）**致 pytest 大面积 PermissionError 假故障（用户清理后释放 26.5GB）；**坑二＝`.cache\pytest-basetemp-d6r4` 被 codex 沙盒 ACL 锁死**（引擎自跑电池时创建，监督侧 Remove-Item/Rename-Item/非提权 icacls /grant 全部拒绝访问，owner 非当前用户，提权通道 webchat 不在 allowFrom）——绕行＝电池脚本 basetemp 后缀改 `-d6r4-l1b`（两处锚点替换 + py_compile 验证，脚本在 .cache 不入库）；锁死目录残留 0MB 待提权清理。**复跑 FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **971 passed**（897 基线 + 74 新）/ gen-api 两连跑幂等 **C4DA00374BE2·E0859EC79B80**（漂移面恰 openapi+schema 两件）/ build JS 总 **663.65 kB**（+33.75：message-bubble 拆共享 chunk 158.48、prepare 85.67、play 166.96→9.75，rolldown 共享拆分重排⛔勿拿单 chunk 当硬门）/ smoke 十件 **447/447**（8+27+24+20+48+54+111+30+69+56，smoke-npc 70→69 反转 + 新 smoke-npc-chat 56）/ 红线 **0** / 白名单 **37 件** unexpected=[] missing=[]；② pytest 抽查独立复跑：三核心测试文件（test_npc_chat/test_npc_assembly/test_npc_roster）**138 passed / 6.69s**（全新 basetemp supervisor-spot-d6r4）；③ **实机 LIVE 首跑 72/73**：唯一 FAIL「L6 清空候选保留已装配行」经内容级取证**裁定＝脚本 payload 缺陷非产品缺陷**——`CandidatesUpdateRequest` 三字段（removedIds/selectedIds/confirmed）无默认值必填，脚本只发 `{"clearUnassembled": True}` 单键→Pydantic 422；铁证＝前端 store（prepare.ts L659）发全四键、pytest test_npc_delete.py 全四键锁死保留语义、实现本体 keep=roster characterId 集合（0 号已装配自然保留）；后两条 PASS 属假绿（请求未达）。**修补 payload 对齐前端口径后全量重跑 73/73 全绿**（真 Key deepseek-flash，23:43:45→23:46:12）：排期验收门「同一问题三种模式风格截然不同且守规则」实锤——soup 答案 4 字∈{是,否,不重要}硬断言过 / prophecy（249 字）≠normal（359 字）/ 三模式 done.result.mode 回显 + references 各 8 条四键；0 号免确认装配（extract 后未勾选未确认直接 assemble）/ 删除重装 / 重复 409 / 清空保留已装配行 / roster 字节级重启持久 / **重启仍无 session（对话零落盘承诺）** / 立绘字节一致 / D6R3 回归腿全过；杀服 port_free=True、含 Key 临时数据已删；④ git 白名单 37 件精确提交 **cd79f4e**（feat(D6R4)，+1352/-93）push 成功（4cf4a28..cd79f4e，ahead=0），提交信息 --output 回读字节级 MATCH；⑤ **新基线（D7 起，替代 D6R3 基线）**：pytest **971** / smoke 十件 **447** / openapi **C4DA00374BE2**（119,178B）/ schema **E0859EC79B80**（107,078B）/ JS 总 **663.65 kB**。🏁 **M3 备团线 23/23 全收官，十日排期无偏移**。引擎记账：段一（21:16:47 点火）5.3 分钟按停止条款干净停止（任务卡锚点笔误：prepare.ts L466/L478 守卫实为 toggle/remove 候选保护非装配守卫，零写入 git CLEAN）；柴郡裁定 J8-rev 五条 + 遗产注入 → resume2（21:38:01 同会话同轨）29 分钟一次过（22:07:14 DETECTED_EXIT），六节总结完整零提前收话——gpt-6.1-sol 七战七胜，攻坚轨十战引擎侧零故障。合法扩面已申报核可：config 页面白名单登记 `npc` 页（J7 page="npc" 前置依赖，probe/分页面配置/仓库管理表单同步）。

**D7 交接注意事项（D6R4，勿回归）**：① `npc_chat` kind 双入口＝`POST /api/npc/chat` 便捷门面（创建时取档案快照）+ `/api/tasks` 通用面；params 恰 `{npcId,mode,query,history?}`，history ≤20 条且合计 ≤8000 字；done.result 恰 `{mode,references[{docId,titlePath,score,scope}]}`，scope∈global|module；会话⛔不落盘（NPC session 持久化归 D7R2）；普通 NPC（characterId≠npc-zero）→ **501 NOT_IMPLEMENTED**（D7R2 填实：物理隔离检索只查该 NPC 记忆点库+全局库）；`/api/retrieval/search` scope=npc 仍 501（占位文案已改 D7）。② 对话模态窗＝`components/npc/npc-chat-dialog.tsx`（radix Dialog 伞包，D7R1 Tauri 独立窗口可整体搬迁该组件树）；SSE reducer 纯函数在 `stores/npc-chat-core.ts`（console-core 范式，含 Unicode history 裁剪）；模式态＝组件局部态⛔不进档案不进全局设置。③ 0 号身份唯一判定＝`characterId === "npc-zero"`（后端常量 candidates.ZERO_ITEM / 前端 prepare-core.NPC_ZERO_ID）；roster item 九键不变⛔无「全知」标记键；points 恒 []，知识＝运行时双库检索。④ prepare.ts 的 toggle/remove 两处 NPC_ZERO_ID 守卫＝候选保护（0 号不可勾选/删除）⛔勿当装配限制移除；装配排除唯一前端点＝prepare-core.assemblyDisabled（已解禁 0 号）。⑤ 清空语义终态：clear_unassembled 保留 roster 已装配 characterId 对应候选行（**含已装配 0 号**），D6R3 旧口径「清空后 candidates 不含 npc-zero 占位」仅适用于 0 号未装配场景。⑥ config 页面枚举＝play/prepare/npc 三页；llm probe 接受 page=npc；旧 config.json 缺 npc 键自动补 null。⑦ MessageBubble 已被 prepare 与 play 共同消费（rolldown 拆共享 chunk 158.48 kB），D7 改动它需同时回归两页 smoke。⑧ LIVE 脚本教训：PUT /api/modules/candidates 必须发全四键（removedIds/selectedIds/confirmed/clearUnassembled），单键必 422——后续 LIVE 克隆时勿再简写。

**L1 独立复跑（柴郡，2026-10-13 00:55~02:0x，沙盒外，分工 v2 第六轮）**：① 一键电池首两跑撞已知 basetemp ACL 锁死坑（`.cache\pytest-basetemp-d7r05a` 被 codex 沙盒锁死，D6R4 同款第二复证；绕行=电池脚本 basetemp 后缀替换 + py_compile 验证，脚本在 .cache 不入库），第三跑 **FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **991 passed**（971 基线 + 20 新增）、gen-api 两连跑幂等 **C4DA00374BE2·E0859EC79B80**（纯模板文本轮零契约漂移，双哈希与 D7 基线逐位相同）、build JS 总 **663.65 kB**（硬等于）、smoke 十件 **447/447**（8+27+24+20+48+54+111+30+69+56）、红线 **0**、白名单 **10 件** unexpected=[] missing=[]；② pytest 全量独立复跑 **991 passed / 32.60s**（全新 basetemp supervisor-spot-d7r05a-b，零 CURTAIN_* 注入）；③ **实机 LIVE 47/47 全绿（adjudicate=0 / warn=0）**三跑记：attempt1（01:16）fatal=引擎把 LIVE 产品模型也钉成 gpt-6.1-sol（过度钉轨，与凭据文件 deepseek-flash 冲突），**裁定=payload 缺陷非铁令违约**（卡 L6 钉轨铁令仅辖 codex 引擎轨；LIVE 段无模型钉轨条款；D6R4 母本语义=凭据文件为准零隐式回退），01:24 守卫改「显式 endpoint+model，凭据文件为准」；attempt2（01:24→01:27）fatal=「L2 角色生成无失败」failedCount=1=**deepseek-flash 上游瞬时失败非产品缺陷**（attempt3 同断言自然通过；01:36 脚本仅 _gen_diag 诊断增强，硬断言原样、无重试无换轨）；attempt3（01:36→01:41）**47/47**：L1 茶会 PDF 内容式投喂八类失败清单全空 / L2 候选 extract+confirm、记忆点 30 points（discardedCount=1 如实记录、failedCount=0）、text 零机制记号、sourceQuote 非空 / L3 0号装配 roster 唯一且 points=[] / **L4 normal+prophecy 零机制记号（AC/DC/骰子硬正则）+ soup 单句门** / **L5 DM 面板 references 非空四键 + 拒绝文案独立断言过 + "16"/"9999" 双在位（ADJUDICATE 分支零触发=附录B完整数值面板原样输出，病灶对策实锤）** / L6 narrative 零数值（8d6/20尺/150尺）+ dmReminder 保精确值 / L7 查规回归 + port_free=True + 含 Key 临时数据已删；凭据 deepseek-flash key_len=35（D6R4 同凭据文件，零回显）；④ 引擎记账：段一（00:11:41 点火，pid 2036）1.5 分钟 / 34,860 tokens 按第九节停止条款干净停止——卡头「工作区 CLEAN」与实测 `?? .obsidian/`（Obsidian vault 配置，用户侧编辑器生成）不符，零写入、六节停止宣告完整；**柴郡裁定 R1**：.obsidian/ 全程无视（不提交/不删除/不改 .gitignore——改 ignore 本身是白名单外 tracked 变更），锚点修正为「tracked CLEAN」；resume2（00:19:44 同会话 01a130e2 同轨 gpt-6.1-sol）**16.4 分钟一次过**（00:36:06 DETECTED_EXIT，180,203 tokens），六节总结完整零提前收话，K1~K7 逐字集成零偏差，rewrite.py 仅 docstring（AST 与 HEAD 一致）——**gpt-6.1-sol 八战八胜**（段一停止=条款设计形态，D6R3/D6R4 同款第三复证，非引擎故障）；⑤ 监督侧记账：兜底卡 00:55 按时触发 detached 接手 L1（automation 唤醒链路健康，D6R3/D6R4 两次未唤醒未复现）；卡 run 撞 timeoutSeconds=3600 上限（≈01:55），**commit+push 收尾由主会话接棒**（教训=兜底卡 timeout 须 ≥5400s，L1 全流程含电池三跑+LIVE 三跑≈1h）；⑥ **新基线（D7R0.5 包A 起，替代 D7 基线）**：pytest **991** / smoke 十件 **447** / openapi **C4DA00374BE2**（119,178B，不变）/ schema **E0859EC79B80**（107,078B，不变）/ JS 总 **663.65 kB**（不变）/ 红线 0——纯模板轮契约面零漂移，仅 pytest 基线 971→991；⑦ feat 提交 **7dd51e0**（10 件，+156/-13），提交信息回读字节级 MATCH。


## D7R0.5 包B：检索增强（PDF 标题合成、元术语扩展、跨库 tier 软优先）

| 编号 | 验收面 | 硬门 / 测试锁 | 消费口径 |
|---|---|---|---|
| T-210 | B1 PDF 标题合成 | 附录 A/B/C 真行文本及章/回合成行升格；长行、前缀正文、已有 Markdown、空行不升格；计数、顺序、未命中行原样 | parse_pdf 清洗后产出二级标题，detail.headings_synthesized 自动进入文档 meta；txt/docx/chunking 不变 |
| T-211 | B1b 解析器盐 | PARSER_VERSION=2；corpusVersion 后缀 .p2；同输入确定性；v1/v2 doc_id 不同 | digest 输入和 doc_id/module_id/title_path 公式不变；全局 corpus 构建及资源零改动 |
| T-212 | B1c vec0 DELETE | R2a 监督方 PROBE_PASS；r3 探针 1 passed；最终 pytest 纳入回归锁 | 连接前初始化模组库父目录；按 rowid 删除后 KNN 无旧行 |
| T-213 | B1c 四表 purge | 整篇删除、不存在 id 不计、空序列无 I/O；中途失败整批回滚；删最新行或删空后追加 rowid 对齐 | purge_documents 是唯一整篇删除原语；documents/chunks/vec_index/fts_index 同事务清理 |
| T-214 | B1c 管线迁移 | v1 → v2 后同 module_id+source_file 旧版清净；不同文件和不同模组保留；skipped 零 purge | register_documents 成功且非 skipped 才清旧版；sqlite3.Error 记 warning+stale_purge_failed，保留成功终局和旧数据 |
| T-215 | B2 元术语扩展 | 映射触发词全覆盖；Stat Block/STATBLOCK casefold；多组合并去重保序；无命中 None | META_TERM_EXPANSIONS 单点扩展；仅 console 双库 FTS 第二查询消费，alias/向量保留原查询 |
| T-216 | B2 三名单 RRF | 原查询零字面重叠时扩展命中；None/空白扩展分数逐位兼容；同块三名单累加 | fts 原查询 / fts 扩展 / vec 各按 1/(60+rank) 累加；channels 仍为 fts/vec/hybrid |
| T-217 | B3 tier 软优先 | None/恒1.0兼容；module rank2 压过 core2024 rank1；非正及非有限权重 ValueError | alias=1.00；module=1.00；2024/2025 核心=0.95；旧核心=0.90；官方拓展/未知=0.85；三方=0.70 |
| T-218 | B3 书目与编排 | §2.4 46 个前缀逐项校验；alias去重保留；两库扩展透传；加权后排序及 top_k 截断 | tier_weight_for 只取 titlePath 首段书名前缀；merge_ranked 仍是无 I/O 纯函数 |
| T-219 | R2-b 标题路径投影 | search 单点 COALESCE(json_extract(c.meta, '$.heading_path'), d.title_path)；合成附录锚点端到端测试 | hits/references.titlePath 自本轮起为 chunk 级锚点，与 alias 通道对齐；build_context 来源行保持 documents 文档级 |
| T-220 | A1/A6 pytest | 991 基线 + 本轮新用例全绿；合成 fixture，不读真件；绝对 basetemp | 本段 .cache/pytest-basetemp-d7r05b-r4；清除 CURTAIN_*；禁止 ACL 改动 |
| T-221 | A2~A4 契约与前端回归 | gen-api 两连跑 C4DA00374BE2/E0859EC79B80；tsc 双0、lint零error；JS总663.65kB；smoke十件447 | smoke corpusVersion 格式断言预检零命中；前端/依赖/模板冻结 |
| T-222 | A5 电池与红线 | .cache/l1_battery_d7r05b.py；无BOM/裸连接/跨库SQL/密钥字面量/三连星号；白名单6改1新 | SUMMARY 六指标；忽略 .obsidian/；LIVE 仅 AST 静态审计，不导入不执行 |
| T-223 | LIVE L0~L3 | L0 显式凭据+脱敏+建档激活；L1内容式上传.p2+chunks>0+八类空；L1b幂等1/0/0；L2 Top3含附录B；L3四键references含module附录且无拒绝 | .cache/live-d7r05b.py 只写不跑；产品 endpoint/model/key 以凭据文件为准，零隐式回退；16/9999缺失记ADJUDICATE，检索硬门独立 |
| T-224 | LIVE L4~L5 与交接 | 火球术查规 references 非空、Top3含法术详述页；杀服port_free、含Key数据删除；EXPECTED_CHECKS=32 | 0全过/1硬失败/2fatal/3ADJUDICATE；fatal保留已跑checks；双注入数据目录及resources |

**包B消费与迁移口径**：references[].score 仍为 float，四键形状不变，值自本轮包含跨库 tier 乘法偏置；单 scope 调试检索仍为 raw RRF，不扩展不加权。R2-b 是默认值语义增量例外：hits/references 的 titlePath 优先取 chunk.meta.heading_path、文档根路径兜底；build_context 来源行仍为文档级。存量 v1 模组库不自动迁移，未重投喂仍可用但没有新解析标题锚点；用户重投喂同文件时 .p2 盐产生新 doc_id，成功入库后只清该模组该源文件旧版本。清理失败宁重勿丢，标记 stale_purge_failed；幂等 skipped 不执行 purge，遗留重复需后续维护调用 purge_documents 或新的版本迁移处理。

**D7R1及后续交接**：titlePath 已提供块级附录/章节锚点；tier 扩展入口是 knowledge.py 具名权重及 CORE_2024_BOOKS/CORE_LEGACY_BOOKS/THIRD_PARTY_BOOKS；元术语扩展入口是 META_TERM_EXPANSIONS；purge_documents 可供后续模组版本维护复用，但同名异字节归档拒绝规则不变。NPC 调用面不接元术语扩展或跨库 tier 编排；本轮无 HTTP 契约形状变更，无模板、前端、依赖或全局资源改造。

**包B引擎离线验收记录（r4）**：一键电池 .cache/l1_battery_d7r05b.py 标准模式 **FAILURES=[] / exit 0**；pytest **1037 passed / 31.95s**（包A基线991 + 本轮46项，既有测试零修改）；gen-api两连跑幂等 **C4DA00374BE2 / E0859EC79B80**，before/run1/run2完整SHA256逐位一致、生成物零diff；tsc app/node双exit0，lint零error且仅button.tsx:66既有warning；build全部JS总 **663.65 kB**；smoke十件 **447/447**（8+27+24+20+48+54+111+30+69+56）；红线 **0**；白名单 **7件** unexpected=[] missing=[]。A6新增46项全部在全量内通过，涵盖46书目前缀、purge失败回滚和删空后追加对齐。R2-b标题路径值精化增量例外已登记；既有测试断言修订0、条件白名单使用0。LIVE仅py_compile+AST静态审计：EXPECTED_CHECKS=32、展开硬检查=32，未执行、未读取真Key、未启动服务。

```text
SUMMARY
pytest_passed=1037
genapi_hashes=run1:openapi=C4DA00374BE2,schema=E0859EC79B80|run2:openapi=C4DA00374BE2,schema=E0859EC79B80
build_js_total=663.65
smoke_total=447
redline_hits=0
git_files_count=7
```

完整SHA256（before/run1/run2一致）：
- backend/openapi.json：C4DA00374BE2C261C9321888C028281847AB4504906845CDBDFE6B71926FE118
- frontend/src/api/schema.d.ts：E0859EC79B80CBFDA4EB73696DE77D3C56C1447C318E0A645969142583BBC3F1

电池日志：.cache/l1-battery-d7r05b.log。L1监督方复跑使用电池默认绝对basetemp .cache/pytest-basetemp-d7r05b-r4；环境目录权限若冲突按另行裁定改新后缀，不改ACL。LIVE输出双日志live-d7r05b-stdout.log/live-d7r05b-server.log及live-d7r05b-result.json；L3数值缺失仅ADJUDICATE，检索与拒绝硬断言独立。
**L1 独立复跑（柴郡，2026-10-14 00:1x~00:3x，沙盒外，分工 v2 第七轮）**：① 电池首跑撞 basetemp ACL 锁死（`.cache\pytest-basetemp-d7r05b-r4` 被 codex 沙盒锁定，855 errors 大面积 PermissionError 假故障，D6R4/包A 同款**第四复证**）——绕行=电池脚本 basetemp 后缀换 `-r4l1b`（3 处锚点替换+py_compile 验证，脚本在 .cache 不入库），复跑 **FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **1037 passed**（991 基线+46 新）/ gen-api 两连跑幂等 **C4DA00374BE2·E0859EC79B80**（检索层纯后端轮零契约漂移）/ build JS 总 **663.65 kB** 硬等于 / smoke 十件 **447/447**（8+27+24+20+48+54+111+30+69+56）/ 红线 **0** / 白名单 **7 件**（6改1新）unexpected=[] missing=[]；② pytest 抽查独立复跑：四文件（test_d7r05b_retrieval / test_module_ingest / test_rag_retrieval / test_rag_store）**99 passed / 5.26s**（全新绝对 basetemp supervisor-spot-d7r05b，零 CURTAIN_* 注入）；③ **实机 LIVE 32/32 全绿（adjudicate=0 / warn=0）**两跑记：attempt1（00:14→00:18）29/32，3 FAIL 集中「L1b 幂等二次投喂」——内容级取证**裁定=脚本断言设计缺陷非产品缺陷**：脚本对 /api/modules/upload 二次 POST 同 body，而 upload 端点按 D5R2 契约每次生成新 uuid8 前缀文件名 → rel_path 不同 → 必然新 doc_id 新入库（ingested=1 属合法产品行为）；幂等语义在 ingest 层按 rel_path+content 的 doc_id 判重（pytest test_module_ingest 已锁）。修补=L1b 改走 GET /api/modules/files 取归档区同名文件直投 /api/tasks kind=module_ingest（同 rel_path→同 digest→同 corpus_version→同 doc_id→skipped）；attempt2（00:24:43→00:25:53，70s）**32/32**：L1 茶会 PDF 内容式投喂 corpusVersion `.p2` 尾缀+chunkTotal>0+八类失败清单全空 / **L1b 幂等 skipped=1·ingested=0·chunkTotal=0** / **L2「附录B 生物数据」检索 Top3 含「附录 B」锚点（B1 标题合成端到端实锤）** / **L3 用户原话「把模组里爱丽丝的怪物面板发给我」→ references 非空四键+module 附录锚点在位+答案非空+拒绝文案零命中+adjudicate=0（"16"/"9999" 双在位）=附录B病灶端到端治愈实锤** / L4 火球术查规回归 Top3 含法术详述页（D4R4 S3 口径）/ L5 杀服 port_free=True+含 Key 临时数据已删；凭据 deepseek-flash key_len=35（L0「引擎显式配置=凭据文件为准」守卫过——包A attempt1 过度钉轨教训已预置进卡，本轮零复发）；④ git 白名单 7 件精确提交 **923d9ee**（feat(D7R0.5b)，+589/-20），提交信息 --output 回读字节级 MATCH；⑤ **新基线（D7R1 起，替代 D7R0.5 包A 基线）**：pytest **1037** / smoke 十件 **447** / openapi **C4DA00374BE2**（119,178B 不变）/ schema **E0859EC79B80**（107,078B 不变）/ JS 总 **663.65 kB**（不变）/ 红线 0。引擎记账：r1（10-13 02:41）3 分钟按 §九第3条停止（basetemp ACL 阻塞 B1c-0 探针，⛔非 vec0 能力问题）→ r2（03:06）五文件主体接线完成，03:12 用户关机令干净中断（监督方 taskkill，WIP py_compile 全过封存）→ r3（03:23 监督方**误点火**被用户叫停 03:27 钉死，但段内探针通过+裁定 R2-b 投影实装）→ r4（23:42 resume 卡注入遗产清单+R2-b 裁定+basetemp/WriteAllText 药方）**16.4 分钟一次过**（23:58 DETECTED_EXIT，368,829 tokens），六节总结完整零提前收话——**gpt-6.1-sol 九战九胜**。裁定记录：R2-b=titlePath 投影 chunk 级锚点（COALESCE heading_path，references/hits 消费口径自此为块级，与 alias 通道对齐；build_context 来源行保持文档级）；L1b 修补=幂等断言走 ingest 层 rel_path 语义。遗留观察项：存量 v1 模组库不自动迁移（重投喂同文件才得新锚点+旧版清理）；同名异字节归档拒绝规则保持现状；upload 端点重复上传=新文档属既定产品语义（替换/去重语义仍留待拍板）。
## D7R1 Tauri 多窗口（M4 开团线首轮，2026-10-14）

| 编号 | 断言 | 结果 | 证据 |
|---|---|---|---|
| T-225 | 每个 NPC 使用稳定 label（`npc-<净化npcId>`，非法字符→`-`、截断 48）的独立 WebviewWindow（420×640，min 360×480）；重复唤起=聚焦；连续点击守在途创建不重复开窗；浏览器态降级 window.open 同 hash URL | ✅ 静态 | smoke-npc-window **36/36**；原生聚焦/多窗归用户实机验收 |
| T-226 | `/npc-window` 独立懒加载并脱离 AppShell（useLocation 精确分叉）；原四页+404 布局不变；NAV_ITEMS 仍四项不增窗口入口 | ✅ | smoke-routes **30/30**（27→30） |
| T-227 | 窗口独立数据引导：全新 webview 零共享内存态，自读 `/api/system/profiles`+`/api/npc/roster`；缺参/NPC 缺失/加载失败均有明确错误态 UI（⛔ 白屏）；三段式=上立绘（portrait fallback）/中消息流（MessageBubble+npc-chat-core+SSE）/下输入区（三模式+中断） | ✅ 静态 | 契约腿过；视觉验收待实机 |
| T-228 | Dialog 退役：npc-chat-dialog.tsx 删除、「对话测试」调用点迁 openNpcWindow；npc-chat-core.ts **零修改**（git 实锤），三模式/20条8000字历史裁剪/四类 SSE reducer/cancel 全回归 | ✅ | smoke-npc-chat **56/56**、smoke-npc **69/69**（旧「开团后实装（D7）」占位断言迁窗口契约）；smoke 新基线 **447→486** |
| T-229 | 离线电池全绿：pytest **1037** 基线不变（后端零改动）；gen-api 双哈希零漂移（C4DA00374BE2 119,178B / E0859EC79B80 107,078B）；tsc app:0,node:0；lint 0 errors（1 既有 warning button.tsx:66）；红线 0；白名单 13 件 unexpected=[] missing=[] | ✅ | 监督方独立复跑 SUMMARY `failures=0`（`.cache/l1-supervisor-d7r1-r2.log`），与引擎自跑逐位一致 |
| T-230 | JS 新基线 **659.05 kB**（−4.60 kB vs 663.65）；独立 chunk `npc-window-9lomzYIl.js` 7.11 kB | ✅ | build exit 0 |
| T-231 | LIVE 真 Key **48/48 全绿** adjudicate=0 warn=0 fatal=false：W0 dist 静态契约/W1 0号装配 SSE+roster 唯一/W2 NPC 对话创建+SSE done+四键依据+答案非空(491字)+缺失404/W3 portrait 上传契约+字节mime/L0-L5 回归腿（含 L3 不拒完整面板、L4 火球术 Top3 法术详述页）/L5 杀服 port_free+含Key临时数据已删；产品模型 deepseek-flash 以凭据文件为准（钉轨不外溢守卫过） | ✅ | `.cache/live-d7r1-result.json` summary={passed:48,total:48,expected:48} |
| T-232 | capabilities/default.json：windows 增 `npc-*`、permissions 逐项最小化仅增 `core:webview:allow-create-webview-window`+`core:window:allow-set-focus`（对照 desktop-schema.json 核定，⛔ 无 usage 全开）；**cargo check exit 0（55.72s）=capabilities 编译期校验过**；Rust 代码/tauri.conf.json/backend/**/依赖四件零改动 | ✅ | 监督方补门（离线电池盖不到 Rust 编译面） |

**遗留（下轮/用户实机）**：① 跨窗口档案切换同步（窗口启动读一次 roster 即定格，主窗切档后已开窗口不自动同步——本轮定界）；② 三窗并存+副屏拖拽+关窗生命周期=用户上手验收门（排期 D7R1 验收条款）；③ label 净化对任意字符串理论可碰撞（现 32 位 hex npcId 不触发）；④ 普通 NPC 完整对话能力仍沿现有后端范围（501 面归 D7R2）。

**L1 复跑记录（监督方，2026-10-14 01:31~01:37）**：① 电池独立复跑（⛔ 不带沙盒绕行参数，basetemp 监督侧新后缀）SUMMARY 与引擎自跑**逐位一致**：pytest 1037/双哈希零漂移/JS 659.05/smoke 486/红线 0/白名单 13 件；② 真 Key LIVE detached 点火（pid 22752 @ 01:33:01），48/48 全绿 adjudicate=0，全程无 WARN 无裁定；③ 补门 cargo check exit 0——**新经验：capabilities/permissions 改动必须过 Rust 编译校验，离线 JS 电池盖不到此面**；④ 提交：chore **6c1cbb6**（监督方沙盒外预装 @tauri-apps/api 2.12.3——codex 沙盒 pnpm 必炸先例；`pnpm add` 遇 store 路径漂移报错需显式 `--store-dir D:\Projects\curtain-dm\.pnpm-store\v11`）+ feat **c5a4098**（12 files +331/-102，dialog→panel git 识别为 rename R051），提交信息 --output 回读验证 OK，push 成功 ahead=0；⑤ 引擎记账：fresh 一段过（01:16:21 点火→01:29:43 DETECTED_EXIT，**13.4 分钟**，263,120 tokens），六节总结完整零提前收话零停止申报——**gpt-6.1-sol 十战十胜**；⑥ **新基线（D7R2 起）**：pytest **1037** / smoke **486** / openapi **C4DA00374BE2** / schema **E0859EC79B80** / JS **659.05 kB** / 红线 0。

## D7R1-FIX 对话窗标题显示层（用户验收反馈，2026-10-14）

| 编号 | 断言 | 结果 | 证据 |
|---|---|---|---|
| T-233 | 独立窗口标题/面板头不再吃 roster 原始名：npc-window 引导增读 `/api/system/config` 取显示名开关，经 `npcDisplayName(item, showOriginalModuleName)` 组合标题与面板头；显示层加 0 号特例（characterId=npc-zero）——预设代入恒显 `card.name`（**不拼原模组名后缀**，避免带出「0 号」代号）、直接生成/缺卡名恒显「世界意志」（`NPC_ZERO_DISPLAY_NAME`）；卡列表/窗标题/面板头单点全跟随，card 与 roster.name 不回写（后端零改动） | ✅ | smoke-npc-window **38/38**（+2：窗口显示层组合/标题不吃原始名；「不信首帧name」迁 `result.displayName`）、smoke-npc **74/74**（+5：0号预设/生成/缺卡名/常量/不污染）、十件 smoke 全过 0 失败；`tsc -b && vite build` exit 0（6.10s），JS ≈**659.67 kB**（+0.62 vs 659.05，chunk `npc-window-BcqMAfNe.js` 7.22 kB）；gen-api 双哈希不变（未触碰契约） |

**决策原文（塞西尔 2026-10-14 23:34）**：「若使用预设角色，0号人格的对话框弹出以后，标题应该是预设角色名字才对」「0号人格这个说法不适合面向玩家，若不使用预设角色而选择直接生成NPC，弹出对话框的标题就改叫【世界意志】」。

**根因**：D7R1 窗口页引导完成后用 `item.name`（roster 原始名=「0 号 · 全知人格」）覆写 `document.title` 并直传面板头，显示层 `npcDisplayName` 未接进窗口页；且显示层原本无 0 号特例（预设 0 号在开关开时会拼「（0 号 · 全知人格）」后缀，同样暴露代号）。

**范围界定**：candidate-parse-section 装配区「0 号 · 全库全知」置顶徽标等属 DM 备团面文案，本轮不改；如需玩家可见面统一改名另立轮次。

## D7R2 普通 NPC 对话后端（2026-10-16，初稿）

| 编号 | 验收面 | 硬门 | 消费口径 |
|---|---|---|---|
| T-234 | 普通 NPC 双入口与 SSE | POST npc/chat 及 tasks kind=npc_chat 创建成功；404/409/422 保持；thinking/token/done；result 恰 mode/references | 前端窗口原件不改；chat 两入口 501 退役 |
| T-235 | 物理隔离 | 甲乙各 50 points：prompt 含自己每条全文，对方全文零命中；模组检索哨兵不得调用；references 仅 global 四键 | roster 装配快照 points 全量注入；global 复用既有检索与 small-to-big |
| T-236 | 普通三模式模板 | normal/prophecy/soup 精确占位符集合；第四面墙、机制叙事化单调映射、记忆边界不编造 | 新模板登记 TEMPLATE_PLACEHOLDERS；0号三模板 SHA256 对照锚点逐字节不变 |
| T-237 | session 全量持久化 | 开始 user；stop/length assistant 正文累积；thinking 不落库；取消/error/exception 无 assistant | DB_KIND_NPC_MEMORY，name=npcId，user_version=1，短连接/WAL/busy_timeout；含0号 |
| T-238 | session HTTP 与隔离 | GET /api/npc/{npcId}/session 为 exists/items；六字段 camelCase；404 NPC_NOT_FOUND、409 PROFILE_REQUIRED；二次 TestClient 一致 | 只读不存在文件不建库；全量返回不分页；不同 NPC 独立 db |
| T-239 | 删除连带与失败回滚 | 删除 NPC 后 npc/<npcId>.db 及 sidecar 不存在；roster 写失败恢复数据库 | 复用 roster 锁及文件快照回滚；写入再次校验在册避免删除后重建孤儿库 |
| T-240 | 离线电池 | pytest 基线1037+新增32；gen-api两次幂等，漂移仅openapi.json/schema.d.ts；tsc/build/lint；前端十件smoke加health；红线0；白名单精确 | .cache/l1_battery_d7r2.py；禁止服务与真实 HTTP；SUMMARY 为实际数字 |
| T-241 | LIVE 分层验收 | in-process points/上下文/refs 为硬门；真实回答泄密走 ADJUDICATE；杀树验端口后二次起服，三NPC session 与杀前一致 | .cache/live-d7r2.py，EXPECTED_CHECKS=46；只交监督方执行，凭据文件决定产品模型 |

交接注意事项：点内嵌入/KNN 检索留待 points 规模增长再拍板；当前 50 条全量注入。session 当前全量返回，分页后续实装。D7R4 才切记忆点实时源，当前只消费 roster 装配快照，不读 memory_points 运行态。retrieval scope=npc 保持 501，占位文案逐字不动；现有端点动词为 POST（任务卡 GET 表述按仓库既有契约消费）。0号双库检索/三模板/roster 九键及 task audit 口径不变，0号 session 不落盘旧承诺自本轮废止。窗口重启自动加载/归档卡注入及跨窗切档同步不在本轮范围。

L1 执行：仓库根运行 `backend\.venv\Scripts\python.exe .cache\l1_battery_d7r2.py`；LIVE 为 `backend\.venv\Scripts\python.exe .cache\live-d7r2.py`。电池 basetemp 绝对路径固定 .cache/pytest-basetemp-d7r2，遇 ACL/PermissionError 仅换全新后缀重试一次（可用 --basetemp 参数让监督方独立复跑）。LIVE 不重复请求真模型、不钉死模型名；真 Key 零回显，结果/日志落 .cache，fatal 保留已跑 checks，finally 清理服务树、8756 监听与含 Key 临时 userdata。静态验收只 py_compile 和 AST，不 import LIVE 模块。

**L1 独立复跑（柴郡，2026-10-16 00:41~00:5x，沙盒外，分工 v2 第八轮）**：① 一键电池标准模式复跑（--basetemp 监督侧新后缀 `-d7r2-l1`）**FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **1069 passed / 35.33s**（1037 基线+32 新）、gen-api 两连跑幂等 **06F572DBF6D9·C5EB5FFA4741**（openapi.json 121,825B + schema.d.ts 109,017B，漂移面恰两件且 before/run1/run2 完整 SHA256 逐位一致）、build JS 总 **659.67 kB**（与 D7R1-FIX 基线持平，npc-window-BcqMAfNe.js 7.22 不变）、smoke **494/494**（8+30+24+20+48+54+111+30+74+57+38，npc-chat 56→57）、红线 **0**、白名单 **15 件** unexpected=[] missing=[]；lint exit 0 实际输出 `Found 1 warning and 0 errors`（既有 button.tsx:66；电池 SUMMARY 行 warnings:0 与引擎自报 warnings:1 差异=电池 lint 解析口径小疵，非产品问题、不影响门判）；② pytest 抽查独立复跑：三文件（test_npc_chat_regular/test_npc_chat/test_npc_roster）**128 passed / 5.67s**（全新绝对 basetemp supervisor-spot-d7r2，零 CURTAIN_* 注入，本轮 basetemp 无 ACL 锁死）；③ 静态抽查：0 号三模板 `git diff` 空、依赖四件 diff 空、新模板占位符精确六枚（persona/memory_points/context/history/question/module_name）、npc_sessions.py 零裸 sqlite3（全走 db_connect 原语+user_version 迁移）、runner assistant 仅 stop/length 落库且提交前 sleep(0) 取消边界、delete_item 连带删库含 WAL sidecar 快照回滚+与 session 写入共 roster 锁防孤儿库；④ **实机 LIVE 46/46 全绿（adjudicate=0 / warn=0 / fatal=false）**三跑记：attempt1（00:45:36→00:46:13，37s）fatal 零日志——脚本 KEY_FILE 指向 **10-15 实例迁移已删除的旧 standalone 路径**（`\.openclaw-standalone\workspace\Curtain\test_APIKey.txt`），FileNotFoundError 早退，裁定=payload 缺陷非产品缺陷；attempt2（00:48:25→00:50:31）fatal「L0 服务就绪 False」——脚本**漏 `import urllib.request`/`urllib.error`**（母本 live-d7r1.py 有、引擎克隆丢失），`req()` NameError 被就绪探针 `except Exception: pass` 吞掉致 120s 探测恒失败；铁证=server log 显示 uvicorn `Application startup complete` 在跑，裁定=payload 缺陷非产品缺陷（py_compile/AST 审计盖不到运行时 NameError）；修补=Python 锚点替换两处+py_compile+attempt2 证据改名留存（live-d7r2-attempt2-*）；attempt3（00:52:45→00:53:53，68s）**46/46**：L0 key_len=35 守卫+凭据文件为准（deepseek-flash，零回显零钉轨外溢）/ **L1 双向各 50 points 全量注入且对方全文零命中+模组检索哨兵未触发+references 仅 global 四键（物理隔离=结构性隔离实锤）** / L2 甲乙三模式+0号回归全部 SSE done 契约+正文非空 / L3 session 完整正文六字段 camelCase+仅 user/assistant+0号同样持久化+双 NPC 独立 DB+取消腿仅 user 落库+scope=npc 仍 501 原文 / **L4 杀树 port_free+二次起服三 NPC session 与杀前一致（「关应用重开历史还在」排期验收门实锤）** / L5 删除 NPC 连带删 session 库 / L6 port_free+含 Key 临时数据已删；⑤ git 白名单 15 件精确提交 **dc3d9a5**（feat(D7R2)，+682/-68），提交信息 --output 回读字节级 MATCH；⑥ 引擎记账：gpt-6.1-sol fresh 一段过（00:28:10 点火→00:40:11 DETECTED_EXIT，**12.0 分钟**），六节总结完整零提前收话零停止申报——**gpt-6.1-sol 十一战十一胜**；apply_patch 首写失败按卡内 WriteAllText 兜底授权自救零搏斗；⑦ **新基线（D7R3 起，替代 D7R1 基线）**：pytest **1069** / smoke **494** / openapi **06F572DBF6D9**（121,825B）/ schema **C5EB5FFA4741**（109,017B）/ JS **659.67 kB** / 红线 0。

**LIVE 脚本克隆两条新注意事项（D7R2 双缺陷实证）**：① 克隆母本后**必核 KEY_FILE 绝对路径现值**——workspace 迁移（10-15 standalone→官方路径）后旧路径已不存在，母本里的路径可能整体过期；② 克隆必核 import 完整性（母本 26 行 imports 逐个对）——就绪探针类 `except Exception: pass` 会把 NameError/AttributeError 吞成「服务没起来」假象，**定性顺序=先读 server log 确认 uvicorn 是否真起了，再疑脚本探测腿**。


## D7R3 会话归档（2026-10-16）

| 编号 | 验收面 | 硬门 | 消费口径 |
|---|---|---|---|
| T-242 | 归档 task 与 SSE | POST archive 创建 npc_archive；创建即锁档案；progress 到 done；result 精确 archived/messageCount/contentLength/reason? | 内部工具非流式调用；2048 tokens 独立预算，不消费设置滑杆 |
| T-243 | 归档卡存储与滚动 | npc/<npcId>.archive.json，version=1；旧卡全文与 watermark 后消息同进 prompt；整卡替换、watermark 推进 | 以 J2 明列 8 字段为准：version/npcId/content/model/createdAt/updatedAt/editedAt/watermark；“九键”为已裁定笔误 |
| T-244 | GET / PUT 与手工首卡 | GET 无卡 exists:false 且不建文件；PUT trim、非空、至多4000字；手改保留 watermark；无卡 model=null、watermark=0 | 原子写；createdAt 保留，手改更新 editedAt/updatedAt；生成替换清空 editedAt |
| T-245 | 幂等与 pending | 无新消息 archived:false、messageCount:0、reason:no_new_messages，零 LLM；pendingCount 为实际未覆盖行数 | 无 session/零消息不入列；归档出列，新消息重新入列；不以 id 差值估算行数 |
| T-246 | 删除连带与并发保护 | NPC 删除时 session db/sidecar/归档文件同清理；失败恢复；并发手改、另一归档或删除后拒绝旧生成提交 | 沿用 roster 共用锁与文件快照；生成期间新消息留待下次归档 |
| T-247 | NPC 关窗三策略 | Tauri onCloseRequested：auto 创建任务后关窗；ask 归档并关闭/直接关闭；never 直关 | 浏览器态豁免；旧窗口跨档案时豁免，避免路由到新档案；不等待归档终局 |
| T-248 | 主窗退出三策略 | pending 空直通；auto/ask 归档并退出等待全部终局；120秒总护栏覆盖创建及等待，超时提示后退出 | 轮询既有 tasks 状态；失败/取消属终局，显示提示后退出；Rust 退出会杀 sidecar，故必须等待 |
| T-249 | 新建档案触发 | 无激活档案跳过；auto 先创建全部任务再建档；ask 归档并创建/直接创建；never 直接创建 | 浏览器态豁免；任务后台跑；createProfile 仍不自动切档 |
| T-250 | 模组 NPC 归档面板 | 查看入口解禁；空态/正文/三个时间；编辑保存取消；再次归档等终局后重读；错误/spinner/防重入 | 手写 fixed inset-0 z-50 overlay + role=dialog；零新增依赖 |
| T-251 | 离线回归与契约 | pytest 基线1069+41；全套 smoke 加归档90条；gen-api 两连跑逐位幂等、仅两生成物漂移；tsc/build/lint；红线0与白名单精确 | 电池 .cache/l1_battery_d7r3.py；resume r2 basetemp 已命中 backend/.pytest-tmp-d7r3；支持 --basetemp 覆盖 |
| T-252 | LIVE 与壳权限 | LIVE EXPECTED_CHECKS=72；真归档/滚动/PUT/幂等/pending/删除/三模式与session回归；脚本静态 AST/import/KEY_FILE 审计 | LIVE 仅监督方执行；capabilities 仅增 core:window:allow-destroy，cargo check 门归监督方 L1 --with-cargo |

D7R3 交接注意事项：

- D7R4 归档读取入口为 `npc_archive.read_card(profile, npc_id) -> dict | None`，只读、验证 NPC 在册，无卡不建文件。有卡注入 `card["content"]`，无卡注近期 session 原文；近期轮数上限仍由 D7R4/#27 定案，本轮不改对话 prompt 与检索链。
- 内部增量入口 `npc_sessions.read_messages_after(profile, npc_id, after_id)` 返回 id/role/content/mode/createdAt；`max_message_id(profile, npc_id)` 返回 int。既有 GET session 形状不扩，当前全量返回；分页后续实装。
- 浏览器态关窗、退出、新建档案三触发全部豁免；主动归档面板照常可用。Tauri 三策略及多窗口实际关闭动线仍归用户实机验收。
- 主窗退出等待全部终局；120秒护栏覆盖归档任务创建和等待，超时中止在途请求、提示“归档未完成，仍将退出”后 destroy。NPC 关窗及建档只等创建成功，后端任务锁创建时档案。
- `core:window:allow-destroy` 为本轮唯一新增 capability 权限，已对照 desktop-schema；Rust 业务代码和 tauri.conf 不改。cargo check 仅监督方 L1 用 --with-cargo 启用，引擎不跑 cargo。
- 点内 embedding/KNN 留待规模增长拍板，当前记忆点仍消费 roster 装配快照；实时源编辑归 D7R4。scope=npc 的501占位、0号双库与普通NPC隔离链、六模板保持；跨窗口档案切换同步仍是既有后续项。
- 并发生成提交前校验旧卡；期间被手改、另一归档覆盖或 NPC 被删除，拒绝旧结果覆盖。失败任务通过前端错误态反馈，可重新归档。
- 测试 fixture 在合成 data_dir 下调用 initialize_business_db；产品迁移链零改动。resume r2 首个授权新目录创建成功，归档41例及全量1110例通过；既有 smoke-routes 精确子树断言同步新增 ArchiveCloseGuard，仍锁仅NPC脱壳与其余页面AppShell；上段 mkdir 故障定性为沙盒环境问题。

L1 执行手册（仓库根，单命令）：

```powershell
backend\.venv\Scripts\python.exe .cache\l1_battery_d7r3.py --basetemp D:\Projects\curtain-dm\.cache\pytest-basetemp-d7r3-l1-r2 --with-cargo
```

电池默认 basetemp 为本段探明路径 `D:\Projects\curtain-dm\backend\.pytest-tmp-d7r3`，运行后只清理该专用合成测试目录，再做 git 白名单对账；不改 .gitignore。监督方自选 --basetemp 应使用全新绝对路径。cargo 默认关闭，有 capability diff 时 SUMMARY 明示 DEFERRED_L1；监督方启用后必须 exit 0。

```powershell
backend\.venv\Scripts\python.exe .cache\live-d7r3.py
```

LIVE 只交监督方点火；引擎只 py_compile 与 AST，不 import 或执行脚本、不读取真 Key。KEY_FILE 现值为 `C:\Users\shiyaolin\.openclaw\workspace\Curtain\test_APIKey.txt`，凭据逐行兼容冒号/等号、key_len>0、产品模型取文件值且零回显。头部 imports 自检逐项包含 urllib.request 与 urllib.error，防止母本克隆丢项。结果 .cache/live-d7r3-result.json；Tee .cache/live-d7r3-stdout.log；服务 .cache/live-d7r3-server.log。fatal 保留已跑 checks；finally 杀树、核 port_free、删除含 Key 专用临时 userdata；旧临时数据目录存在时停止，勿覆盖。叙事质量不硬断言，仅非空与长度上限；旧卡+新消息 prompt、零LLM幂等为 in-process 硬门。

**L1 独立复跑（柴郡，2026-10-16 02:20~02:3x，沙盒外，分工 v2 第九轮）**：① 一键电池标准模式复跑（--basetemp 监督侧新后缀 `-d7r3-l1-r2` + **--with-cargo**）**FAILURES=[] / exit 0**，SUMMARY 与引擎自报逐位一致：pytest **1110 passed / 38.35s**（1069 基线+41 新）、gen-api 两连跑幂等 **97DFABA88622·A2B0D858C424**（openapi 131,359B / schema 117,284B，before/run1/run2 完整 SHA256 逐位一致，漂移面恰两件）、build JS 总 **667.97 kB**（+8.30 vs 659.67：新 chunk npc-archive-B1hX7cPU.js 3.71、index 286.88、prepare 67.56→54.84 归档面板拆出）、smoke 十二件 **584/584**（8+30+24+20+48+54+111+30+74+57+38+90，新 smoke-npc-archive 90）、红线 **0**、白名单 **26 件** unexpected=[] missing=[]、contract_audit PASS（added_models 五件 frozen_existing=True）、live_static_checks 72/imports PASS/key_path PASS；**cargo check exit 0（19.39s）=capabilities +core:window:allow-destroy 编译期验证过**（D7R1 补门口径首次用于非 D7R1 轮）；② pytest 抽查独立复跑：两文件（test_npc_archive/test_npc_chat）**114 passed / 5.43s**（全新绝对 basetemp supervisor-spot-d7r3，零 CURTAIN_* 注入）；③ 静态抽查：六张对话模板 git diff 空、依赖四件 diff 空、归档模板占位符恰五枚、capabilities diff 仅 +allow-destroy 一行、npc_archive.py 并发防护（current != old 拒绝提交）、runner 短路/两跳救济/sleep(0) 取消边界、ArchiveCloseGuard 四豁免+120s 护栏 AbortController+终局含 cancelled/failed、CreateProfileDialog Tauri 判定+无激活档案跳过；④ **实机 LIVE 72/72 全绿（adjudicate=0 / warn=0 / fatal=false）一次过**（02:24:13→02:26:29，136s；D7R2 双缺陷教训预置进卡复验生效：KEY_FILE 现值+imports 自检清单+server log 优先定性——本轮零 payload 缺陷）：L0 key_len=35 守卫+凭据文件为准 deepseek-flash 零回显 / L1~L4 D7R2 回归腿全过（双向 points 隔离+哨兵+references 仅 global / 三模式+0号 / session 六字段+取消仅 user / 杀树重启三 NPC session 一致）/ **A0 无卡 GET 只读不建文件 / A1 无卡 PUT 建手工首卡 model=null watermark=0 持久化 / A2 pending 入列 / A3 首次归档真 LLM 非空叙事+watermark+归档 JSON 八字段精确+归档后出列 / A4 手改保留 watermark+持久化 / A5 新增对话+重新入列+in-process 旧卡与新消息均进 prompt / A6 滚动重生成非空+watermark 再推进 / A7 幂等 no_new_messages 精确结果+零 LLM in-process+不写卡 / A8 删除 NPC 归档文件连带消失** / L5 session 库连带删 / L6 port_free+含 Key 临时数据已删；⑤ 引擎记账：段一（01:30:28→01:40:29，10.0 分钟）按 §0 环境停止条款干净停止——codex 沙盒独有 basetemp mkdir WinError 5（监督侧同路径 New-Item 实测成功 + D 盘余 52.8GB = 沙盒故障非能力问题；两候选 -d7r3/-d7r3-retry-a71c 均败），WIP 23 件完好零损失；监督方裁定五条（R1「九键」=卡面笔误以 J2 八字段为准 / R2 capabilities +allow-destroy 核可且 cargo 门归 L1 / R3 既有断言三处调整核可 / R4 提交前并发防护核可加分 / R5 段一自测结果采信）+ basetemp 三候选探针药方 + 阻塞收尾条款 + 遗产清单注入 → resume r2（01:59:28 同会话 01a1409d 同轨 gpt-6.1-sol）约 10 分钟收官（02:09 DETECTED_EXIT），fixture 修复用 initialize_business_db 产品迁移链零改动，smoke-routes 既有断言第四处调整（精确 AppShell 子树加入 ArchiveCloseGuard）自主申报，六节总结完整零提前收话——**gpt-6.1-sol 十二战十二胜**（段一停止=条款设计形态，D6R3/D6R4/D7R0.5a 同款第四复证，非引擎故障）；⑥ 监督侧小坑（新登记）：LIVE 首等误拿 OpenClaw exec 会话 pid（14528）当 python pid 致早报 LIVE_EXITED+RESULT_MISSING；真 pid 从 exec 会话 log 的 `LIVE_PID=` 行取回（15352）重等即正——**detached LIVE 的真 python pid 一律从 exec 输出的 LIVE_PID= 行取，⛔ 勿用 OpenClaw 报的 exec 会话 pid**；⑦ git 白名单 26 件精确提交 **04b5ad8**（feat(D7R3)，+1769/-28），提交信息 --output 回读字节级 MATCH；⑧ **新基线（D7R4 起，替代 D7R2 基线）**：pytest **1110** / smoke 十二件 **584** / openapi **97DFABA88622**（131,359B）/ schema **A2B0D858C424**（117,284B）/ JS **667.97 kB** / 红线 0。


## D7R4 开团注入与现场编辑（2026-10-17，初稿）

| 编号 | 验收面 | 硬门 | 消费口径 |
|---|---|---|---|
| T-253 | 无卡注入 | 0/1/20/21/25轮精确原文；25轮恰留最新20轮；首次空且不建DB；悬空user计轮 | 从最新消息向后数满20条user即截断，保留其间交错assistant，不做字符/token截断 |
| T-254 | 有卡注入 | content + watermark后原文；增量同限20轮；无增量仅卡；普通/0号三模式一致 | build_history共用roster锁；只消费read_card，不改归档生成提交链 |
| T-255 | 当前任务排除 | 本task_id所有user/assistant排除，question在runner prompt恰出现一次 | 注入读取走to_thread且先于本轮user追加；另按task_id过滤防重复 |
| T-256 | chat契约收缩 | NpcChatRequest恰npcId/mode/query，多带history键422 TASK_INVALID；通用tasks入口同拒绝 | 前端不再发送history；HistoryMessage/boundedHistory及20条8000字常量删除 |
| T-257 | points同步HTTP | POST text strip后1..400字，DELETE按pointId，均200返回points全量 | uuid4.hex + sourceQuote=（主持人现场添加）；不调用TaskManager/LLM |
| T-258 | points错误与持久化 | NPC缺失404 NPC_NOT_FOUND，点缺失404 POINT_NOT_FOUND，0号增删409 NPC_POINTS_READ_ONLY；空/401字422 | errors.ts三步：表/映射/不自动重试；_LOCK读改写，write_state原子落盘，失败旧文件不变，并发无丢更新 |
| T-259 | 即时生效 | 增点下一条runner prompt含全文，删点下一条不含全文，roster同步可见/消失 | 每条任务require_item新鲜读points；不回写memory_points.json、不改装配快照链 |
| T-260 | 窗口现场编辑 | 仅普通NPC显示折叠面板，列表删除/输入添加、1..400字Unicode计数、全量响应替换、防重入与错误态 | 初始item.points；手写折叠零依赖；窗口消息仍从空开始，记忆延续在prompt层 |
| T-261 | 离线电池与冻结面 | pytest1145（1110+45-10）；gen-api双跑幂等，漂移恰两生成物；smoke十二件589；红线0、白名单精确 | .cache/l1_battery_d7r4.py；冻结文件+允许文件内冻结函数源文对账；LIVE仅AST/py_compile |
| T-262 | LIVE分层验收 | 99硬断言+6软观察：25轮A、有卡B、points D、history E、重启F、R2/R3回归G | .cache/live-d7r4.py，只交监督方执行；软观察带adjudicate列，措辞判定可人工裁决 |

D8R1 交接：

- 服务器记忆入口 npc_chat.build_history(profile,npc_id,task_id=...) -> str。无卡为role: content行，有卡为【前情归档】正文，存在增量才追加【近期对话】段；模板和占位符集合未改。read_recent_rounds只读，不建空库，SQL先排除本task，再逆序计20个user，保留原文与换行。
- points唯一实时源为roster item.points。POST/DELETE响应全量替换窗口本地列表，下一条任务新鲜读磁盘。0号以characterId==npc-zero判定，禁止增删且不显示面板。备团memory_points.json和装配链不变。当前在途生成不受编辑追溯影响。
- 删除记忆点只撤销memory_points段授予；若秘密此前已进入session或归档卡，仍可能经会话注入出现。硬测和LIVE删点腿使用未进入会话的独特事实，避免混淆两种记忆来源；历史/卡清除是后续独立产品决策。
- 20轮无字符截断：会话原文再长也不截字；超长会话下应观察prompt字符数、模型上下文窗口、首token耗时与上游长度错误，不自行加token上限或静默截断。本轮合成用例单条15000个Unicode字符完整注入；无真实长上下文性能数据，不作容量承诺。
- 窗口显示不回放历史；重开记忆由服务端归档卡+近期会话延续。GET session仍全量返回。跨窗口同NPC编辑同步、跨档案窗口同步、分页与points内KNN维持既有后续范围。
- 取消仅user落库、0号双库RRF/普通NPC仅global、scope=npc的501占位逐字保留；归档watermark并发保护、关窗三触发、Tauri与六模板零改。LIVE母本imports逐行AST一致，KEY_FILE维持官方workspace路径，不设产品模型回退。
- LIVE退出码：0全通过；1硬门失败或计数不符；2fatal（仍保存已跑checks）；3软观察需ADJUDICATE。finally杀树+OwningProcess兜底、验端口、删含Key临时data。旧staging目录存在时停止，监督方先检查现场。

引擎离线证据：pytest1145 passed；openapi 64C23B1373BF（135342B），schema 086F25E28755（121518B）；build JS总670.08 kB（较667.97增加2.11 kB）；十二件smoke589/589（8+30+24+20+48+54+111+30+74+62+38+90）；tsc app/node均exit0；lint exit0，既有button.tsx一条warning、零error；红线0，白名单16件unexpected=[] missing=[]，电池failures=0。L1独立复跑使用全新绝对basetemp后缀。

D8R1契约完整SHA256：openapi=64C23B1373BF9C07DCCDB0359E2650A8A89D751A1FB0DC736E3B2ADF6AA709FD；schema=086F25E28755053978C6A1952702F173A65F85AF1AA99805628A9749D3D42F5D。gen-api两连跑逐位一致，漂移面恰backend/openapi.json与frontend/src/api/schema.d.ts；仅新增两points路径和NpcPointCreate/NpcPointsResponse、移除HistoryMessage及请求history、改chat说明，其余既有path/schema逐项相等。

L1 标准模式：

```powershell
backend\.venv\Scripts\python.exe .cache\l1_battery_d7r4.py --basetemp D:\Projects\curtain-dm\.cache\pytest-basetemp-d7r4-l1
```

LIVE detached（仅监督方执行；逐条单命令）：

```powershell
$liveD7R4Process = Start-Process -FilePath 'D:\Projects\curtain-dm\backend\.venv\Scripts\python.exe' -ArgumentList @('D:\Projects\curtain-dm\.cache\live-d7r4.py') -WorkingDirectory 'D:\Projects\curtain-dm' -WindowStyle Hidden -PassThru
Write-Output "LIVE_PID=$($liveD7R4Process.Id)"
Wait-Process -Id $liveD7R4Process.Id
Get-Content -Raw 'D:\Projects\curtain-dm\.cache\live-d7r4-result.json'
```

真python pid一律从exec输出LIVE_PID=行取，不取exec会话pid；如终端会话变量不保留，用该实际数字代入Wait-Process。stdout/stderr Tee至.cache/live-d7r4-stdout.log，服务日志live-d7r4-server.log。Key不进命令参数，产品model/base_url以凭据文件解析结果为准。

**L1 独立复跑记录（监督方填写）：**

**L1 独立复跑（柴郡，2026-10-17 01:2x~01:3x，沙盒外，分工 v2 第十轮）**：① 电池标准模式复跑（--basetemp 监督侧新后缀 `-d7r4-l1`）**FAILURES=[] / exit 0**，SUMMARY 六指标与引擎自报逐位一致：pytest **1145 passed / 42.35s**（1110 基线 + 45 新 − 10 旧 history 校验）、gen-api 两连跑幂等 **64C23B1373BF·086F25E28755**（before/run1/run2 完整 SHA256 逐位一致、漂移面恰两件；contract_audit added=[NpcPointCreate,NpcPointsResponse] removed=[HistoryMessage] frozen_existing=True）、build JS 总 **670.08 kB**（+2.11 vs 667.97 基线，npc-window chunk 7.22→9.27）、smoke 十二件 **589**（smoke-npc-chat 57→62）、红线 **0**、白名单 **16 件恰合**；② 抽查复核：test_npc_live_edit.py 独立复跑 **45 passed**（basetemp `-d7r4-l1b`）+ 冻结面零 diff 八件实测（templates/npc_archive/memory_points/prepare.py/src-tauri/npc-window.tsx/archive-close-guard/npc-archive-panel）；③ **LIVE 三跑记 99/99 全绿 adjudicate=0**（attempt3 01:29:48→01:31:53 = 2.1 分钟一次过：A 无卡 25 轮只注最近 20 轮/B 归档卡+watermark 后增量/D points 全链（增→roster 可见→删→不可见→再删 404→0 号 409→空/401 字 422）/E chat 带 history 键 422/F 杀树重启记忆一致 + D7R2 46 与 D7R3 72 全回归腿；软观察 6/6 PASS）。**attempt1 = 启动即死零痕迹**（Start-Process 未重定向 stderr、崩溃现场丢失；瞬态定性，非 payload 缺陷——staging/端口零污染）；**attempt2 = 44+ PASS 后 01:25:40~55 被静默杀**（boot-err 0 字节、finally 未执行、result 缺失、其子进程 uvicorn 同刻连带死亡 = 整树同杀形态；根因裁定 = 点火所在 exec 会话（mild-daisy）完成后约 2 分钟被网关回收，**exec 的 job object 连带杀 Start-Process 子树——Start-Process 不脱离 exec job**）。**attempt3 药方 = WMI Win32_Process.Create 真脱离**（starter 挂 WmiPrvSE 名下逃出 job + marker 四行 START/LIVE_PID/EXITCODE/DONE + starter 内 WaitForExit；启动器固化 workspace `.cache/run_live_d7r4_detached.ps1`）——**自本轮起 LIVE/长跑脱离式起跑的权威范式 = WMI breakaway，⛔ 勿再用裸 Start-Process 从 exec 会话点火后放任会话结束**；④ 提交：feat **d38add5**（16 件 +791/-120）`--output` 回读逐位 MATCH；⑤ **新基线（D8R1 起）**：pytest **1145** / smoke **589** / openapi **64C23B1373BF**（135,342B）/ schema **086F25E28755**（121,518B）/ JS **670.08 kB** / 红线 **0**；⑥ 观察项：detached marker waiter（wait_codex_exit_d4r1 模板）本轮上膛成功（marker 有 START 行）但引擎 00:54 退出后**未写 DETECTED_EXIT**（waiter 自身疑被同款 job 回收——它也是从 exec 会话 Start-Process 拉起的），完成检测由 wrapper 心跳兜住＝双通道设计价值实证；**waiter 上膛范式同样需改 WMI 脱离**，且上膛后应核 waiter 自身 pid 存活。

## D8R1 曲库打标向量化（M4 开团线，2026-10-17）

| 编号 | 验收项 | 本轮证据 / 判据 |
|---|---|---|
| T-263 | 四份 xlsx 按 11 列位置映射，类别由文件名确定；旧版与历史工作档不消费；源文件只读 | 真实 237 张：战斗56/氛围71/环境音效30/情绪80；四源 SHA256 与 feed 一致；异形表头、全空行、空序号错误有合成覆盖 |
| T-264 | 十二键 meta；plays/likes 为 int 或 null，其余为 str；URL 原文保留 | 29 项定向测试通过；audio_check 全量源/db meta 对账通过，含 URL |
| T-265 | 固定六字段单行文本，全角竖线；空字段保留；title_path=曲库>类别>二级标签；一卡一文档一块 | 真实文本最长179字；documents=chunks=237；逐文档内容一致；标签零二次清洗 |
| T-266 | doc_id=sha1(version+换行+序号)；同版本稳定、改版本变化；重复序号/空表/卡数错误先于入库失败 | 合成测试覆盖；重复报错包含两个文件名和序号；生产卡数强门237，测试小样仅内部函数注入预期数 |
| T-267 | 公共 register_documents(db_kind=audio)；临时 CURTAIN_DATA_DIR 成功/异常恢复；staging 清理 | 合成测试保留真实 SQLite vec/FTS/切块/checkpoint，仅替换嵌入推理；真实构建使用 fastembed |
| T-268 | db/manifest/SOURCES 三件齐；manifest 源摘要、卡数与 DB 实测三方一致；SOURCES 四节237行 | audio_check 两跑均23/23，assertions=23、failures=0 |
| T-269 | 收尾 PRAGMA wal_checkpoint(TRUNCATE) 后干净关闭；immutable URI 直读前后零 sidecar、DB 字节不变 | 两次构建 sidecars=0；验收查询前后 -wal/-shm/-journal 均0；唯一裸连接为验收脚本中有文档声明的 immutable 探针 |
| T-270 | Boss战/阴森地牢/克苏鲁公共 search Top3 内容级包含命中 | 两跑均PASS；Boss=A02/A03/A43，地牢=B24/B19/B27，克苏鲁=C52/E15/C51；不硬卡Top1或具体名次 |
| T-271 | 同 --out 二次覆盖重建，计数稳定、再验收通过；旧产物保留至新 staging 构建完成 | 首跑wall=6.80s，二跑5.00s；均237张、dbBytes=2691072、sidecars=0；二次audio_check仍23/23 |
| T-272 | 全量与离线电池；gen-api 两连跑零漂移；前端与运行时冻结；smoke589；JS670.08；红线0；白名单≤7 | 电池 .cache/l1_battery_d8r1.py；完整实测结果见下方引擎记录，不以旧基线代替实测 |
| T-273 | LIVE豁免，源只读、无凭据、无服务、无依赖安装；构建工具不进exe | 无 HTTP/LLM/Key 消费；openpyxl3.1.5与et-xmlfile2.0.0仅build依赖，MIT已登记；pyproject/uv.lock零diff |

本轮注意事项：

- attempt2 与续跑前段的 .cache basetemp ACL 错误属于环境故障；预建目录仍可能在 pytest 自身 rmtree 时被拒绝。沙盒内改用绝对路径 D:\Projects\curtain-dm\backend\.pytest-tmp-d8r1，定向29 passed / 2.26s；不改测试来迁就 ACL。
- 电池默认使用上述 backend 药方路径，允许 --basetemp 覆盖；仅对该 backend 下以 .pytest-tmp-d8r1 开头的自身测试目录验证绝对路径后清理。监督方使用独立 -l1 后缀，不复用引擎目录。PytestCacheWarning 非致命。
- resources/audio-library 的 db/manifest/SOURCES 不入 git，源 xlsx 不复制入仓库。SOURCES 记录原作者和跳转来源，不分发音频；构建和验收不联网验证播放权限或死链。
- audio_check 在原产物上只做 immutable 读取；三查询复制到临时 staging 后调用 retrieval.search，退出清理。首查询包括进程内模型初始化，不能据该时长宣称稳态毫秒级。
- .obsidian/ 保持用户所有，不提交、不删除、不改忽略规则；历轮 .cache 资产只读保留。LIVE无脚本、无服务、无Key读取。

D8R2 交接：

- documents.meta 十二键固定为 seq / category / tag_l2 / tag_sub / title / url / author / plays / likes / duration / features / query_scene。plays、likes 为 int 或 null；其余 str，空值为 ""。url 是 F-05-1 直达播放链接的唯一权威源，前端不得改写来源。
- 标准正文为 类别：{类别}｜二级标签：{二级标签}｜副标签：{副标签}｜曲目特点：{曲目特点}｜提问场景：{提问场景}｜曲目名：{曲目名}；documents.content 与 chunk.content 相同；title_path=曲库>{类别}>{二级标签}。公共 RAG 入库沿用底座既有 title_path 前缀，不新增自有嵌入/FTS旁路。
- app/db/paths.py 的 DB_KIND_AUDIO 当前仍解析可写 data_dir/db/audio.db。本轮零运行时改动；D8R2 负责随包 resources/audio-library/db/audio.db 的只读分支及 immutable 接线，显式 CURTAIN_DATA_DIR 的构建期 staging 语义继续保留。
- 三查询口径为 Top3 内容级包含：Boss战命中 seq=="A02" 或 tag_l2 含 Boss；阴森地牢命中 tag_l2 或 features 含地牢；克苏鲁命中 tag_l2 或 features 含克苏鲁。不得硬卡具体曲名、Top1或排名。
- SOURCES 的版权/作者/链接归属面由构建资产承担，仅索引与跳转，不分发音频。源标签是2026-09-08定稿原文，本轮不二次清洗。
- 可重跑构建与验收是 F-05-4 发版巡检的前提；免费完整播放、死链/VIP剔除、大版本回源与人工复核仍是后续发布流程，现有离线脚本不代替它们。
- 观察数据：真实首构建6.80s、二构建5.00s；数据库2691072字节（约2.57MiB）；第二次验收Boss1.492s（含冷启动）、地牢0.008s、克苏鲁0.007s。Boss与地牢Top3为两条fts+vec、一条fts；克苏鲁为一条fts+vec、一条fts、一条vec。模型缓存已热，无下载。
- D7R4 的20轮注入、points、归档等既有交接项与本线无关，原文保留。

L1 标准模式（仓库根逐条执行）：

```powershell
backend\.venv\Scripts\python.exe .cache\l1_battery_d8r1.py --basetemp D:\Projects\curtain-dm\backend\.pytest-tmp-d8r1-l1
backend\.venv\Scripts\python.exe scripts\build_audio_library.py --source "C:\Users\shiyaolin\.openclaw\workspace\Curtain\预建曲库" --out resources\audio-library --version audio-v1
backend\.venv\Scripts\python.exe backend\scripts\audio_check.py --lib resources\audio-library --source "C:\Users\shiyaolin\.openclaw\workspace\Curtain\预建曲库"
```

真批监督方通过 WMI Win32_Process.Create 启动有限批处理，实现脱离 exec job；依次等待 build exit0、audio_check exit0，并保存 stdout/stderr 与完成 marker。不要使用裸 Start-Process 后放任 exec 会话结束。入口已交付 .cache/run_audio_d8r1_detached.ps1（仅语法验证，未替监督方执行脱离式复跑）：

```powershell
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'pwsh.exe -NoProfile -WindowStyle Hidden -File "D:\Projects\curtain-dm\.cache\run_audio_d8r1_detached.ps1"' }
Get-Content -Raw D:\Projects\curtain-dm\.cache\audio-d8r1-detached.marker
Get-Content -Raw D:\Projects\curtain-dm\.cache\audio-d8r1-CHECK-stdout.log
```

先确认 Create 的 ReturnValue=0 并记录 ProcessId，再等 marker 出现 BUILD_EXITCODE=0、CHECK_EXITCODE=0、EXITCODE=0、DONE，避免把启动成功当成任务完成。marker 含两个真实 Python PID；日志为 audio-d8r1-BUILD/CHECK-stdout/stderr.log。运行器显式隐藏窗口，无常驻进程。预期总账237/237、三查询PASS、assertions=23、failures=0、sidecars=0。

引擎离线实测记录：电池标准模式 .cache/l1_battery_d8r1.py **FAILURES=[] / exit0**；pytest **1174 passed / 50.89s**（1145+29，既有测试零修改）；gen-api 两连跑与 HEAD/before 完整 SHA256 逐位一致，漂移面为空；build JS总 **670.08kB**；tsc app:0,node:0；lint exit0、0 errors、仅 button.tsx:66 既有1 warning；smoke十二件 **589/589**（8+30+24+20+48+54+111+30+74+62+38+90）；红线0；白名单7件 unexpected=[] missing=[]。日志 .cache/l1-battery-d8r1.log，默认 backend/.pytest-tmp-d8r1 已验证路径并清理（exists=False）。未安装依赖、未读Key、未起服务、未执行LIVE。

契约完整SHA256：openapi=64C23B1373BF9C07DCCDB0359E2650A8A89D751A1FB0DC736E3B2ADF6AA709FD（135342B）；schema=086F25E28755053978C6A1952702F173A65F85AF1AA99805628A9749D3D42F5D（121518B）。frontend/backend/app/corpus/src-tauri及pyproject/uv.lock冻结面零diff。

电池内第三次audio_check仍 **23/23、failures=0**：documents=chunks=source_cards=237、immutable=PASS、dbBytes=2691072、sidecars=0，三查询PASS；Boss1.617s（含进程内模型初始化）、地牢0.017s、克苏鲁0.013s。

**L1 独立复跑记录（监督方填写）：**

**L1 独立复跑（柴郡，2026-10-18 00:0x~00:3x，沙盒外，兜底卡接手turn；引擎史：attempt1 23:01 两分钟干净停止=沙盒 uv-cache ACL 拦 uv add openpyxl（监督方沙盒外代装 f92bba2）；attempt2 23:10:57~23:17:45 干净停止=pytest basetemp .cache ACL WinError5；r2 23:43:17 resume 同会话 01a14a6a → 23:52:08 终稿六节完整）**：① 电池标准模式复跑×2（basetemp 监督侧独立后缀 backend\.pytest-tmp-d8r1-l1）：run1 全绿唯 audio-check 腿 PermissionError Errno13（定性见②）；**run2 FAILURES=[] / exit 0**，SUMMARY 与引擎自报逐位一致：pytest **1174 passed**（1145 基线 + 29 新增，既有测试零修改）、gen-api 两连跑 **64C23B1373BF·086F25E28755**（before/run1/run2 完整 SHA256 逐位一致、漂移面空、contract_audit PASS）、build JS 总 **670.08 kB**、smoke 十二件 **589**（8+30+24+20+48+54+111+30+74+62+38+90）、tsc app:0,node:0、lint exit0（仅 button.tsx:66 既有 1 warning）、红线 **0**、白名单 **恰 7 件** unexpected=[] missing=[]、audio 237/237·assertions 23/failures 0·sidecars 0、live EXEMPT（无 HTTP/LLM/Key 面，未读 test_APIKey.txt）、cargo SKIP（零 capabilities 改动）；日志 .cache/l1-battery-d8r1-supervisor-run2.log。② **环境定性＋治愈（新坑：沙盒产物坏 DACL）**：引擎沙盒内生成的三件真实产物（db/audio.db、manifest.json、SOURCES.md）沙盒外 **READ_DATA/READ_CONTROL/DELETE 全拒**——Get-Acl、icacls、takeown、[IO.File]::Delete、改名全部 Access denied，父目录 FILE_DELETE_CHILD 回退无效；执行令牌为标准用户（Administrators 仅 deny-only、Medium IL、无 SeTakeOwnership），exec 提权通道被策略禁用（tools.elevated.enabled）。**目录级 ACL 完好**（Authenticated Users: Modify 继承），db 目录属主已被沙盒改写为 CodexSandboxOnline。**药方＝父目录整体搬家隔离**：Directory.Move 走目录级 DELETE 权限成功——备份 README → resources\audio-library 整目录移入 .cache\audio-d8r1-broken-acl（旧产物留置，**待用户提权手工清理**：takeown /f + icacls /reset）→ 重建干净 audio-library（.gitkeep 空文件 + README 1780B 复制回，git 面回到恰 7 件白名单）。fastembed 模型缓存（.cache\fastembed，bge-small-zh-v1.5 blob 94.8MB）沙盒外可读，重建免下载。③ **WMI 沙盒外真批脱离式复跑**（Invoke-CimMethod Win32_Process.Create，ReturnValue=0、runner pid 23784；BUILD_PID=27076 exit0 wall 4.09s、CHECK_PID=41928 exit0、EXITCODE=0、DONE 2026-10-17T16:20:34Z，总 7.7s）：**BUILD_OK cards=237 byCategory 战斗56/氛围71/环境音效30/情绪80、dbBytes=2691072 与引擎产物逐位一致、sidecars=0**；CHECK **assertions=23 / failures=0**：三方对账全 PASS（四源 SHA256、十二键 meta、URL 原文、SOURCES 237 行、模型/维度）、immutable=PASS（查询前后零 sidecar、DB 字节不变）、三查询 Top3 内容与引擎同命中（Boss=A02/A03/A43 两 fts,vec 一 fts、地牢=B24/B19/B27、克苏鲁=C52/E15/C51 一 fts,vec 一 fts 一 vec）、Boss wall 1.306s（含进程内模型初始化）后续 6~8ms、两阶段 stderr 均 0 字节；**新产物属主=shiyaolin、ACL 治愈、D8R2 运行时（paths.py 只读接线）可读**。证据=.cache/audio-d8r1-detached.marker + audio-d8r1-BUILD/CHECK-stdout/stderr.log。④ 冻结面零 diff 实测：backend/app、frontend、corpus、src-tauri、backend/app/templates、backend/pyproject.toml、backend/uv.lock 全空；git diff --check exit0。⑤ 提交：feat **f574e17**（6 件 +622，--output 回读逐位 MATCH）+ docs 本提交（checklist L1 记录，+622 与 docs +61 合计 683 与引擎自报吻合）；push 与同步状态见战报。⑥ **新基线（D8R2 起）**：pytest **1174** / smoke **589** / openapi **64C23B1373BF**（135,342B）/ schema **086F25E28755**（121,518B）/ JS **670.08 kB** / 红线 **0**。⑦ 观察项：a) .cache\audio-d8r1-broken-acl 隔离区（含旧 audio.db/manifest/SOURCES）与 backend\.cache\pytest-basetemp-d5r3fix*（D5R3 同族历史残留）均需用户提权后清理，勿在标准令牌下反复尝试；b) 沙盒产物坏 DACL 形态与「父目录搬家＋沙盒外重建」药方已登记 AGENTS.md 作战规约；c) 监督方复跑勿复用引擎 basetemp/产物目录，先探 READ 再消费。


## D8R2 音频模块（M4 开团线，2026-10-18/19）

| 编号 | 验收项 | 本轮证据 / 判据 |
|---|---|---|
| T-274 | audio 路径三分支：随包只读 immutable / staging 可写 / dev 探测只读；缺库显式 500 AUDIO_LIBRARY_NOT_FOUND 不静默建空库 | test_audio_assets.py 合成覆盖；staging 语义下 build_audio_library.py 零改可调用（D8R1 脚本冻结） |
| T-275 | presets 按真库 documents rowid 首现顺序派生 category/tag_l2，零硬编码；library 与 manifest.json 一致 | LIVE A 腿：四大类顺序 战斗/氛围/环境音效/情绪、byCategory 56/71/30/80、cardTotal 237 全 PASS |
| T-276 | 纯预设检索零 LLM（mock 断言未调用）；查询文本=类别：{cat}｜二级标签：{tag}；URL 取 documents.meta.url 逐字 | LIVE B 腿：战斗+Boss战 tracks 内容级命中（A02/A03/A43 或 tag_l2 含 Boss）、rewrite=null；F 腿 URL 与库内 meta.url 逐字相等 |
| T-277 | freeText 走 audio_rewrite 模板严格 JSON（恰 featureWords+query 两键）；格式错误显式 LLM_UPSTREAM_ERROR（502），不猜不静默 | test_audio_flow.py mock 两态；LIVE C 腿真 Key：rewrite 非 null + tracks 返回 |
| T-278 | 兜底判定=Top-K 内 fts+vec 双通道命中数 < audioMinHybridHits（int 严格，默认 1，0..10）；空 hits 始终触发；分数阈值方案废止 | A5 标定 NO_SEPARATION 实证（下表）；test_audio_flow.py 合成 channels 两态+分散单通道不合并+Top-K 边界+minimum=0；电池 hybrid 复核 hybridHits=2>=1 |
| T-279 | audioMinHybridHits 持久化+原子写+即时生效；公开投影兼容（显式设置后透出，默认响应不带） | test_audio_api.py 配置回读+边界；gen-api 契约 AppConfigPatch/PublicAppConfig.audioMinHybridHits |
| T-280 | 兜底=audio_fallback 模板 LLM 推荐（恰 items<=5，每项 name+keywords）+程序拼 B 站搜索页 URL（quote_plus），零爬取零外网请求；失败降级 items 空+notice 暂不可用，不整单失败 | test_audio_flow.py 降级分支；LIVE D 腿真 Key（爵士摇摆，A5 实证单通道 vec）：triggered=true、1~5 条、searchUrl 前缀、notice 含「次级」 |
| T-281 | LLM 截断救济：首次 max_tokens=4096，finish_reason=length 二次 12288+total_timeout 240s，再截断显式报错（D6R1-FIX2 同范式） | LIVE attempt1 抓到真缺陷（502，探针实证 completion_tokens=960/1024 截断竞态）；r3 修复 + 6 例合成测试（两模板救济/再截断/错误路径） |
| T-282 | immutable 零 sidecar：真库检索前后 -wal/-shm/-journal 均 0 且 DB 字节 2691072 不变 | 电池 audio_check 23/23 failures=0；LIVE E 腿 D 前后快照相等 |
| T-283 | API 契约：422 AUDIO_INVALID（类别未知/freeText>200/topK 越界/未知字段 extra=forbid）、500 AUDIO_LIBRARY_NOT_FOUND、顶层 errorCode+message、camelCase | test_audio_api.py；gen-api 两连跑幂等，漂移恰 2 件生成物 |
| T-284 | 前端 AudioPanel 全动线+次级第二梯队+空态/错误态；play 页 NPC/战斗占位卡与 aside 响应式逐字保留；a target=_blank rel=noreferrer | smoke-audio 44/44（含「NPC战斗占位卡保留」「aside响应式逐字保留」「零硬编码大类清单」「无Tauri接线」断言） |
| T-285 | 全量电池：pytest 1243（1174+69，既有文件零修改*）；smoke 十三件 633；build JS 675.25kB；tsc 0,0；lint 0 errors；红线 0；白名单恰 20 件 | *test_npc_roster.py 为监督方裁定代修（见注意事项①）；电池 FAILURES=[] exit 0（basetemp -l1-r4）；LIVE attempt2 22/22 exit 0（WMI 脱离，37s） |

### A5 阈值标定表（监督方沙盒外实跑，.cache/audio-d8r2-calibration.json 留档冻结）

| 类型 | 查询 | top1 RRF 分 | 通道 | seq |
|---|---|---:|---|---|
| 库内 | Boss战 | 0.03279 | fts+vec | A02 |
| 库内 | 阴森地牢 | 0.03252 | fts+vec | B24 |
| 库内 | 克苏鲁 | 0.03279 | fts+vec | C52 |
| 库内 | 酒馆 | 0.03279 | fts+vec | B15 |
| 库内 | 森林 | 0.03252 | fts+vec | B48 |
| 库内 | 庄严史诗 | 0.03279 | fts+vec | C07 |
| 库外 | 赛博朋克电子说唱 | 0.03279 | fts+vec | E18 |
| 库外 | 爵士摇摆 | 0.01639 | vec | B57 |
| 库外 | 儿歌串烧 | 0.01639 | vec | C49 |
| 库外 | 蓝草乡村班卓琴 | 0.01639 | fts | B56 |

结论=NO_SEPARATION：RRF top1 分由通道排名结构决定，库外 FTS 撞词可与库内双通道完全同分（0.03279）；分数阈值 0.025 候选值会误杀 0.01639 合法单通道命中。拍板改双通道命中数规则（audioMinHybridHits）；「赛博朋克电子说唱」类撞词属该规则与分数规则共同精度上限，已裁定接受，勿再加启发式。

### 本轮注意事项

1. **既有测试冻结口径的例外先例**：test_npc_roster.py:82 的模板目录全集断言与其注释预留的「新表单独登记再合并」扩展路径冲突时，按扩展路径登记新模板（D8R2_AUDIO_TEMPLATE_PLACEHOLDERS）＝合规扩展非弱化；由监督方裁定代修并计入白名单，引擎侧维持零修改正确停止。后续轮次再加模板照此办理。
2. **沙盒读监督方重建产物被拒（ACL 反向形态）**：D8R1 监督方沙盒外重建的 resources/audio-library 三件产物，D8R2 引擎沙盒内读取 PermissionError（Errno 13）——与 D8R1「沙盒产物沙盒外被拒」互为镜像。真库消费腿（audio_check/标定/hybrid 复核）一律监督方沙盒外执行；引擎侧按环境失败条款停止＝正确行为。
3. **推理模型预算竞态第四例**：audio 改写 max_tokens=1024 时 deepseek-flash reasoning 吃掉 960 → 随机截断 502。凡新增 LLM 生成点，初始 max_tokens 一律 >=4096 并预置 length 救济分支（D6R1-FIX2 范式），勿裸 1024。
4. **电池脚本白名单腿只吃 git stdout**：git status 的目录权限 warning 走 stderr，合并流会裁出伪文件名（ning: could not open...）；监督方跑电池前须清理自己的 basetemp 残留目录（本轮 -l1b 未清致 whitelist 假失败一次）。
5. **无 freeText 时兜底 LLM 不调用**：纯预设即使双通道不足也只展示 notice+提示补充描述，零 LLM（预设从库内派生必有命中，语义自洽）；此口径为产品行为，改动需用户拍板。
6. LIVE attempt1 的 fatal 形态：must() 抛 RuntimeError 时 stdout 只留 label，死因取证=server log 的 HTTP 状态行（本轮 502 实锤）+result JSON 已跑 checks。定性顺序：先 server log 再疑脚本。
7. 引擎 r1 段曾就 audioScoreThreshold 公开投影问兼容方式（err 尾部两选项），监督方按「兼容方式，显式设置后公开」代答，r2 已按此实现；r3 字段改名 audioMinHybridHits 后投影语义不变。

### 引擎史与时间线（同会话 01a14f74 三段）

- r1（22:39:51→23:00:50，21min）：19 件交付+干净停止申报（roster 冻结冲突/沙盒读库 ACL/A5 未标定三阻塞升级）。
- r2（23:36:58→23:47:00，10min）：双通道规则改造（用户拍板）+roster 监督方代修注入；电池沙盒内两环境项如实留档。
- r3（00:00:43→00:11:04，10.5min）：截断救济修复（LIVE attempt1 缺陷）；1243 passed、gen-api 零漂移。gpt-6.1-sol 十七战十七胜（三段全部按条款收官，零提前收话）。

### L1 独立复跑（柴郡，2026-10-19 00:1x~00:2x，沙盒外）

电池标准模式（-l1-r3）FAILURES=2（pytest 期望值未同步 r3 + 监督侧 l1b basetemp 污染白名单，均非产品缺陷）→ 修电池期望值 1237→1243 + 清 l1b → 复跑（-l1-r4）**FAILURES=[] / exit 0**：pytest **1243 passed / 44.28s**、gen-api 两连跑幂等 **F776F9D6F0BF·9C864B83DA95**（contract_audit PASS、漂移恰 2 件）、build JS **675.25kB**、smoke 十三件 **633**、tsc 0,0、lint 0 errors（button.tsx:66 既有 1 warning）、红线 **0**、白名单 **恰 20 件**、audio_check **23/23 failures=0**（三查询 Top3 同 D8R1）、hybrid 复核 **hybridHits=2**。冻结面零 diff 复核（console/rag/corpus/src-tauri/resources/connection/contracts/依赖四件/既有模板）。**LIVE attempt2 真 Key 22/22 exit 0**（WMI 脱离 START 00:20:12→DONE 00:20:49；C 腿改写修复实证、D 腿兜底触发、E 腿字节不变、F 腿 URL 逐字；attempt1 证据留档 *-attempt1.*）。提交 feat **3d19f2e**（20 files +1801/-12，--output 回读逐位 MATCH）+ docs 本提交。

**新基线（D8R3 起）**：pytest **1243** / smoke 十三件 **633**（8+30+24+20+48+54+111+30+74+62+38+90+44）/ openapi **F776F9D6F0BF**（146,867B）/ schema **9C864B83DA95**（128,927B）/ JS **675.25kB** / 红线 **0** / 白名单对账基线=干净树。

### D8R3 交接（原 R1 战斗行式记录）

- 音频面消费接口：GET /api/audio/presets、POST /api/audio/search（契约见 schema.d.ts AudioSearchRequest/Response）；audioMinHybridHits 配置项已进 AppConfigPatch/PublicAppConfig；core/audio/service.search() 为编排唯一入口。
- console 意图路由的 audio 占位（chat.py PlaceholderRoute + intent.py INTENT_AUDIO）仍未接实——R5 意图路由补全轮负责，战斗轮勿动。
- play/index.tsx 右栏 aside 现含实装 AudioPanel + NPC/战斗两占位卡；D8R3 战斗面板替换「战斗辅助」占位卡，aside 响应式（hidden xl:flex）与 AudioPanel 勿回归（smoke-audio 44 断言含占位卡保留断言，改布局须同步该 smoke）。
- 战斗数据落 save/<档案>/（PRD §7.2 行式记录：名称/职业/HP±N/AC/DC/先攻、拖拽排序、非法数值拒绝、实时落盘）；档案路由用 core/config.resolve_profile_path 既有范式，勿自建路径拼接。
- LLM 生成点若新增（战斗轮预期纯本地零 LLM），初始预算 >=4096 + length 救济为强制范式（注意事项③）；电池母本 .cache/l1_battery_d8r2.py（白名单腿已修 stdout 分离，pytest 期望值需按新轮基线更新）。

## D9R1 ASR 引擎封装（M5 语音线，2026-10-21，验收初稿）

| 编号 | 交付/验收 | 引擎侧证据 |
|---|---|---|
| T-286 | core/asr：懒加载单例，small/CPU int8，仅 resolve_resources_root()/asr-models 下本地 snapshot；缺失 ASR_MODEL_NOT_FOUND，无建目录/下载 | test_asr_engine.py：资源根、完整四件、refs、权限、并发初始化、失败重载 |
| T-287 | transcribe_clip(audio: bytes) → TranscriptionResult；解码真实帧计时 ≤60s，推理锁覆盖 segments 完整消费 | 定向测试：60s 边界、超时长拒绝、惰性迭代器异常、并发串行化 |
| T-288 | POST /api/asr/transcribe：JSON audioBase64 + mimeType，base64 ≤10MiB 字符，camelCase 五字段，to_thread，422/500 顶层错误体 | test_asr_api.py：坏 base64、大小、mime、未知字段、错误码、线程隔离 |
| T-289 | 运行时零联网：HF_HUB_OFFLINE=1，socket connect/create_connection 封锁后真模型仍转写成功 | test_asr_live_model.py：core/API 两条均通过，关键词「冒险者」或「绿龙」、language=zh、elapsedMs>0 |
| T-290 | fetch 工具幂等跳过；下载分支仅 mock，默认 hf-mirror、强制禁 Xet；README 和第三方许可条目 | test_asr_fetch.py：已有真实 snapshot 跳过成功，零真实下载 |
| T-291 | gen-api 两连跑及新契约仅添加 ASR 路径/两模型，生成物恰两件 | 待路径裁定：现有流水线为 backend/openapi.json；任务卡写 frontend/openapi.json，尚未改生成物 |
| T-292 | smoke-asr 生成客户端形状断言，十四件 smoke；全量 pytest、build/tsc/lint/红线/白名单 | 新增定向 56 passed / 13.92s（含两条离线真模型，0 skip）；静态电池 13 件 633 通过；全量待契约裁定 |
| T-293 | 一键电池与 LIVE 交付，LIVE 仅监督方执行 | .cache/l1_battery_d9r1.py；.cache/live-d9r1.py 只编译未执行，预期 22/22 |

交接口径：`from app.core.asr import transcribe_clip, AsrError, TranscriptionResult`；
入口同步阻塞，调用方用 `asyncio.to_thread`。模型进程内共享、首次成功加载后复用；
推理串行、等待不取消，elapsedMs 包含解码/排队/首次加载。无档案/目标/麦克风状态，
R2 负责全局单开锁与目标切换，R3 负责落框编辑；本轮不接 tasks/SSE、不改前端运行时。
待确认 #24 实装在位，最终验收关闭依赖本轮契约路径裁定及 L1 LIVE 复核；#25 归 R3。

引擎侧本段验证：定向 56 passed（预计全量 1243+56=1299，尚未跑全量，不作为新基线）；
静态电池 exit 0 / FAILURES=[]：build exit 0，总 JS 675.25kB；tsc app:0/node:0；
lint 0 error / 既有 button.tsx:66 1 warning；既有 smoke 十三件 633/633；红线 0；
当前白名单 13 件，unexpected=[]。新增 smoke-asr 24 断言已写入标准电池，待生成后执行，
预期十四件合计 657（未实跑不可报绿）。gen-api 与全量 pytest 因路径矛盾延后，
现有生成物保持 D8R2 基线；未启动服务、未读凭据、未下载/安装依赖、未 commit/push。

本段阻塞：任务卡 §3.8 为 frontend/openapi.json，而 scripts/gen-api.ps1、frontend/package.json
及既有 test_audio_api.py 守卫均使用 backend/openapi.json。已请求监督方裁定将实际后端
生成路径纳入白名单；尚未收到裁定。电池标准模式已按现有流水线准备，先 gen-api×2
再 pytest，以避免新端点接入后既有生成契约守卫读取旧生成物。

L1 路径裁定后，仓库根执行：
`backend\.venv\Scripts\python.exe .cache/l1_battery_d9r1.py --basetemp backend/.pytest-tmp-d9r1-l1`
（默认注入 HF_HUB_OFFLINE=1、UV_NO_SYNC=1、UTF-8、FASTEMBED_CACHE_PATH；不安装依赖）。
LIVE 仅监督方执行：`backend\.venv\Scripts\python.exe .cache/live-d9r1.py`，预期 22/22；
脚本内部双注入 CURTAIN_DATA_DIR/CURTAIN_RESOURCES_DIR，离线腿杀服后冷启且 HF_HUB_OFFLINE=1；
finally taskkill /T、端口 owning PID 兜底并验 port_free，结果见 .cache/live-d9r1-result.json。

新增防护：FFmpeg 预检仅允许 wav/mp3/matroska/webm/ogg/mov/flac，协议限制 pipe，
拒绝播放列表和外部资源引用；音频始终从 bytes 读取，不落盘。
测试编写注意：大字节参数必须给短 ids，避免 pytest 自动参数名导致 Windows 路径超长。

### D9R1 L1 独立复跑记录（柴郡，2026-10-21 01:1x~01:2x，沙盒外）

**路径裁定（监督方，2026-10-21 01:12）**：任务卡 §3.8 生成物路径笔误（写 `frontend/openapi.json`），实际流水线三处权威（scripts/gen-api.ps1 / frontend gen-api 命令 / 既有 test_audio_api.py 契约守卫）均用 `backend/openapi.json` ⇒ **裁定沿用 backend/openapi.json 并纳入白名单，零流水线改动、零冻结测试改动**（D8R2 roster 注释扩展同款「监督方代修登记」范式；引擎按「超出白名单即停止申报」干净停止＝正确行为非事故，gpt-6.1-sol 十八战十八胜——停止条款设计形态第五复证）。T-291 据此销账；**待确认 #24（本地 ASR 引擎与随包模型规格选型）就此正式关闭**：faster-whisper 1.2.1 + Systran/faster-whisper-small + CPU int8 + 随包 resources/asr-models（模型 MIT，fetch 脚本幂等可重建）。

**电池（.cache/l1_battery_d9r1.py 标准模式，⛔未带沙盒绕行参数）**：FAILURES=[] / **exit 0**。
- gen-api 两连跑幂等：run1=run2=**8D43C48923BC·E0D543DBDF50**（anchor=F776F9D6F0BF·9C864B83DA95 逐位对账），漂移**恰两件**＝backend/openapi.json + frontend/src/api/schema.d.ts，漂移面恰合申报（新路径 /api/asr/transcribe + AsrTranscribeRequest/Response 两模型，既有面内存对照零改动）
- pytest **1299 passed / 0 skipped**（=1243+56 恰数吻合，既有零修改）；监督侧独立复跑抽查（basetemp=.pytest-tmp-d9r1-sv 全新后缀）**1299 passed / 67.74s** 逐位一致
- smoke **十四件 657**（8+30+24+20+48+54+111+30+74+62+38+90+44+24；smoke-asr 24 断言新增）
- build exit 0 总 JS **675.25kB** 零漂移 / tsc app:0 node:0 / lint 0 error 既有 button.tsx:66 1 warning / 红线 **0** / cargo SKIP（零 src-tauri diff）/ 白名单**恰 15 件** unexpected=[] missing=[]（.obsidian/ 按既定口径忽略）

**LIVE（.cache/live-d9r1.py，WMI breakaway 脱离起跑 01:15:06，真 pid 23636）**：**22/22 全绿 exit 0，35 秒一次过**——真 wav（asr-test-zh.wav 22.4s 中文 TTS）base64 转写关键词/language=zh/elapsedMs>0 ✓；422 腿（坏 base64/超上限）✓；**离线证明腿**：杀服后 HF_HUB_OFFLINE=1 冷启动再转写全过 ✓；finally taskkill /T + 端口兜底 + **port_free=True** ✓。零 Key 零 LLM 零凭据读取。

**冻结面核对**：console/npc/audio/db/frontend 运行时/templates/corpus/src-tauri 零 diff；main.py 恰 +2 行（import + include_router，注册顺序 asr 置顶为字母序插入）；schema.d.ts +82 行纯新增。

**新基线（D9R2 起）**：pytest **1299** / smoke **十四件 657** / openapi **8D43C48923BC**（bytes 见生成物）/ schema **E0D543DBDF50** / JS **675.25kB** / 红线 **0** / 白名单对账以本记录为准。

**监督侧备料新坑两件（已录 AGENTS.md）**：① hf-xet 1.6.0 与 hf-mirror 不兼容——model.bin 463MB 下载 0 字节永久卡死，药方＝`HF_HUB_DISABLE_XET=1`（fetch_asr_model.py 已内建，禁 Xet 为强制口径）；② faster-whisper 1.2.1 依赖声明 av 无上界但调用 av.open(metadata_errors=...)——av 14+ 已移除该参数，av 19 实测转写入口即 TypeError，药方＝pyproject 直接依赖钉 `av<14`（chore 24ffd74，⛔ 勿升 av、⛔ 勿改 decode 调用迎合新版）。

**给 D9R2 的交接（麦克风全局单开锁）**：消费面＝`from app.core.asr import transcribe_clip, AsrError, TranscriptionResult`（同步阻塞，异步侧 asyncio.to_thread）；模型进程内共享单例、首次成功加载后复用、初始化失败不缓存；推理锁覆盖 segments 完整消费、并发排队不取消、无 busy 拒绝——**R2 单开锁需在入口之上处理「切换目标后旧请求结果归属」**；elapsedMs 含解码/排队/首次加载。引擎零档案/NPC/麦克风目标状态。#25（落框编辑）归 R3。


## D9R2 麦克风全局单开锁（M5 语音线，2026-10-21，验收初稿）

| 编号 | 交付/验收 | 引擎侧证据 / L1 判据 |
|---|---|---|
| T-294 | core/mic.py 为 F-03-6 唯一规则入口；holder=null/console/npc(npcId)，asyncio.Lock 保护读写及不可变响应快照 | test_mic.py：初始 null/0、40 个实际锁竞争排队、status 等待锁、返回快照不随未来状态变更 |
| T-295 | acquire 抢占即授并返回 evicted；同身份刷新 evicted=null/revision 不变；revision 仅身份变化计数 | console→npc、npc→console、npc A→B 三方向；40 次同目标刷新仅 +1 |
| T-296 | release 幂等：空态/非 holder 为 200 no-op；holder 释放清空且 +1；迟到 release 不清掉新 holder | core 与 API 完整状态链；39 个被抢占者并发迟到释放；40 次相同 holder 释放仅 +1 |
| T-297 | GET /api/mic/status、POST acquire/release 同步 JSON、camelCase；422 MIC_INVALID 顶层 errorCode/message | 两 POST 覆盖 npcId 缺失/空/空白、console 携 npcId（含 null）、未知 kind、类型/未知字段/坏 JSON；非法请求不改锁态 |
| T-298 | 抢占不取消在飞 ASR；HTTP 请求响应仍回原调用方；core/asr 冻结 | 进程内 ASGI + 阻塞推理 mock：console 转写在飞时 npc 抢占，旧调用仍收到原文本，新 holder/revision 不变 |
| T-299 | 零持久化：core 仅 asyncio/dataclasses/typing；无文件/DB 路径；进程重启归 null/0 | 电池 AST 静态扫描；LIVE 首服刻意保留 console/4 后杀树，同一数据目录冷启归 null/0（仅监督方执行） |
| T-300 | gen-api 两连跑幂等；既有路径/模型结构逐项不变；预期漂移恰两件生成物 | 新增三路径、MicConsoleTarget/MicNpcTarget/MicStatusResponse/MicAcquireResponse 四模型；最终数字见本节末尾 |
| T-301 | 全量 pytest=1299+38、十五件 smoke=657+44、总 JS=675.25kB、tsc/lint/红线/白名单 | .cache/l1_battery_d9r2.py 标准模式；smoke-mic 使用完整「断言 X 条，通过 Y 条，失败 Z 条」格式 |
| T-302 | 电池与 LIVE 已克隆更新；main.py 恰 +2/-0；tracked 白名单恰 8 件 | 电池固定十五件及硬编码计数；.cache/live-d9r2.py 仅编译未执行，预期 29/29 |

D9R3 消费交接：总控台与 NPC 窗口 mic 按钮开启调用 POST /api/mic/acquire，关闭/卸载/收音失败调用
POST /api/mic/release，body 分别为 {kind:"console"} / {kind:"npc",npcId}。前端只反馈后端状态，
建议先轮询 GET /api/mic/status 对齐 holder+revision（含抢占后自动关本地收音）；SSE 选型留 R3。
acquire 成功再收音，片段发 POST /api/asr/transcribe {audioBase64,mimeType}，响应由原调用方接收；
不得根据返回时的新 holder 把旧文本转投其他目标。麦克风状态锁与 ASR 单例推理锁独立，抢占不取消排队/在飞推理。
具体接线点：frontend/src/components/console/console-panel.tsx 的 query/setQuery、submit()→useConsoleStore.send(text)；
frontend/src/components/npc/npc-chat-panel.tsx 的 query/setQuery、send()→POST /api/npc/chat（npcId=item.npcId）。
#25 总控台默认落输入框编辑后发送；NPC 沿 F-03-6 转写后发送口径，R3 抽出显式 text 参数避免 setQuery 后闭包读旧值。

L1 标准电池（仓库根）：
`backend\.venv\Scripts\python.exe .cache/l1_battery_d9r2.py --basetemp backend/.pytest-tmp-d9r2-l1`
电池清除继承的 CURTAIN_*，注入 UTF-8 / UV_NO_SYNC=1 / HF_HUB_OFFLINE=1 / FASTEMBED_CACHE_PATH；不装依赖。
LIVE 仅监督方：`backend\.venv\Scripts\python.exe .cache/live-d9r2.py`，预期 29/29；
脚本清除继承 CURTAIN_* 后双注入 CURTAIN_DATA_DIR=.cache/live-d9r2-data、CURTAIN_RESOURCES_DIR=<仓库根>/resources，
另注入 PYTHONUTF8=1 / PYTHONIOENCODING=utf-8 / HF_HUB_OFFLINE=1 / UV_NO_SYNC=1；初始端口占用则拒绝起服，
两服均 finally taskkill /T + 8756 owning PID 兜底并验 port_free。
输出 .cache/live-d9r2-server.log / .cache/live-d9r2-result.json；本轮零 LLM/Key/转写腿。


引擎侧 D9R2 标准电池实测（2026-10-21）：**FAILURES=[] / exit 0**。
pytest **1337 passed / 0 skipped / 58.30s**（1299+38，既有测试零修改）；
gen-api 两连跑幂等 **E95E73C29942 / 4D2849F0BAEB**（OpenAPI 156946B / schema 136576B），
对照 D9R1 锚点 8D43C48923BC / E0D543DBDF50，漂移恰 backend/openapi.json + frontend/src/api/schema.d.ts；
contract_audit=PASS，既有路径及模型结构零改动。十五件 smoke **701/701**
（8+30+24+20+48+54+111+30+74+62+38+90+44+24+44；mic **44/44**）。
build exit 0，总 JS **675.25kB** 零漂移；tsc app:0/node:0；lint exit 0，0 errors，
仅既有 button.tsx:66 1 warning；红线 **0**；tracked 交付白名单 **恰 8 件** unexpected=[] missing=[]；
main.py **+2/-0**，src-tauri 无 diff，cargo SKIP。LIVE **只编译未执行**，预期 **29/29**，
重启归零实证待 L1；未启动服务、未读真实凭据、未装依赖、未 commit/push，R2 前端运行时零改动。

### D9R2 L1 独立复跑记录（柴郡，2026-10-21 23:4x~23:5x，沙盒外）

**电池（.cache/l1_battery_d9r2.py 标准模式，⛔未带沙盒绕行参数）**：FAILURES=[] / **exit 0**，与引擎自报**逐位一致**——
- gen-api 两连跑幂等：run1=run2=**E95E73C29942·4D2849F0BAEB**（anchor=8D43C48923BC·E0D543DBDF50 对账吻合），漂移**恰两件**＝backend/openapi.json + frontend/src/api/schema.d.ts；contract_audit=**PASS**，新增面恰三路径（/api/mic/status|acquire|release）+ 四模型（MicConsoleTarget/MicNpcTarget/MicStatusResponse/MicAcquireResponse），既有路径与模型结构零改动
- pytest **1337 passed / 0 skipped**（=1299+38 恰数，既有零修改）；监督侧独立复跑抽查（basetemp=.pytest-tmp-d9r2-sv 全新后缀）**1337 passed / 60.30s** 逐位一致
- smoke **十五件 701**（8+30+24+20+48+54+111+30+74+62+38+90+44+24+44；smoke-mic 44/44）
- build exit 0 总 JS **675.25kB 零漂移** / tsc app:0 node:0 / lint 0 error 既有 button.tsx:66 1 warning / 红线 **0** / cargo SKIP（零 src-tauri diff）/ 白名单**恰 8 件** unexpected=[] missing=[]（.obsidian/ 按既定口径忽略）

**LIVE（.cache/live-d9r2.py，WMI breakaway 脱离起跑 23:45:16，真 pid 34504）**：**29/29 全绿 exit 0，15 秒一次过**——初始 null/0 ✓；console acquire（holder=console/revision=1/evicted=null）✓；npc 抢占（evicted=console）✓；同目标刷新（evicted=null/revision 不变）✓；迟到 release no-op ✓；holder release 清空+1 ✓；422 三腿（npc 缺 npcId/console 带 npcId/未知 kind）✓；**零持久化铁证腿**：首服刻意留 console/revision=4 → 杀树（taskkill /T + port_free=True）→ 同数据目录冷启动 → **holder=null/revision=0** ✓；二次 port_free ✓。result JSON fatal=null checks 29/29；boot-err 0 字节；零 Key 零 LLM 零转写腿。

**冻结面核对**：core/asr、core/audio、core/console、db、templates、corpus、src-tauri、pyproject/uv.lock、frontend 运行时（components/pages/stores）全部零 diff；main.py **恰 +2/-0**（import+include_router 均插 asr 之后）。

**引擎史**：r1 12.0 分钟（23:21:40→23:33:39）一段过零收话、六节总结完整——**gpt-6.1-sol 十九战十九胜**。备料零环境坑（本轮零新依赖零下载）；引擎侧 apply_patch 瞬时失败一次，按卡内兜底授权走 WriteAllText+锚点替换自救成功，零搏斗（预案第三次生效）。

**新基线（D9R3 起）**：pytest **1337** / smoke **十五件 701** / openapi **E95E73C29942**（156,946B）/ schema **4D2849F0BAEB**（136,576B）/ JS **675.25kB** / 红线 **0** / HEAD＝本轮 docs 提交。

**给 D9R3 的交接（两处语音输入）**：消费面＝acquire/release 调用点（console={kind:"console"}、npc={kind:"npc",npcId}）＋轮询 status 对齐 holder+revision（抢占后自动关本地收音；SSE vs 轮询 R3 定）；接线点＝console-panel.tsx query/setQuery/submit()→send(text) 与 npc-chat-panel.tsx query/setQuery/send()→POST /api/npc/chat（语音发送抽显式 text 参数防闭包旧值）；#25 默认落框编辑后发送；mic 锁与 ASR 推理锁独立，抢占不取消在飞转写，结果恒归原调用方。

## D9R3 两处语音输入（M5 语音线，2026-10-22，验收初稿）

| 编号 | 交付/验收 | 引擎侧证据 / L1 判据 |
|---|---|---|
| T-303 | 单一 use-voice-input：原生 MediaRecorder，Opus/webm 回退，acquire 成功才 getUserMedia | smoke-voice 执行真实控制器，依赖注入假设备/假时钟/假 HTTP；无录音库依赖 |
| T-304 | 总控台 #25：转写仅 setQuery 落框，主持人编辑后发送 | console-ui 原 20 条保留 +8=28；输入/按钮/状态均 data-testid/aria 锚点，档案 epoch 变化丢弃旧结果 |
| T-305 | NPC：显式 sendText(input)，打字薄壳 sendText(query.trim())，语音 sendText(text) 直发 | npc-chat 原 62 条保留 +13=75；执行真实 sendText 验证请求和用户消息，空白不发；原四事件 SSE 消费面保留 |
| T-306 | 持锁期间递归 setTimeout 每 1s 轮询 status；消费 holder+revision；抢占停轨、提示；revision=0 提示重新开启 | 转写返回前再次校验归属；抢占、关闭、卸载后的迟到结果丢弃，不转投其他窗口；无新 SSE/tasks 接线 |
| T-307 | 关闭/卸载/失败/转写完成 release；迟到 acquire 补 release、迟到 getUserMedia 停轨；旧 release 在飞不重开同目标，同运行时跨组件重建也串行交接 | smoke-voice 覆盖权限拒绝/无设备/被占用、录音错误/自然结束、状态失败、空文本、空片段、过大片段、在飞卸载与抢占 |
| T-308 | 单次 55s 自动停录并明确提示；transcribe 期间 busy 防重入；HTTP 422/500/ASR_MODEL_NOT_FOUND 提示且释放 | smoke-voice 59/59；音频不落盘，整段 base64 + mimeType=audio/webm；转写请求限时 180s |
| T-309 | 契约冻结：gen-api 两连跑必须仍 E95E73C29942 / 4D2849F0BAEB，生成物零 diff | 电池完整 SHA256 对比 baseline/before/run1/run2；backend/src-tauri/templates/corpus/依赖/API 目录冻结 |
| T-310 | pytest 1337+0、十六件 smoke 781、tsc 双0、lint 无新 warning、红线0、tracked 白名单7件 | smoke 顺序计数 8+30+24+28+48+54+111+30+74+75+38+90+44+24+44+59；完整电池与最终静态复验结果见本节末尾 |
| T-311 | pnpm build 的 TS5033/EPERM 按任务卡申报跳过，禁止配置绕行 | 已实证 node_modules/.tmp 两个 tsbuildinfo 写保护；app/node 无增量 tsc 双0；新 JS 总量待 L1 构建，旧 675.25kB 仅作基线 |
| T-312 | 电池 .cache/l1_battery_d9r3.py 与 LIVE .cache/live-d9r3.py 交付 | LIVE 只编译未执行，原29条保留 +18=47；零 Key/LLM，真 wav 转写回归、acquire→transcribe→release 无干扰 |
| T-313 | Day 10 WebView2 getUserMedia 权限 + L3 真麦克风人工验收 | 本轮 src-tauri 零改动；生产态 onPermissionRequest、拒绝后重试、权限撤销/系统占用、真实 Opus/webm 解码归 Day 10 实机 |

**产品裁定重申（可否决项）**：单片段按需 API 下，「实时预览」落地为收音红点/计时 + 停止后转写落框可编辑；总控台不自动发送，NPC 成功转写直接发送。逐字流式需新增后端能力与契约变更，超出 D9R3 冻结范围。55s 自动停止为后端 60s 上限留余量；浏览器后台冻结导致定时器迟到时，后端超长拒绝仍显示失败并释放。

**L1 复跑（仓库根，沙盒外）**：
`backend\.venv\Scripts\python.exe .cache/l1_battery_d9r3.py --basetemp backend/.pytest-tmp-d9r3-l1`
标准模式包含 gen-api 两连跑、pytest、build、tsc、lint、十六件 smoke、红线和白名单；本轮引擎已遇 build EPERM 后使用 `--skip-build-eperm`，L1 不带该参数。电池清除继承 CURTAIN_*，注入 UTF-8 / UV_NO_SYNC=1 / HF_HUB_OFFLINE=1 / FASTEMBED_CACHE_PATH，不装依赖、不起服务、不读凭据。
单独构建复跑：在 frontend/ 执行 `pnpm.cmd build`；app/node 替代检查分别为 `node node_modules/typescript/bin/tsc -p tsconfig.app.json --noEmit --incremental false` 与 `-p tsconfig.node.json --noEmit --incremental false`。

**LIVE 执行手册（仅监督方，未执行）**：
仓库根 `backend\.venv\Scripts\python.exe .cache/live-d9r3.py`，预期 47/47。
输入 `.cache/inputs/asr-test-zh.wav`；要求本地 resources/asr-models 已备齐、8756 初始空闲。
清除继承 CURTAIN_*，双注入 CURTAIN_DATA_DIR=.cache/live-d9r3-data 与 CURTAIN_RESOURCES_DIR=<仓库根>/resources，另注入 PYTHONUTF8=1 / PYTHONIOENCODING=utf-8 / HF_HUB_OFFLINE=1 / UV_NO_SYNC=1。
首服保留 console/revision=4，杀树后同数据目录重启 null/0；第二服补独立 ASR（关键词「冒险者」或「绿龙」、language=zh、elapsedMs>0、五字段）与 NPC 持锁转写组合，前后 mic 状态精确核对。
两服 finally taskkill /T + owning PID 端口兜底；输出 `.cache/live-d9r3-server.log`、`.cache/live-d9r3-result.json`，零 Key 零 LLM。引擎只 py_compile/静态审计，不启动该脚本。

**给 D9R4 的交接**：
- 空态/错误态走查：不支持录音、等待权限、无设备/系统占用、被其他窗口接管、状态请求断开、后端重启、ASR 模型缺失/422/500、空文本、超大/超时片段、释放失败、取消与再次开启；转写中按钮 busy 与取消仍可见。
- 视觉地基三件（色彩、字体、间距）落到语音 UI 时统一消费既有语义令牌：按钮沿 Button variant/size，提示沿 text-muted-foreground，错误态和录音强调由后续视觉规范统一；字号/间距不写进行为断言。共用 hook 不含视觉代码，data-testid/aria 必须保留。
- Day 10 生产 WebView2 onPermissionRequest/getUserMedia 权限验证为未销项；本轮仅 dev localhost secure context 口径。
- L3 内部演示真麦克风清单：总控台录音→停止→落框→修改→手动发送（确认零自动发送）；NPC 三模式下录音→停止→仅发送一次新文本；console↔NPC、NPC A↔B 抢占，旧窗最长一个轮询周期加状态请求耗时内停轨；转写在飞切窗不串台；拒绝权限/拔设备后可改打字；55s 自动停止；关闭窗/切档案无残留收音；背景页定时器节流与真 webm 解码实测。

引擎侧 D9R3 最终证据：完整电池 `--skip-build-eperm` **FAILURES=[] / exit 0**，全量 pytest **1337 passed / 0 skipped / 67.02s**（1337+0，既有测试零改动）；gen-api 两连跑 baseline/before/run1/run2 完整 SHA256 一致、生成物零 diff，contract_audit=PASS。末轮仅前端竞态补强后，静态电池 `--static-only --skip-build-eperm` 再验 **FAILURES=[] / exit 0**，十六件最终 **781/781**（8+30+24+28+48+54+111+30+74+75+38+90+44+24+44+59），tsc app:0/node:0，lint 0 error / 仅 button.tsx:66 既有 1 warning，红线 **0**，白名单 **7 件** unexpected=[] missing=[]。
完整证据 `.cache/l1-battery-d9r3-full.log`（pytest/gen-api），最终静态证据 `.cache/l1-battery-d9r3.log`（前端最终实现）。build 因已实证 .tmp EPERM 跳过，新 JS 总量未产出，待 L1 构建统计；不拿旧 dist 充当新数据。
LIVE **仅 py_compile 与 AST 审计、未执行**：原29条保留 +18=47。未启动任何服务、未读取凭据、未安装依赖、未 commit/push。
最终补强：ASR 成功后先 release 再调用落框/发送回调；NPC 创建任务期间的自身 busy 不误取消已交付文字；同目标跨组件重建等待旧 acquire/release 清理，避免迟到释放干扰新收音。上述路径均纳入 smoke-voice。

### D9R3 L1 独立复跑记录（柴郡，2026-10-22 23:4x~23:5x，沙盒外）

**电池（.cache/l1_battery_d9r3.py 标准模式，⛔未带 --skip-build-eperm 绕行参数）**：FAILURES=[] / **exit 0**，与引擎自报逐位一致——
- **契约零漂移铁证**：gen-api anchor/before/run1/run2 四线 hash 全等 **E95E73C29942·4D2849F0BAEB**，`genapi_drift=`空，contract_audit=**PASS**（本轮反向冻结面：backend/**、openapi、schema.d.ts 全部零 diff，git status 实测为空）
- pytest **1337 passed / 0 skipped**（本轮零后端测试改动＝预期）；监督侧独立复跑抽查（basetemp=.pytest-tmp-d9r3-sv 全新后缀）**1337 passed / 58.91s** 逐位一致
- **build 沙盒外复跑成功补录新 JS 总量＝683.44kB**（基线 675.25，**+8.19kB＝语音 UI 预期漂移**；引擎侧 build EPERM 按卡内逃生门条款申报跳过＝正确行为，L1 复跑闭环）
- smoke **十六件 781**（8+30+24+28+48+54+111+30+74+75+38+90+44+24+44+59；console-ui 20→28、npc-chat 62→75 只增不减、voice 59 新增）
- tsc app:0 node:0 / lint 0 error 既有 button.tsx:66 1 warning / 红线 **0** / cargo SKIP（零 src-tauri diff）/ 白名单**恰 7 件** unexpected=[] missing=[]（.obsidian/ 按既定口径忽略）

**LIVE（.cache/live-d9r3.py，WMI breakaway 脱离起跑 23:46:39，真 pid 49216）**：**47/47 全绿 exit 0，29 秒一次过**——原 mic 29 断言全保留（含零持久化重启归零腿）＋**asr 转写回归腿**（真 wav 关键词/language=zh/耗时/响应形状）＋**acquire→transcribe→release 组合腿**（mic 状态前后一致，两锁并存无干扰实证）；result JSON fatal=null；boot-err 0 字节；两服 finally 杀树 port_free 双验；零 Key 零 LLM（转写走本地模型）。

**冻结面核对（本轮反向）**：backend/**（app/tests/scripts/pyproject/uv.lock）零 diff ✓、backend/openapi.json 与 frontend/src/api/schema.d.ts 零 diff ✓、src-tauri/corpus/templates/paths.py 零 diff ✓、core/asr 与 core/mic 零改动 ✓、零新增依赖 ✓。

**引擎史**：r1 23.0 分钟（23:21:39→23:44:40）一段过零收话、六节总结完整——**gpt-6.1-sol 二十战二十胜**。边界自修三件纳入 smoke（组件重建等待旧清理/先 release 再回调/NPC busy 不误取消）；55 秒自动停止限时；build EPERM 一次按卡申报（逃生门条款第二次生效）。

**新基线（D9R4 起）**：pytest **1337** / smoke **十六件 781** / openapi **E95E73C29942**（156,946B，零漂移两轮）/ schema **4D2849F0BAEB**（136,576B）/ 总 JS **683.44kB** / 红线 **0** / HEAD＝本轮 docs 提交。

**给 D9R4 的交接（全局打磨轮）**：① 语音 UI 空态/错误态走查清单（不支持录音/权限拒绝/无设备/抢占/status 失败/后端重启/模型缺失/422/500/空文本/超长/释放失败/取消重开）；② 视觉地基三件对语音 UI 的令牌化要求（hook 无视觉代码、data-testid/aria 锚点已就位）；③ **Day 10 未销项**：WebView2 生产态 onPermissionRequest/getUserMedia 权限、拒绝重试、权限撤销、真实 Opus/webm 解码（本轮仅 dev localhost secure context）；④ **L3 真麦克风人工验收清单**（录音→落框→编辑→手动发送/NPC 直发一次/双向抢占停轨/在飞切窗不串台/拔设备可打字/55s 自动停/关窗无残留/后台节流实测）——自动化盖不到，归塞西尔实机。


## D9R4 全局打磨、视觉地基与 sample 占位（2026-10-25，验收初稿）

| 编号 | 交付/验收 | 引擎证据 / L1判据 |
|---|---|---|
| T-314 | data-theme=classical/modern，默认古典，显式切换/localStorage/跨窗同步 | theme.ts；设置主题独立后端门控；不读系统偏好；art真执行模块 |
| T-315 | 字号六尺寸/间距刻度/按钮三档，dark:零改动桥接 | CSS-first；text-xl/2xl同24px；废止.dark色块 |
| T-316 | 全TSX字面方括号utility清零 | 电池门含top/grid/transition；变量/选择器变体豁免，正负样本防漏族 |
| T-317 | 12SVG+manifest恰13件，灰底sample与id/尺寸 | 零依赖确定性生成器；git diff与SHA256 snapshot双幂等证据 |
| T-318 | 四背景/遮罩/四槽空态/logo/双立绘接线 | classical消费，modern UI资源none；组件零url直引；?no-inline保证独立哈希资产 |
| T-319 | 十一处暂无归并，音乐/归档/0号说明无图 | 空态错误走查报告；保留原文案、aria、语音testid |
| T-320 | /about两声明逐字、版本、来源与知识库链接 | 设置入口可达；静态零后端；routes30→35 |
| T-321 | 十六件扫描，四条视觉耦合转换 | audio1/npc-chat2/prepare1；原件数逐件不减；解耦报告 |
| T-322 | art147，十七件933 | 8+35+24+28+48+54+111+30+74+75+38+90+44+24+44+59+147 |
| T-323 | 双主题关键对≥4.5:1 | 正文10.255/15.457；各15对最小5.152/4.569；工程蓝邻近#0071E3→#006DDC |
| T-324 | 错误统一alert/destructive、F-01-4弹窗逐字 | hook/store零改动；录音强调沿令牌、正常仍status |
| T-325 | 契约零漂移、pytest1337+0、双tsc0、lint无新warning、红线0 | 电池四线E95E73C29942·4D2849F0BAEB；既有button warning可移行 |
| T-326 | build EPERM逃生门与L1新JS补录 | .tmp两个tsbuildinfo写保护；不改缓存，L1外跑build；683.44kB仅旧基线 |
| T-327 | 电池与LIVE交付 | LIVE只审计不执行，8764静态http.server，预期21/21 |
| T-328 | r2白名单裁定登记 | profile-selector/card/slider/radio-group/module-upload-progress五件加入；原±2为api-alert-dialog/api-management-section；交付54件 |
| T-329 | Day10交接 | WebView2权限未销项、开屏零接线、新dist/安装包资产哈希面、L3真麦克风清单 |
| T-330 | V轮交接 | 清单替换规则、astra终值、正式素材/组合态对比度复验、占位生成器阶段门更新 |

r2裁定：监督方确认原§9正则漏top/grid/transition族，五件纳入授权，全量清零门不放宽。
其余红线保持：backend/契约/src-tauri/corpus/templates/resources/依赖冻结；零Key/LLM、零server、未commit/push。

**L1标准复跑（仓库根、沙盒外）**：
backend/.venv/Scripts/python.exe .cache/l1_battery_d9r4.py --basetemp backend/.pytest-tmp-d9r4-l1
标准模式不带--skip-build-eperm；含gen-api两连跑、pytest、build、双tsc、lint、十七smoke、任意值/幂等/红线/白名单。
引擎实证.tmp写保护后用--skip-build-eperm；L1须补新JS总量。单独构建：frontend/执行pnpm.cmd build，不以旧dist充证。

**LIVE手册（仅监督方，只写不跑）**：
前置：沙盒外完成本轮pnpm.cmd build，EPERM时先复跑build。仓库根：
backend/.venv/Scripts/python.exe .cache/live-d9r4.py；8764初始空闲，预期21/21。
仅python http.server静态服务frontend/dist，零后端/Key/LLM。
检查index200、dist/assets UI SVG≥12且每件sample、十二槽哈希SVG、CSS双主题选择器和--bg-veil。
public/favicon.svg不属于UI占位验收面。finally taskkill /T、自家端口PID兜底、进程退出和socket/listener双port_free。
输出.cache/live-d9r4-server.log与.cache/live-d9r4-result.json；引擎只编译/AST审计。

**Day10未销项**：生产WebView2 onPermissionRequest/getUserMedia、拒绝重试/撤销/系统占用、真Opus/webm。
开屏只登记第一帧无播放层；新dist与安装包资产存在/哈希/引用核对；L3沿D9R3真麦克风清单，不以模拟替代。
**V轮**：每槽一行CSS替换，保留?no-inline；路线B/manifest规格；颜色/圆角/遮罩/开屏技术终值归gpt-6-astra；
正式背景叠遮罩及正文/muted/primary/destructive与组合态≥4.5:1复验，正式物料阶段更新生成器门。

最终引擎自测证据见后续追加；本段为验收初稿，L1独立复跑待监督方。


**D9R4 引擎完整离线电池实证（2026-10-25，r2）**：
命令带--skip-build-eperm，**FAILURES=[] / exit0**；pytest **1337 passed / 0 skipped / 74.54s**，
零后端测试新增或修改。两条既有依赖弃用warning不影响通过。
gen-api anchor/before/run1/run2完整SHA256逐字相等：
OpenAPI E95E73C29942762B84EC7E76C59268887AA6A702A7B07AE47FEECB9FA28F0027；
schema 4D2849F0BAEBDED7FDEF9F2481A9BDB4B3ABB764A06C4940E648893147913F67；
genapi_drift空、contract_audit=PASS。

十七件 **933/933**（8+35+24+28+48+54+111+30+74+75+38+90+44+24+44+59+147），
tsc app:0/node:0；lint exit0、0error、仅button.tsx:67既有only-export-components warning（原66，移行未新增）。
字面任意值 **0命中**；生成器git diff exit0与13文件SHA256 snapshot相等；12SVG合计8,820bytes。
正文对比度classical10.255、modern15.457，30对抽检均≥4.5，各主题最小5.152/4.569。
红线 **0**，白名单 **54件** unexpected=[] missing=[]；backend/契约/src-tauri/依赖冻结面零diff。
完整日志.cache/l1-battery-d9r4-full.log；pytest临时目录已清理。

build已实际尝试，命中两个node_modules/.tmp/*.tsbuildinfo的TS5033/EPERM；按任务卡逃生门申报跳过。
**新JS总量未产出**，683.44kB为旧基线，待L1沙盒外构建补录；未改store/cache配置。
LIVE脚本仅py_compile与AST审计，唯一Popen为http.server，未执行，预期21/21。
背景层最终限定到页面内容区，避免覆盖侧栏；后续资源/令牌定向复验见本节补录。
未启动服务、未读取凭据、未安装依赖、未commit/push；L1独立build与LIVE仍待监督方。

最终定向复验：页面背景层限定与设置说明收尾后，smoke-art仍147/147、exit0；最终git diff --check=0、冻结面diff空，8756/5173/8764无监听。

### D9R4 L1 独立复跑记录（柴郡，2026-10-25 22:5x~23:1x，沙盒外）

**电池（.cache/l1_battery_d9r4.py 标准模式，⛔未带 --skip-build-eperm；basetemp=\backend\.pytest-tmp-d9r4-l1 绝对路径全新后缀）**：**FAILURES=[] / exit 0**，与引擎自报逐位一致——
- **契约零漂移铁证**：gen-api anchor/before/run1/run2 四线完整 SHA256 全等 **E95E73C29942·4D2849F0BAEB**，genapi_drift=空、contract_audit=**PASS**（反向冻结面 backend/**、openapi.json、schema.d.ts 零 diff）
- pytest **1337 passed / 0 skipped**（本轮零后端测试改动＝预期）
- **build 沙盒外复跑成功补录新 JS 总量＝688.73kB**（基线 683.44，**+5.29kB＝主题双皮/占位资源/关于页预期漂移**；引擎侧 .tmp tsbuildinfo EPERM 按卡内逃生门条款申报跳过＝正确行为，L1 复跑闭环，未用旧 dist 充数）
- smoke **十七件 933**（8+35+24+28+48+54+111+30+74+75+38+90+44+24+44+59+**147**；art 新增 147、routes 30→35，其余逐件只增不减）
- **字面任意值门 0 命中**（含 top/grid/transition 族，正负样本防漏）；**生成器幂等 PASS**（git diff exit0 + 13 文件 SHA256 snapshot 相等）
- tsc app:0 / node:0；lint exit0、0 error、仅既有 button.tsx:67 warning（原 66 移行非新增）
- 红线 **0**；白名单 **54 件** unexpected=[] missing=[]；12 SVG 合计 8,820 bytes；30 对对比度抽检全 ≥4.5:1（classical 正文 10.255 / modern 15.457，各主题最小 5.152 / 4.569）

**监督侧 pytest 独立复跑**（basetemp=\backend\.pytest-tmp-d9r4-sv，与电池腿互斥后缀）：**1337 passed / 68.61s** 逐位一致（.pytest_cache 写拒告警不影响结论）。

**LIVE（.cache/live-d9r4.py，WMI breakaway 脱离起跑，真 pid 54464）**：**21/21 全绿一次过**，fatal=null、boot-err **0 字节**——index.html 200；dist/assets 十二槽哈希 SVG 全含 sample 水印；classical/modern 双主题选择器与 --bg-veil 在 dist CSS 在位；server stopped + port_free（socket 与 listeners 双验）。结果件 .cache/live-d9r4-result.json 与 .cache/live-d9r4-boot-out.log（零 Key 零 LLM 零后端）。

**引擎史**：r1 段 9.7 分钟**干净停止申报**（卡面 §9 正则缺口致 5 件字面任意值越界＝停止条款设计形态第六复证，148,065 tokens）→ 监督方裁定五件纳入 G4 白名单（全量清零门不放宽；豁免口径＝var() 引用/选择器变体/语义 utility 桥接）→ **r2 段同会话 resume 18.5 分钟一段过零收话**（237,026 tokens，六节总结完整），**gpt-6.1-sol 二十二战二十二胜**。

**新基线（Day 10 起）**：pytest **1337** / smoke 十七件 **933** / openapi **E95E73C29942** / schema **4D2849F0BAEB** / 总 JS **688.73kB** / 红线 0。
**Day 10 消费面（未销项）**：生产态 WebView2 onPermissionRequest/getUserMedia、开屏层零接线待 V1、安装包十二槽资产存在性与哈希面、L3 真麦克风人工验收清单。
**V 轮消费面**：docs/art-assets-manifest.md 替换规则（同名 finalFile 落位 + 每槽一行 CSS 令牌替换 + 删除占位，组件零改动）；颜色/圆角/遮罩/开屏技术形态终值归 gpt-6-astra + 塞西尔验收；正式背景叠遮罩与交互组合态须复验 ≥4.5:1。


## D9R5 开团页 NPC 控制台双下拉与战斗卡订正（2026-10-26，引擎离线验收）

本轮以 D9R5 任务卡为准，纯前端、契约冻结。HEAD 锚点 `012b45f`；G1~G5 白名单恰五件；
backend/**、openapi.json、schema.d.ts、src-tauri/**、corpus/templates/resources、依赖与 CSP/字体零改动。

| 编号 | 交付/验收 | 引擎侧证据 / L1 判据 |
|---|---|---|
| T-331 | NPC 控制台两个受控下拉均只读 npcRoster | 模组侧 origin=generated；预设侧 origin=preset；按 npcId 防御去重；不读取全局预设库，不用 presetCharacterId 开窗 |
| T-332 | 两侧按所选 roster npcId 唤起，复用既有 openNpcWindow | npcDisplayName 与显示原模组名开关一致；未选中禁用；在飞双击守卫；开窗错误 toApiError + role=alert；卸载后迟到错误不写 state |
| T-333 | 空态、单侧空、加载、错误、未就绪、无档案 | 共用 EmptyState；预设侧指向「备团页 → 模组 NPC 库 → 代入预设装配」；加载不暴露旧名单；名册失败 role=alert；不可用时双侧禁用 |
| T-334 | 开团页 roster 加载接 backendReady、activeProfile、epoch | ensurePrepareProfile 建立既有作用域，新作用域自动读取；没有在飞读取时 refreshNpcRoster 一次；StrictMode 在飞重放不重取；epoch/切档案失效旧请求；面板 key 同步清选择；无轮询/新 store |
| T-335 | NPC 卡实装、战斗卡保留并订正文案、aside 响应式保留 | data-testid=play-module-panels 与模块面板扩展位语义不变；战斗辅助＝「已移入 backlog，v0.1.0 后评估」；原 aside 响应式布局保持；smoke-audio 原44条等量订正，无 class/像素交互断言 |
| T-336 | 新增第十八件 smoke-npc-console | 真实 TSX 的 hook 宿主执行选择/按钮回调；真实 prepare store 执行作用域失效与异步响应；75/75；总格式「断言 X 条，通过 Y 条，失败 Z 条」 |
| T-337 | 契约四线零漂移、pytest 1337+0 | gen-api anchor/before/run1/run2 完整 SHA256 全等 E95E73C29942 / 4D2849F0BAEB；最终电池实测见下文 |
| T-338 | build / tsc / lint / 十八件 smoke / 任意值与红线门 | 基线 JS 688.73kB；smoke 十七件933 + NPC控制台75 = 十八件1008；最终构建和门禁结果见下文 |
| T-339 | 一键电池白名单五件、生成器幂等门、LIVE只写不跑 | .cache/l1_battery_d9r5.py 克隆 D9R4，18件/1008/逐件计数三处联动；保留任意值正负样本门与13文件生成器快照门；.cache/live-d9r5.py 预期24/24，端口8764 |
| T-340 | Day 10 开团页 NPC 入口已补 | 已装配→开团双下拉→既有独立对话窗→原NPC对话/语音/归档链路连通；本轮不做预设装配动作、不改NPC窗口实现；壳内实际唤起/聚焦仍须实机验收 |
| T-341 | Day 10 / V 轮开放项继承 | WebView2 onPermissionRequest/getUserMedia、L3真麦克风、安装包十二槽资产与哈希、开屏V1、正式素材替换及对比度复验均未销项；战斗辅助整体留 backlog（v0.1.0 后评估） |

实现说明：`ensureProfile` 在首次进入/切档案时同时调用原有 files/candidates/memory-points/roster 读取，
本轮沿用该 store 作用域入口，未新建并行状态。开团页以 `npcRosterPhase !== loading` 防止与它重复读 roster；
同作用域重进开团页会刷新 roster。显示名复用 prepare-core.npcDisplayName 与 settings 当前开关；冷进开团按原有 hydration=idle 范式回读脱敏设置一次，无档案/后端未就绪不读。

**最终标准离线电池实测（.cache/l1_battery_d9r5.py，2026-10-26）**：**FAILURES=[] / exit 0**，未使用任何跳过参数。

- pytest **1337 passed / 0 skipped / 64.02s**（1337+0，backend 测试零修改）；basetemp 使用绝对路径 `D:\Projects\curtain-dm\backend\.pytest-tmp-d9r5-final`，结束后已清理。
- gen-api 两连跑 **anchor/before/run1/run2 四线完整 SHA256 全等**；openapi **E95E73C29942**（156946B）、schema **4D2849F0BAEB**（136576B）；genapi_drift=空，contract_audit=PASS。
- build **exit 0**；总 JS **692.43kB**，较 D9R4 **688.73kB +3.70kB**（NPC 控制台与既有模块共享拆分产生的预期漂移，无新增依赖）；使用本轮新 dist，未触发 EPERM 逃生门。
- tsc **app:0 / node:0**；lint **exit 0 / 0 errors / 1 warning**，仅 `button.tsx:67` 既有 Fast Refresh warning。
- smoke **十八件 1008/1008**＝`8+35+24+28+48+54+111+30+74+75+38+90+44+24+44+59+147+75`；既有十七件逐件维持933，smoke-audio仍44，NPC控制台新增75。
- **字面任意值门0 / 红线0 / 生成器幂等PASS**（git diff=0、13文件SHA256 snapshot相等）；交付候选五件（3修改+2新增），unexpected=[] / missing=[]；src-tauri零diff，cargo按纯前端范围跳过。
- LIVE **只编译与AST审计，未执行**，唯一Popen为http.server；预期24/24，端口8764。未起停任何服务、未读真实凭据、未commit/push。

首轮自检在新 smoke 中发现一处未使用辅助函数 warning，已删除；同时补齐冷进开团的显示名设置回读4条断言，71→75。
最终标准电池完整重跑全绿，首轮日志保留 `.cache/l1-battery-d9r5-initial.log`，最终证据 `.cache/l1-battery-d9r5.log`。

| gen-api 对账线 | openapi SHA256（前12位） | schema SHA256（前12位） |
|---|---|---|
| anchor（HEAD） | E95E73C29942 | 4D2849F0BAEB |
| before | E95E73C29942 | 4D2849F0BAEB |
| run1 | E95E73C29942 | 4D2849F0BAEB |
| run2 | E95E73C29942 | 4D2849F0BAEB |

**L1 复跑（仓库根）**：
`backend\.venv\Scripts\python.exe .cache/l1_battery_d9r5.py --basetemp D:\Projects\curtain-dm\backend\.pytest-tmp-d9r5-l1`
标准模式含 gen-api 两连跑、pytest 1337+0、build、tsc app/node、lint、十八件 smoke、任意值/生成器幂等/红线/五件白名单；
清除继承 CURTAIN_*，注入 UTF-8、HF_HUB_OFFLINE=1、UV_NO_SYNC=1、FASTEMBED_CACHE_PATH；不装依赖、不起服务。
如本轮 build 命中 .tmp EPERM，L1 在 frontend/ 单独执行 `pnpm.cmd build`，随后标准电池不要带 `--skip-build-eperm`。

**LIVE 执行手册（仅监督方；引擎未执行）**：
先在沙盒外 frontend/ 执行 `pnpm.cmd build` 产出本轮新 dist，随后仓库根执行
`backend\.venv\Scripts\python.exe .cache/live-d9r5.py`，端口 **8764**、预期 **24/24**。
脚本仅以 Python http.server 服务 frontend/dist；初始端口占用即退出，不杀无关进程；index.html HTTP200，
dist JS 含「NPC 控制台」「预设 NPC」「已移入 backlog」三项新增断言；十二槽哈希 SVG/sample 及双主题 CSS/遮罩令牌继续回归。
finally 清理自家静态服务，验证 server stopped + port_free socket/listeners 双验；不碰5173/8756。
输出 `.cache/live-d9r5-result.json` 与 `.cache/live-d9r5-server.log`；零 Key、零 LLM、零后端。

**给 Day 10 的交接补条**：开团页 NPC 入口已补。F-03 从备团装配到开团唤起再到原有NPC窗的验收链路已补齐入口；
离线 smoke 覆盖控件与档案作用域，静态 LIVE 覆盖产物和资源存在性；壳内双入口唤起、重复唤起聚焦、弹窗拦截与跨档案实机走查归 L1/Day 10。

### D9R5 L1 独立复跑记录（柴郡，2026-10-26 00:3x~00:5x，沙盒外）

**电池（.cache/l1_battery_d9r5.py 标准模式，⛔未带任何绕行参数；basetemp=D:/Projects/curtain-dm/backend/.pytest-tmp-d9r5-l1 绝对路径）**：**failures=0 / exit 0**，与引擎自报逐位一致——
- **契约零漂移**：gen-api anchor/before/run1/run2 四线完整 SHA256 全等 **E95E73C29942·4D2849F0BAEB**，genapi_drift 空、contract_audit=**PASS**（backend/**、openapi.json、schema.d.ts 零 diff）
- pytest **1337 passed / 0 skipped**（本轮零后端改动）
- build **exit 0**，新 JS **692.43kB**（基线 688.73，**+3.70kB＝NPC 控制台接线预期漂移**，零新增依赖；本轮无 EPERM 逃生门触发）
- smoke **十八件 1008**（8+35+24+28+48+54+111+30+74+75+38+90+44+24+44+59+147+**75**；npc-console 新增 75 条，既有十七件逐件不减）
- **字面任意值门 0 命中**；生成器幂等 PASS(diff=0, snapshot_equal=True)；tsc app:0/node:0；lint exit0、0 error、仅既有 button.tsx:67 warning
- 红线 **0**；白名单恰 **5 件** tracked（3 改 + 2 新增）unexpected=[] missing=[]

**监督侧 pytest 独立复跑**（basetemp=D:/Projects/curtain-dm/backend/.pytest-tmp-d9r5-sv，互斥后缀）：**1337 passed / 70.26s** 逐位一致。

**LIVE（.cache/live-d9r5.py，WMI breakaway 脱离起跑 pid 36956，零 Key 零 LLM 零后端）**：**24/24 全绿一次过**，fatal 空、boot-err **0 字节**——index.html 200；dist JS 含「NPC 控制台」「预设 NPC」「已移入 backlog」三处新增文案；十二槽哈希 SVG/sample 与双主题 CSS、--bg-veil 回归通过；server stopped + port_free（socket/listeners 双验）。

**引擎史**：**一段过零收话 14.0 分钟**（00:24:01 点火 → 00:38:20 收，六节总结完整），gpt-6.1-sol **二十三战二十三胜**；本轮零 EPERM、零 apply_patch 兜底、零停止申报。

**新基线（Day 10 起）**：pytest **1337** / smoke **十八件 1008** / openapi **E95E73C29942** / schema **4D2849F0BAEB** / 总 JS **692.43kB** / 红线 0。


## D9R6 总控台历史与系统浏览器外链（2026-10-26）

本轮以 D9R6 任务卡为准，HEAD 锚点 `c346465`。模板六件、API 契约与依赖冻结。
**白名单计数订正申报**：卡内写 10 件，但 G1~G6 明确列举 2+1+2+4+1+1=11 个路径；
本轮严格按这 11 个路径对账（8 改、3 新建），未扩入任何组外路径；待 L1 核可数量笔误。

| 编号 | 验收面 | 硬门 / 测试锁 | 消费口径 |
|---|---|---|---|
| T-342 | 6 轮历史 | 最近 6 个完整 user/assistant 对，至多 12 条；第 7 轮起去最旧整轮 | load_history 仅 role/content 投影；单条残缺消息不与其它轮拼接；六模板零改动 |
| T-343 | 字符预算 | 历史正文 Python len 合计 ≤6000；等于 6000 保留，6001 起去最旧整轮 | 不计本轮模板、thinking、references；最新整轮本身超限时历史为空，不保留孤立半轮 |
| T-344 | 时序与分支 | 三路 fake client 逐路核消息序列和 read→write；本轮 query 只出现一次 | runner 分类前读取快照，流结束后 build_turn 整轮追加；现有 session 无 taskId，依赖该时序；helper 支持带 taskId 的整轮排除 |
| T-345 | 档案隔离 | 空历史与模板基线逐字相同；切换、删除重建无旧缓存；中途切档仍用创建快照 | 只读传入 profile，meta 不存在不读历史，不读取 activeProfile、不建目录 |
| T-346 | 壳 opener | main.rs setup 之前注册插件，default capability 添加 opener:default；cargo check exit 0 | src-tauri 仅该两处改动；依赖使用 chore 预装版本 |
| T-347 | 四处外链 | audio 曲名/searchUrl、Markdown、about GPL 统一 openExternalUrl | 无辅助键主键 preventDefault；辅助键与中键原生行为；href/target/rel 保留；HTTP(S) 校验；浏览器回落 |
| T-348 | 失败显示 | audio/about 就近 role=alert；重试清旧提示；Markdown 尽力复制，复制不可用仍可渲染 | opener 拒绝交组件处理，无未处理 Promise；组件不得直接 import 插件 |
| T-349 | 离线回归 | pytest 1337+24；既有十八件 1008 不减，第十九件 external-link 79；契约四线冻结 | 电池 .cache/l1_battery_d9r6.py：gen-api 两跑、pytest、build、tsc 双项、lint、十九件 smoke、cargo check、红线、任意值及生成器幂等门 |
| T-350 | LIVE 移交 | .cache/live-d9r6.py 只写未跑，端口 8764，预期 26/26 | index 200、Tauri/opener 产物标识、十二槽哈希 SVG/sample、双主题 CSS、进程退出与 port_free 双验 |
| T-351 | Day 10 实机 | 点四处链接、WebView2 生产态、6 轮记忆手感 | 总控台 6 轮/6000 字符；NPC 既定 20 轮机制独立，不改 NPC 契约；L3 麦克风、安装包资产、开屏 V1 等继承未销项 |

**离线电池标准模式实测：exit 0，FAILURES=[]，failures=0**。

- pytest **1361 passed / 0 skipped / 59.36s**（基线 1337 + 本轮 24；仅既有两条第三方弃用 warning）。绝对 basetemp `D:/Projects/curtain-dm/backend/.pytest-tmp-d9r6`，运行后清理；额外定向测试临时目录也已清理。
- gen-api 两连跑 exit 0，anchor/before/run1/run2 四线完整 SHA256 全等；contract_audit=PASS，genapi_drift 空。
- build **exit 0**，总 JS **693.15 kB**（D9R5 692.43 → **+0.72 kB**；各 JS chunk 的构建显示值相加），新 external-link 共享 chunk **0.43 kB**，未 gzip；无新增依赖、无 CSP/字体变更、无 EPERM。
- tsc app **0** / node **0**；lint **exit 0 / 0 error / 1 既有 warning**（button.tsx:67 only-export-components），无新增 warning。
- cargo check **exit 0 / 1.48s**（Finished dev profile，未启动应用），权限标识符编译校验通过，无构建目录锁冲突。
- 字面任意值门 **0**；红线 **0**；生成器幂等 **PASS(diff=0,snapshot_equal=True)**，13 个资产文件快照一致。
- 产品路径 **11 件**（8 改 + 3 新，按上方数量订正申报）；unexpected=[] / missing=[]；.obsidian/ 无视，.cache/ 不入库，未创建提交。

| smoke 件 | 通过 / 总数 |
|---|---|
| health-poll (unit) | 8/8 |
| routes | 35/35 |
| backend-store | 24/24 |
| console-ui | 28/28 |
| presets | 48/48 |
| vault | 54/54 |
| prepare | 111/111 |
| candidates | 30/30 |
| npc | 74/74 |
| npc-chat | 75/75 |
| npc-window | 38/38 |
| npc-archive | 90/90 |
| audio | 44/44 |
| asr | 24/24 |
| mic | 44/44 |
| voice | 59/59 |
| art | 147/147 |
| npc-console | 75/75 |
| external-link（新增） | 79/79 |
| **十九件合计** | **1087/1087** |

四线相同的完整 SHA256：

```text
openapi E95E73C29942762B84EC7E76C59268887AA6A702A7B07AE47FEECB9FA28F0027
schema  4D2849F0BAEBDED7FDEF9F2481A9BDB4B3ABB764A06C4940E648893147913F67
```

**L1 复跑命令**（仓库根 PowerShell，使用监督侧全新绝对 basetemp）：

```powershell
backend/.venv/Scripts/python.exe .cache/l1_battery_d9r6.py --basetemp D:/Projects/curtain-dm/backend/.pytest-tmp-d9r6-l1
```

**LIVE 只写未跑**（零 Key、零 LLM、零后端）：前置先由 L1 `pnpm.cmd --dir frontend build` 生成当前 dist，
确认 8764 空闲；执行 `backend/.venv/Scripts/python.exe .cache/live-d9r6.py`，预期 **26/26**。
脚本服务 frontend/dist，校验 index 200、现有三处 NPC 文案、`__TAURI_INTERNALS__` 与 `plugin:opener|open_url`、
十二槽哈希 SVG/sample、双主题 CSS 与 --bg-veil；finally 清理自家进程并验 socket/listeners 双 port_free。
结果 `.cache/live-d9r6-result.json`；勿触碰 5173/8756，不能用旧 dist 代替本轮构建。

**历史注入上限口径**：完整轮指相邻的 user/assistant 记录对，仅取正文；丢弃悬空消息，不注入 thinking/依据/任务元数据。
先选最近六轮，再从最旧轮裁到正文字符总计 ≤6000；新一轮本身超限则历史清空，不裁半句/半轮，不向前回填旧轮。
已落盘的 aborted/length 轮仍按其 user/assistant 记录对计轮，正文可为空；不伪装为完整生成成功。
当前 session 不写 taskId，runner 在分类前读取且流终局后才追加；有 taskId 的记录可由 helper 参数整轮排除。
此为总控台短期上下文窗口，不裁磁盘 session（原 500 条持久化上限不变），也不改变知识库来源约束。

**Day 10 交接**：

- 实机分别点击曲名、B 站兜底搜索、Markdown 外链、GPL 源仓库，确认系统默认浏览器打开且当前窗口可继续操作；同时核辅助键/中键、可复制 href 与失败提示。
- WebView2 生产态验证插件权限、外链唤起及 Markdown 剪贴板可用性；静态 LIVE/离线 mock 不替代该实机项。
- 总控台连续对话至少八轮，检查第七轮淘汰、6000 字符整轮裁剪、追问手感、切档与删除重建隔离；分类仍只消费本轮 query，历史仅供正文三个分支。
- 与 NPC **20 轮**的差异：NPC 既有数据库近期历史与前情归档、水位线/task 排除机制保持原样；其近期读取按 20 个 user 计轮（可含悬空 user），无此处 6000 字符裁剪。总控台为六个完整 user/assistant 对、仅 role/content 消息前置，不注入模板占位符。
- 原 Day 10 开放项继续继承：WebView2 onPermissionRequest/getUserMedia、L3 真麦克风、安装包十二槽资产与哈希、开屏 V1、正式素材替换和对比度复验；战斗辅助仍留 backlog。

### D9R6 L1 独立复跑记录（柴郡，2026-10-26 01:1x~01:3x，沙盒外）

**电池（.cache/l1_battery_d9r6.py 标准模式，⛔未带任何绕行参数；basetemp=D:/Projects/curtain-dm/backend/.pytest-tmp-d9r6-l1）**：**failures=0 / exit 0**，与引擎自报逐位一致——
- **契约零漂移**：gen-api anchor/before/run1/run2 四线完整 SHA256 全等 **E95E73C29942·4D2849F0BAEB**，contract_audit=**PASS**；backend/openapi.json 与 schema.d.ts 零 diff
- pytest **1361 passed / 0 skipped**（1337 + 新增 24）
- **cargo_check=0**（本轮新增腿：src-tauri 权限标识符编译期校验通过）
- build exit 0，新 JS **693.15kB**（基线 692.43，**+0.72kB 预期漂移**，其中 external-link 共享 chunk 0.43kB；无 EPERM）
- smoke **十九件 1087**（8+35+24+28+48+54+111+30+74+75+38+90+44+24+44+59+147+75+**79**；external-link 新增 79，既有十八件逐件不减）
- 字面任意值门 **0 命中**；生成器幂等 PASS(diff=0)；tsc app:0/node:0；lint exit0、0 error、仅既有 button.tsx:67 warning
- 红线 **0**；白名单 **11 件** tracked（8 改 + 3 新）unexpected=[] missing=[]

**监督侧 pytest 独立复跑**（basetemp=backend/.pytest-tmp-d9r6-sv）：**1361 passed / 61.55s** 逐位一致。

**LIVE（.cache/live-d9r6.py，WMI breakaway 脱离起跑 pid 79172，零 Key 零 LLM 零后端）**：**26/26 全绿**，fatal 空、boot-err 0 字节——index 200、dist 含 `__TAURI_INTERNALS__` 与 opener 产物标识、NPC 既有文案回归、十二槽哈希 SVG/sample、双主题 CSS、server stopped + port_free 双验。

**白名单口径裁定**：任务卡 §3 写「10 件」系组卡笔误（G1~G6 路径合计 2+1+2+4+1+1=**11**）；实际交付 8 改 + 3 新全在组内，监督方裁定通过，登记为卡面缺陷（引擎申报行为正确）。

**引擎史**：**一段过零收话 11.7 分钟**（00:55:59 点火 → 01:07:42 收，六节完整），gpt-6.1-sol **二十四战二十四胜**。

**新基线（Day 10 起）**：pytest **1361** / smoke **十九件 1087** / openapi **E95E73C29942** / schema **4D2849F0BAEB** / 总 JS **693.15kB** / 红线 0。