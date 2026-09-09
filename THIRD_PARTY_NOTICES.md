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
