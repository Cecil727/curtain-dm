# 第三方依赖署名（THIRD_PARTY_NOTICES）

> 活文档：每次引入新第三方依赖/借鉴第三方代码时更新本文件（架构文档红线 #2）。
> 主仓协议 AGPL-3.0；宽松协议（MIT/Apache/BSD）依赖可并入，保留下列署名。

## 计划中的核心依赖（Phase 0 选型定稿，未锁定版本，建仓装包时补全）

| 依赖 | 用途 | 许可证 |
|---|---|---|
| Tauri 2 | 桌面壳 | MIT / Apache-2.0 |
| React 19 | 前端框架 | MIT |
| Vite | 前端构建 | MIT |
| shadcn/ui | UI 组件（代码复制进仓库） | MIT |
| Tailwind CSS 4 | 样式 | MIT |
| Zustand | 状态管理 | MIT |
| React Router 7 | 路由 | MIT |
| FastAPI | 后端框架 | MIT |
| uvicorn | ASGI 服务器 | BSD-3 |
| Pydantic v2 | 数据校验 | MIT |
| uv | Python 工程管理 | MIT / Apache-2.0 |
| PyInstaller | 后端打包 | GPL-2.0 + 运行时例外（bootloader 例外条款，产物不受传染） |
| sqlite-vec | 向量检索 | Apache-2.0 / MIT |
| fastembed | Embedding 推理封装 | Apache-2.0 |
| ONNX Runtime | CPU 推理 | MIT |
| bge-small-zh（BAAI） | Embedding 模型 | MIT（模型权重） |
| faster-whisper | 本地 ASR | MIT |
| Whisper small 模型（OpenAI） | ASR 模型权重 | MIT |
| openapi-typescript | OpenAPI→TS 类型生成 | MIT |

## 借鉴的第三方代码/模板

| 来源 | 用途 | 许可证 | 义务 |
|---|---|---|---|
| （待填）dieharders/example-tauri-v2-python-server-sidecar | Tauri sidecar 打包模式参考 | Apache-2.0 | 保留版权声明 |

## 内容语料

| 内容 | 来源 | 许可证 | 义务 |
|---|---|---|---|
| 《5E不全书》加工语料 | DND5eChm（github.com/DND5eChm/DND5e_chm） | GPL-3.0 | 随附 GPL 全文 + 来源声明；文件级隔离于 resources/corpus-gpl/；我方为分发者 |
| 预建曲库卡片（237 张） | 自建元数据（曲目为 B 站等外部免费音源链接，不分发音频本体） | — | 卡片数据随 AGPL 主仓 |
| 传奇 NPC 卡包 v1.0（13 张 chara_card_v2 与配套肖像） | 中文 DND 社区二创角色卡；本项目生成并经用户确认的肖像 | 非威世智官方设定；原作角色及商标权利归相应权利人 | 保留卡内社区二创声明；资产校验记录见 `backend/app/core/presets/seed/manifest.json` |

## Day 1 R1 实装依赖（2026-09-13，Monorepo 初始化锁定版本）

> 以下为本次初始化实际安装的直连依赖（后端见 `backend/uv.lock`，前端见 `frontend/pnpm-lock.yaml`），许可证已逐一核对。

### 后端（uv / Python 3.12）

| 依赖 | 版本 | 许可证 |
|---|---|---|
| fastapi | 0.141.1 | MIT |
| uvicorn | 0.52.4 | BSD-3-Clause |
| pydantic | 2.13.5 | MIT |
| pydantic-core | 2.46.5 | MIT |
| starlette | 1.6.0 | BSD-3-Clause |
| anyio | 4.15.1 | MIT |
| click | 8.5.0 | BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| idna | 3.19 | BSD-3-Clause |
| typing-extensions | 4.16.0 | PSF-2.0（宽松，传递依赖） |
| typing-inspection | 0.4.4 | MIT |
| annotated-types | 0.8.0 | MIT |
| annotated-doc | 0.0.5 | MIT |

### 前端（pnpm / React 19 + Vite + Tailwind 4 + shadcn/ui）

| 依赖 | 版本 | 许可证 | 类型 |
|---|---|---|---|
| react / react-dom | 19.3.0 | MIT | dependencies |
| radix-ui | 1.6.7 | MIT | dependencies（shadcn 组件基座） |
| lucide-react | 1.45.0 | ISC | dependencies（图标） |
| class-variance-authority | 0.7.1 | Apache-2.0 | dependencies |
| cn | 0.3.0 | MIT | dependencies（shadcn v4 的 `cn` 工具包） |
| tw-animate-css | 1.4.0 | MIT | dependencies |
| shadcn | 4.21.0 | MIT | dependencies（CLI/主题 CSS，构建期用） |
| vite | 8.3.0 | MIT | devDependencies |
| @vitejs/plugin-react | 6.1.1 | MIT | devDependencies |
| tailwindcss / @tailwindcss/vite | 4.3.3 | MIT | devDependencies |
| typescript | 5.9.3 | Apache-2.0 | devDependencies |
| oxlint | 1.82.0 | MIT | devDependencies（模板自带 lint） |
| @types/node / @types/react / @types/react-dom | 24.13.4 / 19.3.0 / 19.3.0 | MIT | devDependencies |

### 传递依赖许可证说明（`pnpm-lock.yaml` 全量扫描）

绝大多数传递依赖为 MIT / ISC / Apache-2.0 / BSD-2-Clause / BSD-3-Clause。以下非上述四类的**传递依赖**（均非我方代码、仅构建期或运行时工具链）已单独记录：

| 依赖 | 许可证 | 说明 |
|---|---|---|
| lightningcss / lightningcss-win32-x64-msvc | MPL-2.0 | Tailwind 4 的 CSS 转换器（文件级 copyleft，仅约束该库自身文件，不传染本项目代码） |
| caniuse-lite | CC-BY-4.0 | 浏览器兼容数据（browserslist 数据文件） |
| isexe / minimatch | BlueOak-1.0.0 | 宽松许可 |
| tslib | 0BSD | 宽松许可 |
| argparse | Python-2.0 | 宽松许可 |

> 已主动移除 `@fontsource-variable/geist`（OFL-1.1，不在本仓红线允许清单内），改用系统字体栈（见 `frontend/src/index.css`）。

## Day 2 R4 新增依赖（2026-09-18，db 访问层）

| 依赖 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| sqlite-vec | 0.1.9 | MIT / Apache-2.0 | SQLite 向量检索扩展；一库一文件承载全局不全书库、模组知识库、NPC 记忆点库与曲库向量 |

> 分发包形态：`sqlite_vec-0.1.9-py3-none-win_amd64.whl`，包内携带 `vec0.dll`；
> 已实机验证 `vec_version()` 返回 `v0.1.9`。PyInstaller onedir 通过
> `collect_dynamic_libs("sqlite_vec")` 收集动态库。

## Day 3 R1 新增依赖（2026-09-19，RAG 基础管线）

| 依赖 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| fastembed | 0.8.0 | Apache-2.0 | bge-small-zh-v1.5 本地向量化（ONNX Runtime，纯 CPU）；core/rag/ 嵌入唯一入口 |
| jieba | 0.42.1 | MIT | 中文分词；FTS5 入库与查询的预分词处理（db 层公共面） |
| onnxruntime | 1.30.0 | MIT | fastembed 的 ONNX 推理运行时（传递依赖，cp312 win_amd64 wheel） |

> 嵌入模型 `bge-small-zh-v1.5`（BAAI，MIT 模型权重）：经 fastembed 首次运行下载，
> 模型文件**不随包收集**（随包方案 Day 9/10 打包时定，见 `backend/curtain-backend.spec` 注记）。
>
> 传递依赖（均为宽松许可，已逐一核对）：numpy 2.5.3（BSD-3/MIT 等）、tokenizers 0.23.2
> （Apache-2.0）、huggingface-hub 1.32.0（Apache-2.0）、pillow 12.3.0（MIT-CMU）、
> requests 2.34.2（Apache-2.0）、loguru 0.7.3（MIT）、mmh3 5.3.0（MIT）、
> py-rust-stemmers 0.1.8（MIT/BSD-3-Clause）、protobuf 7.36.2（BSD-3-Clause）、
> pyyaml 6.0.3（MIT）、fsspec 2026.9.0（BSD-3-Clause）、filelock 4.0.1（MIT）、
> tqdm 4.70.1（MPL-2.0 AND MIT）、urllib3 2.8.0（MIT）、charset-normalizer 3.5.1（MIT）、
> flatbuffers 25.12.19（Apache-2.0）、hf-xet 1.6.0（Apache-2.0）、
> win32-setctime 1.2.0（MIT）、colorama 0.4.6（BSD-3-Clause）。
> Windows 平台全部有 cp312/abi3 win_amd64 wheel 或纯 Python 包，无源码编译。

## Day 3 R2 新增依赖（2026-09-22，不全书加工管线 corpus/）

| 依赖 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| beautifulsoup4 | 4.15.0 | MIT | HTML 清洗与导航页结构化解析；**构建期专用**（仅 corpus/ 管线用，⛔不进运行时/exe，pyproject 构建期依赖组 `build`） |
| lxml | 6.1.3 | BSD-3-Clause | bs4 的 HTML 解析器后端；**构建期专用**（同上） |

> 分发包形态：`beautifulsoup4-4.15.0-py3-none-any.whl`（纯 Python）；
> `lxml-6.1.3-cp312-cp312-win_amd64.whl`（预编译 wheel，无源码编译）。
> 传递依赖：soupsieve 2.9.2（MIT，bs4 选择器支持，纯 Python wheel）。
> 三者均为宽松许可、仅被仓库顶层 `corpus/`（release 构建期私有工具，⛔不进 exe、
> ⛔不被 backend/app 运行时 import）引用；运行时正式依赖零新增。

## Day 3 R3 新增依赖（2026-09-25，模组投喂解析管线 core/ingest/）

| 依赖 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| pypdf | 6.19.0 | BSD-3-Clause | pdf 文本层逐页提取（无文本层 = 空壳显式计数，不做 OCR）；运行时正式依赖 |
| python-docx | 1.2.0 | MIT | docx 段落 + 表格文本提取（Heading 样式 → title_path 层级映射）；运行时正式依赖 |
| lxml | 6.1.3 | BSD-3-Clause | python-docx 的 XML 后端（传递依赖）；⚠️ 经本轮**由构建期专用升入运行时**（Day 3 R2 条目仍为构建期用途，本条为运行时申报） |

> 分发包形态：`pypdf-6.19.0-py3-none-any.whl`（纯 Python）、
> `python_docx-1.2.0-py3-none-any.whl`（纯 Python）、
> `lxml-6.1.3-cp312-cp312-win_amd64.whl`（预编译 wheel，无源码编译）。
> 传递依赖：typing_extensions 4.16.0（PSF-2.0，pypdf 需要，已在 Day 1 R1 登记）。
> 三者均为宽松许可；txt 解析 = 内置 open + 解码链，零依赖。本轮依赖预算 = 2 个
> 运行时正式依赖（pypdf + python-docx），其余零新增。

## Day 8 R1 新增构建期依赖（2026-10-17，曲库打标向量化）

| 依赖 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| openpyxl | 3.1.5 | MIT | 四份曲库 xlsx 只读解析及合成测试 fixture；构建期依赖组 `build`，不进入运行时或 exe |
| et-xmlfile | 2.0.0 | MIT | openpyxl 的传递依赖，合成 xlsx 测试写入使用；同属构建期依赖 |

> 两者均为纯 Python wheel，保留上游 MIT 版权及许可声明；依赖已由监督方预装并随
> chore `f92bba2` 锁定，本轮未安装依赖、未改 pyproject/lock，运行时正式依赖零新增。

## Day 9 R1 ASR 依赖与模型（2026-10-21）

以下版本由监督方 chore `dc90414` / `24ffd74` 预装锁定。本轮未变更依赖。
许可证已核对本机安装包 metadata；faster-whisper/PyAV 同时核对包内 LICENSE。

| 依赖或模型 | 版本 | 许可证 | 来源与用途 |
|---|---|---|---|
| faster-whisper | 1.2.1 | MIT，Copyright (c) 2023 SYSTRAN | https://github.com/SYSTRAN/faster-whisper ，本地 ASR 封装 |
| ctranslate2 | 4.8.3 | MIT | https://github.com/OpenNMT/CTranslate2 ，CPU int8 推理 |
| av（PyAV） | 13.1.0 | BSD-3-Clause，Copyright retained by original committers | https://github.com/PyAV-Org/PyAV ，音频解码；直接约束 av<14 |
| tokenizers | 0.23.2 | Apache-2.0 | https://github.com/huggingface/tokenizers ，分词运行时 |
| Systran/faster-whisper-small | small，snapshot 536b0662742c02347bc0e980a01041f333bce120 | MIT（原始 Whisper 权重 Copyright (c) 2022 OpenAI） | https://huggingface.co/Systran/faster-whisper-small ，随包资源，不进入 exe |

模型的 MIT 全文见 `resources/asr-models/README.md`；运行时零下载。
发布包须保留上述依赖的上游版权和许可全文；tokenizers 按 Apache-2.0 保留适用的
NOTICE。PyAV wheel 携带的 FFmpeg 动态库是独立第三方二进制，打包轮需随实际
wheel 一并收集其适用许可及来源信息，不能仅以 Python 包的 BSD 许可替代。
