# 《帷幕》v1.0 技术架构

> 版本：v1.0（2026-09-10 定稿）｜作者：塞西尔 + 柴郡
> **文档定位：本文档是给 Codex（vibe coding）的唯一架构主文档。** 所有代码实现以本文档 + 《帷幕-第一期产品需求文档》（PRD，需求口径）为准。
> 旧《帷幕-技术实现.md》为历史讨论存档（含大量方案对比过程），**永不直接喂给 Codex**；本文档未覆盖的实现细节，按需查 PRD 对应功能条目或《帷幕-RAG技术方案.md》（RAG 模块专用）。
> **变更规则：任何架构级变更，先改本文档、再改代码。** 文档头部版本记录同步更新。
>
> 版本记录：
> - v1.0（2026-09-10）：MVP 技术选型定稿成文（塞西尔拍板：前端 React、壳 Tauri 2、服务端 Python；其余按柴郡推荐）。取代《帷幕-技术实现.md》的 Codex 主文档职能。

---

## 一、技术栈总表（定稿，执行口径）

| 层 | 选型 | 版本基准 |
|---|---|---|
| 桌面壳 | **Tauri** | 2.x |
| 前端框架 | **React + TypeScript + Vite** | React 19 / TS 5.x / Vite 最新稳定版 |
| UI 组件 | **shadcn/ui + Tailwind CSS** | Tailwind 4.x（组件代码复制进仓库，可自由修改） |
| 状态管理 | Zustand | 最新稳定版 |
| 路由 | React Router | 7.x（路由级懒加载） |
| 后端框架 | **Python + FastAPI + uvicorn** | Python 3.12 |
| Python 工程管理 | **uv + pyproject.toml** | 禁用 poetry/pip 裸装 |
| 接口契约 | Pydantic v2 → OpenAPI → **openapi-typescript 生成前端类型** | 生成物提交进仓库 |
| 本地向量检索 | **sqlite-vec** | — |
| 向量化推理 | **fastembed（ONNX Runtime + bge-small-zh）** | ⛔ 禁止引入 PyTorch / sentence-transformers |
| 本地 ASR | **faster-whisper**（small 模型随包分发） | — |
| 后端打包 | **PyInstaller onedir** → Tauri externalBin（sidecar） | ⛔ 禁用 onefile 模式 |
| 前端构建 | Vite build → Tauri frontendDist | — |
| 包管理（前端） | pnpm | — |
| 许可证 | 主仓 **AGPL-3.0**；GPL-3.0 语料文件级隔离随 release 分发 | 见第六章 |

### 红线约束（违反即返工）

1. **语言分工**：后端/数据处理/管线一律 Python；前端一律 TypeScript；Rust 壳仅限样板代码（拉起 sidecar、窗口管理、生命周期），**禁止在 Rust 里写业务逻辑**。
2. **第三方依赖准入**：引入任何第三方依赖或借鉴第三方仓库前必须 check 许可证——宽松系（MIT/Apache/BSD）可并入、保留署名；GPL 系仅允许进语料隔离区；闭源/许可证不明一律禁止。
3. **联网边界**：程序内联网行为仅一类 = 音频次级兜底（用户主动触发）。其余全部功能离线 100% 可用。语音转写全程本地。
4. **外部 API 统一出口**：所有 LLM / embedding / 联网兜底调用必须经后端 LLMClient 适配层，**前端禁止直连任何外部 API**；API Key 只存后端。
5. **无 GPU 假设**：全部推理走 CPU（ONNX Runtime / CTranslate2）。

---

## 二、系统架构

### 2.1 三层进程模型

```
┌──────────────────────────────────────────────┐
│ Tauri 2 主进程（Rust 壳，样板代码）              │
│  · 启动时 spawn Python sidecar，监控生命周期     │
│  · 应用退出时确保 sidecar 一并终止               │
│  · sidecar 环境注入 PYTHONUTF8=1、              │
│    PYTHONIOENCODING=utf-8（Windows 编码红线）    │
│  ┌────────────────┐   ┌────────────────────┐ │
│  │ 前端 React+TS    │──→│ Python sidecar      │ │
│  │ (WebView 内)     │   │ FastAPI @ 127.0.0.1 │ │
│  │                 │←──│ :8756               │ │
│  └────────────────┘   └────────────────────┘ │
└──────────────────────────────────────────────┘
```

- **Python sidecar**：PyInstaller onedir 产物，由 Tauri externalBin 声明；FastAPI 绑定 `127.0.0.1:8756`（固定端口，仅回环，不对外）。承载全部业务逻辑。
- 桌面壳启动通过 `/api/health/identity` 校验后端运行模式、版本、构建来源与指纹、数据和资源目录。只复用匹配的实例；冲突时提示退出占用端口的应用，端口和原进程保持原状。
- **前端**：纯 UI 层，经 localhost 调 sidecar；开发期 Vite dev server 代理到 8756。

### 2.2 通信协议（三通道）

| 场景 | 协议 | 说明 |
|---|---|---|
| 常规请求/响应 | REST JSON | OpenAPI 契约，Pydantic 模型为单一事实来源 |
| LLM 流式输出 | SSE | FastAPI StreamingResponse，前端 EventSource 消费 |
| 长任务进度（模组解析向量化/批量曲库打标等） | 统一任务模型 | POST 创建任务返回 task_id → SSE 推进度 → 可取消 |

**接口契约工作流**：后端改 Pydantic 模型 → 重新导出 OpenAPI schema → `openapi-typescript` 再生成 `frontend/src/api/schema.d.ts` → 前端类型不一致处编译期报错。生成物提交进仓库，禁止手改。

---

## 三、仓库结构（monorepo）

```
curtain/
├─ src-tauri/                  # Rust 壳（样板，不写业务逻辑）
│  ├─ src/main.rs              # sidecar 拉起/监控/终止
│  ├─ tauri.conf.json          # bundle.externalBin 指向 sidecar
│  └─ binaries/                # PyInstaller 产物（构建脚本复制进来，按 target-triple 命名）
├─ frontend/
│  ├─ src/
│  │  ├─ api/                  # schema.d.ts（生成物）+ fetch/SSE 封装客户端
│  │  ├─ pages/                # 页面：备团 / 开团(总控台) / NPC / 战斗 / 音频 / 仓库管理 / 设置
│  │  │                        #（与 PRD 7.x 页面结构对应，路由级懒加载）
│  │  ├─ components/           # shadcn/ui 组件（代码在仓库内，自由改）+ 业务组件
│  │  ├─ stores/               # Zustand stores（按模块拆分）
│  │  └─ main.tsx
│  ├─ package.json / vite.config.ts / tsconfig.json
├─ backend/
│  ├─ app/
│  │  ├─ main.py               # FastAPI app 组装 + 模块 router 聚合注册
│  │  ├─ api/modules/          # 六大模块 router（插件式注册，见 4.1）
│  │  │  ├─ console.py         # AI 总控台（F-01）
│  │  │  ├─ dict.py            # 资源字典（F-02 查询侧）
│  │  │  ├─ npc.py             # NPC 控制台（F-03）
│  │  │  ├─ combat.py          # 战斗辅助（F-04）
│  │  │  ├─ audio.py           # 音频检索（F-05）
│  │  │  └─ repo.py            # 仓库管理：知识库版本/预设NPC库/API配置（F-01-4、7.3）
│  │  ├─ core/
│  │  │  ├─ llm/               # LLMClient 适配层（外部模型 API 唯一出口，见 4.2）
│  │  │  ├─ rag/               # 向量化 + 检索（fastembed + sqlite-vec，见 4.3）
│  │  │  ├─ asr/               # faster-whisper 封装（见 4.5）
│  │  │  ├─ tasks.py           # 统一长任务模型（见 4.4）
│  │  │  └─ config.py          # 用户配置 / API Key 持久化（落用户数据目录）
│  │  ├─ corpus/               # 不全书加工管线（release 构建期工具：解压→转码(gb18030)→清洗→切块→向量化→建索引；⛔运行时零 import、不进 exe，Phase 3 公开时不开源）
│  │  ├─ templates/            # 各模块 prompt 模板（与代码逻辑分离，按模块分文件）
│  │  └─ db/                   # sqlite 业务库 + sqlite-vec 向量库访问层
│  ├─ pyproject.toml / uv.lock
│  └─ curtain-backend.spec     # PyInstaller onedir 配置
├─ resources/                  # 随 release 分发的数据目录（不进 exe）
│  ├─ corpus-gpl/              # 加工后的《5E不全书》语料 + GPL-3.0 许可证文本 + 来源声明
│  ├─ audio-library/           # 预建曲库 237 张卡片（战斗56/氛围71/环境音效30/情绪80）
│  └─ asr-models/              # faster-whisper small 模型
├─ scripts/                    # 一键构建/再生成类型/曲库向量化等脚本
├─ LICENSE                     # AGPL-3.0
├─ THIRD_PARTY_NOTICES.md      # 第三方依赖署名汇总（MIT/Apache 保留义务）
└─ README.md
```

**用户数据目录**（运行时生成，不进仓库）：`save/<模组档案>/`——模组专属知识库、总控台 session、NPC 信息包、NPC session、战斗配置，按 PRD「模组档案制」实时落盘。全局配置（API Key、归档策略）另存用户数据目录根。

NPC 对话按同一档案下的 NPC ID 与入口隔离：开团实战（`play`）沿用 `npc/<npcId>.db` 和 `npc/<npcId>.archive.json`；备团对话测试（`prepare`）使用带 `-prepare` 后缀的对应文件。旧记录保持在开团侧，备团侧独立起档。会话回显、删除、归档和模型上下文均使用同一入口参数。人物卡和授予的记忆点为同一 NPC 的资料，编辑记忆点的入口仅在备团测试窗口。

---

## 四、关键机制规范

### 4.1 模块化 router 注册（外围快速迭代的核心）
- 每个业务模块 = `api/modules/` 下一个 router 文件，暴露 `router = APIRouter(prefix="/api/<module>", tags=[...])`；`main.py` 仅做聚合注册。
- **新增功能 = 在模块文件内加端点，或新增模块文件 + main.py 加一行注册；禁止修改 core/ 来适配单个模块的需求。**
- 前端页面目录与后端模块一一对应，模块间不互相 import 内部实现（要走就经 core/ 公共服务）。

### 4.2 LLMClient 适配层（core/llm/）
- 统一封装 OpenAI-compatible 接口（默认 DeepSeek，用户可配任意兼容端点）。能力：chat completion、SSE 流式、超时/重试、Key 探活（仓库管理页【测试】按钮即调此层 probe 接口，秒级返回）。
- 双模式 API 配置（PRD F-01-4）：全局 API / 分页面 API，由 config.py 持久化、本层读取。
- API 未配置/探活失败 → 返回明确错误码，前端弹红色告警「API配置不可用，请前往仓库管理页面检查」（PRD 待确认 #30 定案），不做静默回退。
- **官方思考参数（2026-10-30）**：精确 host 匹配；DeepSeek 使用 `thinking.type=enabled` 与官方支持的 `reasoning_effort=low`，不再传无效的 `thinking.budget_tokens`。DashScope 保留 `thinking_budget=输出额度/2`。effort 是强度控制，不是 token 硬上限；不能保证正文一定产生。[DeepSeek 官方说明](https://api-docs.deepseek.com/guides/thinking_mode/)。

### 4.3 RAG 检索管线（core/rag/）
- Embedding：fastembed（bge-small-zh，ONNX，CPU）。
- 向量库：sqlite-vec，**一库一文件**——全局不全书库 / 每个模组档案的「模组知识库（上帝视角）」库 / 每个 NPC 的记忆点库，**物理隔离**（PRD F-03-7：NPC 检索只命中自己的记忆点 + 全局库，绝不串台）。
- 切块策略、gb18030 转码、清洗规则、词条结构利用：**按《帷幕-RAG技术方案.md》执行**（该文档是 RAG 模块的实现蓝图，喂 Codex 写 RAG 时随本文档一起给）。
- 检索只把精排 Top-N 片段喂 LLM（省 token 原则）。
- **职业基础资料直取（2026-10-29）**：规划后的职业子查询从核心职业目录识别基础职业页，名字与规则均取自语料，按所问等级抽取同页核心特质与已解锁能力，每页上下文最多 4000 字。明确版本时只取对应版本；匹配职业基础页后不再将“生命”等泛词补全为法术别名。最终未选中的来源页不会注入上下文。
- **总控台情境推理（2026-10-29）**：同一次意图分类同时生成有界检索计划，消费任务档案内最近 6 轮/6000 字符历史，将追问补全为可独立检索的问题。最多 6 条、每条 160 字的子查询加原问题分别走现有混合检索，按 `(scope, chunk_id)` 去重；先保障子问题覆盖，再用 RRF 补齐，最终仍受请求 `topK` 限制。不增设第二次云端规划调用，不改变 API/SSE 形状或物理库隔离。
- **查询与操作分离**：介绍人物、查 NPC 背景或评估战术均为知识问答；只有当前输入明确要求打开人物窗口、扮演或发起对话时才能进入 NPC 操作提示。代码对 NPC/战斗操作意图再核验；提及人物或怪物不构成操作授权。
- **总控台分阶段思考（2026-10-30）**：意图分类与检索规划在已支持的官方端点显式关闭思考，保留既有 2048 token JSON 上限；同一次分类增加可选内部字段 `answerMode=lookup|analysis`，不增加云端规划调用。直接查询、人物介绍、完整面板和清单用 lookup（非思考）；比较、计算、战术与风险判断用 analysis（DeepSeek low；DashScope 沿用已有预算控制）。字段缺失/非法、分类降级、代码识别的复杂请求及含糊追问保守使用 analysis。模式不改变意图路由、检索范围、历史隔离、用户生成上限或 API/SSE 格式。官方端点直接使用已知参数，不做额外能力嗅探、不改写全局检测缓存；未知兼容端点保持既有行为，不猜测供应商参数。NPC 对话和备团生成继续使用原策略。
- **事实与推导分离**：规则数值/模组设定以检索证据为准，主持人提供的角色和场景事实同样有效；允许基于二者计算、比较、组合战术并标明假设。缺少部分证据时说明具体缺口并继续回答有依据的部分，不把“未检索到”推断成“知识库不存在”，不为推导编造规则。
- **对话首字延迟（2026-11-26）**：明确指定 2014/2024 版的法术射程短问、限定对应《玩家手册》的职业与环阶清单，在条目唯一且可由内置语料直接取证时本地回答并保存来源。其余问法沿用意图分类与生成。单轮按查询复用向量和别名表快照，各库仍独立检索与排序；总控台分类与正文请求共用轮内 HTTP 连接池，未知兼容端点采用上游默认思考行为并跳过无效探测。等待上游首个有效流事件和其后读块空闲分别计时，均为 60 秒。服务端记录分类、检索、提示词组装、首段思考、首段正文与终局耗时；NPC 按输入区段记录字符数。
- **总控台本地证据整理（2026-10-30）**：仅正文知识上下文启用；检索召回、跨库权重、最终 topK、来源引用、NPC/备团与单库检索接口保持原策略。短页（≤4000 字）完整保留；长页将命中块及邻块映射回原文完整段落，优先保留能完整取得的小节、祖先标题与引导条件，再合并重叠区间。多处命中不再无条件带入两处之间的全部段落。相邻条件/例外段继续保留，跨段显式指代无法局部确认时保守保留整页；映射失败沿用已有上下文，不按关键词删句、不改写数值、不做跨来源/跨版本相似去重。职业等级资料沿用既有直取，面板/原文/全部能力等完整请求绕过压缩与职业摘要，使用已选来源完整页；法术结构化清单不进入此流程。区间取证与数据库读取在线程执行，不新增云端摘要调用，日志只记来源数、字符数与完整模式，不记资料正文。字符减少比例不等于实际计费或思考 token 的减少比例。
- **全局库落位口径（✅ 已拍板＝方案 A「就地只读」，PRD 待确认 #31，2026-09-23 塞西尔定案）**：运行时以 `file:...?immutable=1` 只读 URI **直接打开随包构建产物** `resources/corpus-gpl/db/corpus-global.db`（D3-R2 产出 db 218.3MB / 含 text 合计 244.4MB），零复制、零用户目录膨胀，契合 PRD v2.12「随包只读」。实装口径（Day 4 R1）：① `app/db/paths.py` 全局库解析改**只读分支**→随包 resources 路径（dev 态＝仓库 `resources/corpus-gpl/db/`；生产态＝安装目录相对路径，随 Day 9/10 打包定）；② 连接层对全局库以 immutable URI 打开——**⛔无 WAL、⛔零写路径**（immutable 下 SQLite 直接拒绝写＝天然护栏，实测报错 attempt to write a readonly database）；③ `<data_dir>/db/` 仅存可写库（business/audio），全局库**不进**用户数据目录；④ ⚠️ 产物库文件头为 WAL 模式（构建期写入所致）但收尾 checkpoint 干净（零 -wal/-shm 残留）→ immutable 可直读；**corpus 构建管线收尾必须保证 checkpoint 后关闭**，否则 immutable 打开失败或读到旧数据（Day 9/10 打包轮验证项）。可行性已实测（2026-09-23 柴郡探针 12/12 全绿：immutable 连接 + sqlite-vec vec0 KNN「火球术」Top-1 命中玩家手册2024>法术详述>3环原文 + FTS5 BM25 + 只读强制 + 查询前后零 sidecar 副产物 + 总账对账 7016/41356 + corpus_meta 可读；探针 workspace `tools/curtain_immutable_probe.py`）。方案 B（首次运行复制到 data_dir）废止。
- 曲库检索：237 张卡片在音频模块开发期做打标向量化（同一 fastembed + sqlite-vec 管线，独立库文件），检索词字段已清理定稿（2026-09-08）。开团页优先本地检索：补充风格时，类别和标签参与向量查询，关键词通道使用补充描述中的有效词；同一首曲目需双通道命中并符合选中的类别和标签才计入强匹配。用户可主动打开 B 站补搜。

### 4.4 统一长任务模型（core/tasks.py）
- 所有 >10s 操作（模组解析向量化、模组解析三轮流程、批量曲库打标）一律走任务模型：`POST /api/tasks` 创建 → task_id → SSE `/api/tasks/{id}/events` 推进度 → `POST /api/tasks/{id}/cancel` 取消。
- 模组投喂在文件边界停止。取消请求可先返回运行态，当前文件停止写入后才发布取消终局；档案在上传落盘、文件处理和删除期间互斥。取消结果报告已处理与待继续的文件数。
- 按档案保存投喂与备团任务检查点。投喂可以用原清单从已确认的文件之后继续；索引、原件归档和检查点之间发生中断时，用同一文档 ID 和源摘要幂等收尾。备团生成中断后提示核对已保存结果并手动重试。事件流仍由内存提供，重启后的入口为备团页恢复列表。
- 投喂日志记录清单、逐文件解析、索引、归档和任务总耗时。从 `backend/` 运行 `uv run python scripts/module_check.py --write-prepare-eval-sample <新目录>` 生成固定验收样本，包含长篇 TXT、双栏 PDF、仅加粗标题的 DOCX，以及独立的别名、证据出处和角色知识真值。
- 备团提取直接读取档案模组库的文档正文，按文件、页和段分批覆盖全篇。候选记录原文出处，合并有原文依据的别名，并保留原文可以区分的同名人物。新投喂 PDF 保存页边界，清晰双栏按栏读取。DOCX 保留 Word 标题和符合短独立加粗条件的标题。旧索引缺页边界时以文件和原文段落定位。
- 普通 NPC 的备团证据按人物及其别名选取，过滤明确的保密和不知情文本。记忆点先核对引文和位置，再独立检查引文支持与角色知情。人物卡使用该角色的证据和已确认记忆点。候选、记忆点、装配任务绑定同一模组修订，投喂更新后要求重新取证，已生成的人物卡仍可使用。
- 模组文档按单文件内容、路径和处理版本确定身份。追加补遗保留原文档及索引，模组修订仍由当前文档集合决定。同档案可复用同字节、同解析器版本的正文，以及同嵌入模型版本、同完整输入的向量。模组库记录切块、向量和写库耗时。记忆点共用本轮拆句，最多并行处理两个角色，按选择顺序保存。遇到限流后退避并串行请求，核验失败时仅重试核验，再次失败则记录原因。
- **总控台流式响应与终局（2026-10-30）**：完整累积每条 SSE delta，每 80ms 合并发布 UI 状态；done/error 立即收尾并取消待发布定时器，切档/epoch/reset 同样清理。历史气泡及 Markdown 使用 memo，历史搜索仅在消息/关键词改变时计算；折叠思考按需挂载、展开后独立限高滚动。空白正文的模型终局转为 `LLM_UPSTREAM_ERROR`，任务标失败；普通问答保留诊断记录，刷新失败保留原回答。`length` 带部分正文仍保留结果并提示可能截断；不自动切换模型或重复付费请求。
- **防回归验收**：`frontend/scripts/smoke-console-controls.mjs` 覆盖合并更新、终局末尾不丢、error/切档清理；`smoke-console-browser.mjs` 使用页面实际加载的 Vite store（含 HMR URL）及人工 EventSource，在 100 轮容量下压入 2400 段输出，检查发布频率、响应间隔、折叠思考、终局按钮与输入。所有生成/取消/历史请求均本地替身，不写真实档案、不发送知识库资料。Playwright 可由 `CURTAIN_PLAYWRIGHT_MODULE` 指定，前端地址可由 `CURTAIN_FRONTEND_URL` 指定。
- 全局规则知识库**随包内置、运行时只读**（PRD v2.12，2026-09-19：F-02-3 手动上传替换已删除）：corpus-global.db 由构建期工具 corpus/ 加工产出（⛔不进 exe、Phase 3 公开时不开源），运行时只读版本信息展示；「先建后删」替换逻辑随之废止。用户上传行为限缩至模组档案（txt/docx/pdf）与 NPC 卡等非核心资源。

### 4.5 本地 ASR（core/asr/）
- faster-whisper + small 模型（随包 `resources/asr-models/`），CPU int8，全程本地零联网；保留同步 `POST /api/asr/transcribe`。
- 2026-10-31：AudioWorklet 持续采集并跨块重采样为 16 kHz 单声道 PCM；满 2 秒采样立即触发首段，此后约每新增 2 秒提交 WAV。依据词级时间戳确认两次一致且距尾部 3 秒以上的前文，只重识别未确认尾部；优先在分句边界确认并保留 1 秒重叠，单窗口最多 12 秒。满窗口时确认较早词以推进游标；慢 CPU 按音频顺序追赶，不跳过未识别音频，每会话一个请求在飞。单次收音仍限 55 秒。使用 beam_size=5、temperature=0 单次确定性解码，不在未完句尾反复升温采样；这是 Whisper 滚动转写，刷新间隔取决于本机推理速度。
- 后端先做 Silero VAD，无语音直接返回空文本且不加载 Whisper；有语音再做带 400ms 边缘保护的 VAD 识别，保留原音频时间戳。阈值 0.35、最短语音 64ms、静音分割 500ms；sidecar 显式收集 faster-whisper 随包的 Silero ONNX 数据文件。`detectOnly` 只探测语音与末端位置，跳过 Whisper。
- `GET /api/asr/vocabulary` 在每次收音前生成固定术语快照：内置产品词 + 当前模组名 + 候选/已装配 NPC 名称；没有激活档案仍可使用产品词。只读名称，不发送档案正文。`POST /api/asr/transcribe` 支持可选 `vocabulary`（至多 64 项，每项 32 字）、`wordTimestamps`、`detectOnly`、`language`（省略自动检测；当前中文界面传 zh，仍支持中文间的英文缩写）；提示完整词项有界，最多约 180 字符/180 token。指定 language 时 `languageProbability=1` 表示配置值，并非转写置信度，避免把它当作准确率。响应增加 `words`、`hasSpeech`、`speechEndMs`，其他产品可通过词表参数复用本地引擎。Whisper 提示是识别偏置，不能保证专名或口头纠正完全正确。
- 停止先 flush 尾部采样；已有相同音频结果可复用。新增尾段不超过 1 秒且旧末端已静音时，先探测是否新增语音，确认无新增语音才复用，否则继续识别。交付前重新校验麦克风身份。两处 UI 均显示前文与可修订尾部；只有最终结果进入原回调，取消恢复原草稿。无 AudioWorklet 时回退 MediaRecorder 停止后整段识别，同样使用 VAD 和术语提示。
- 选型研究保留在共享 OpenViking 资源 `viking://resources/原生流式ASR选型与改造建议-2026-10-30`：原生流式与分层热词是后续候选，当前没有更换模型。
- 麦克风**全局单开**（PRD F-03-6 单一来源）：总控台麦克风与 NPC 窗口麦克风互斥，由后端持有占用状态锁，前端只做 UI 反馈。

### 4.6 模组档案路由与生命周期（core/config.py + api/modules/system.py）

> 2026-09-23 新增（塞西尔拍板，PRD v2.13 / 待确认 #28 关闭）。本节是档案级读写的**唯一口径来源**，Day 3 R3（后端贯通）与 Day 4 R3（选择器 UI + 删除）均以此为准。

- **数据分界（PRD §1.6 L79/L80，⛔不得混淆）**：

| 进档案 `save/<档案>/` | 全局（`<data_dir>` 根 / `<data_dir>/db/`） |
|---|---|
| 模组知识库 `module-kb.db`、总控台 session、模组 NPC 信息包（人物卡+记忆点）、NPC session `npc/<名>.db`、战斗辅助配置 | API Key 与模型配置、全局规则知识库（只读随包）、预设人格库与二创角色库、设置项、`business.db` / `corpus-global.db` / `audio.db` |

- **当前档案 = 路由唯一依据**：一切档案级读写按 `config.active_profile` 路由。**单一读取入口 `require_active_profile()`**（`core/config.py`）：读 `active_profile`，为空 → 抛 `ProfileRequiredError` → HTTP **409 `PROFILE_REQUIRED`**（前端引导「创建/选择档案」）。⛔ **禁止各业务模块自行 `load_config().active_profile`**（多点读取必造成口径漂移）。
- **⛔ 不静默建档**：`active_profile` 为空时不得自动创建或使用「默认档案」（新建档案本就**不自动激活**，D2-R1 既有口径）。理由：静默建档会让用户数据落进其不知情的目录，违背 PRD §1.6 L81「档案文件夹对用户可见、可整体拷贝备份/迁移」。
- **库路径解析**：档案级库一律走 `db/paths.resolve_db_path(kind, profile=...)`——`module_kb` 必须给 profile、不得给 name；`npc_memory` 必须同时给 profile 与 name；三个全局库**拒收 profile/name 参数**（`_require_global_arguments` 抛 ValueError）。档案路径**只计算不建目录**（目录归 config 层，db 层不代管 `save/` 结构）。
- **删除（PRD 待确认 #28 定案，2026-09-23 塞西尔拍板）**：`DELETE /api/system/profiles/{name}`
  - 名字**大小写不敏感**匹配 → 删 **meta 里的规范名**目录（与 `set_active_profile` 同口径）；不存在 → **404 `PROFILE_NOT_FOUND`**；
  - **前端二次确认 = 要求输入档案名完全匹配**才解锁删除按钮（档案名 ≤50 字符，成本可接受；比勾选框更防误删）；
  - ⛔ **不做回收站**：档案含向量库可达数百 MB，回收站要引入清理策略与磁盘占用；且档案文件夹用户可见可拷贝（弹窗内明示「删除前可先手动拷贝备份」），符合 PRD L81「数据归用户」；
  - **删除保护**：该档案有**进行中的任务**（模组投喂/三轮解析等）→ **409 `PROFILE_BUSY`**，⛔不得删正在写的库；
  - **删除当前激活档案允许**：删除后 `active_profile` **置 null**（⛔不自动改指其他档案，避免「静默切团」），前端提示重新选择/创建；
  - 返回 `PublicAppConfig`（前端据此判断 `activeProfile` 是否被清空）。
- **前端选择器（Day 4 R3）**：位于 `AppTopBar` 左上角 = 档案列表 + 当前档案高亮 + 「创建新的模组档案」入口 + 切换 + 删除；**切换后档案级 store 全量失效重取**（session / 模组库 / NPC 列表一律重拉，⛔不得沿用上一档案缓存）；⛔全局数据（API Key / 设置项）**不随档案切换而变化**。

---

## 五、构建与分发

- **一键构建**（`scripts/build.ps1`）：`uv sync` → PyInstaller onedir → 产物复制到 `src-tauri/binaries/`（Windows target-triple 命名）→ `pnpm build` → `tauri build` → MSI/NSIS 安装包。
- **release 内容**：安装器（exe + Rust 壳 + 前端资产 + sidecar）+ `resources/`（GPL 语料、曲库、ASR 模型）+ AGPL-3.0 全文 + GPL-3.0 全文 + 来源声明。我方为 GPL 内容分发者，义务随 release 履行。
- **平台**：Windows 优先（WebView2，Win10/11 自带）；跨平台暂不承诺。
- **编码红线**：sidecar 启动环境强制 `PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`；Python 侧所有文件读写显式 `encoding="utf-8"`（语料源文件例外，为 gb18030）。

---

## 六、开发工作流（vibe coding 约定）

1. **引擎分工**：deepseek-flash = 脚手架/外围/小改动；kimi-k3 = 核心架构/复杂逻辑/重构（CC Switch 手动切换，由柴郡报告塞西尔后执行）。
2. **每次开发会话喂给 Codex 的材料**：本文档（全文）+ PRD 对应功能条目（按需节选）+ 写 RAG 时追加《帷幕-RAG技术方案.md》。⛔ 永不喂《帷幕-技术实现.md》《帷幕-产品方案.md》。
3. **语言规范技能兜底**：Codex 会话加载 python / typescript 语言规范技能作为代码质量基线。
4. **提交粒度**：一个功能点一个 commit，message 引用 PRD 功能编号（如 `feat(F-02-4): 模组文件投喂与向量化任务`）。

---

## 七、文档体系与喂给 Codex 的权限

| 文档 | 角色 | 喂 Codex？ |
|---|---|---|
| **本文档《帷幕v1.0技术架构》** | 架构/选型唯一权威 | ✅ 主文档，每次必给 |
| 《帷幕-第一期产品需求文档》（PRD v2.9+） | 需求/交互唯一口径 | ✅ 按需喂对应章节 |
| 《帷幕-RAG技术方案.md》 | RAG 模块实现蓝图 | ✅ 写 RAG 时喂 |
| 《帷幕-技术实现.md》 | 历史讨论存档（方案对比过程） | ⛔ 永不直接喂（柴郡复习业务背景用） |
| 《帷幕-产品方案.md》 | 产品视角叙事（给人看） | ⛔ |
| 《作品集索引.md》 | 求职作品集索引 | ⛔ |
