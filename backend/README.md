# backend/ — Python 后端（FastAPI sidecar）

Python 3.12 · FastAPI · uvicorn · uv/pyproject.toml（禁 poetry/pip 裸装）· 绑定 `127.0.0.1:8756`（仅回环）。

## 结构约定（脚手架生成时遵循）

```
app/
├─ main.py            # FastAPI 组装 + 模块 router 聚合注册 + /health
├─ api/modules/       # 六大模块 router（插件式注册）
│  ├─ console.py      # AI 总控台（F-01）
│  ├─ dict.py         # 资源字典（F-02 查询侧）
│  ├─ npc.py          # NPC 控制台（F-03）
│  ├─ combat.py       # 战斗辅助（F-04）
│  ├─ audio.py        # 音频检索（F-05）
│  └─ repo.py         # 仓库管理：知识库版本/预设NPC库/API配置（F-01-4、7.3）
├─ core/
│  ├─ llm/            # LLMClient 适配层：外部模型 API 唯一出口（SSE 流式/重试/Key 探活）
│  ├─ rag/            # fastembed(bge-small-zh, ONNX) + sqlite-vec；一库一文件物理隔离
│  ├─ asr/            # faster-whisper 封装；麦克风全局单开锁
│  ├─ tasks.py        # 统一长任务模型（创建/进度 SSE/取消）
│  └─ config.py       # 用户配置 + API Key 持久化（落用户数据目录）
├─ corpus/            # 不全书加工管线：解压→转码(gb18030)→清洗→切块→向量化→建索引
├─ templates/         # prompt 模板（按模块分文件，与代码逻辑分离）
└─ db/                # sqlite 业务库 + sqlite-vec 向量库访问层
curtain-backend.spec  # PyInstaller onedir（禁 onefile）
```

## 红线
- 新增功能 = 模块文件内加端点或新增模块文件 + main.py 一行注册；**禁止改 core/ 适配单模块需求**
- 模块间不互相 import 内部实现，公共逻辑下沉 core/
- 所有文件 IO 显式 `encoding="utf-8"`（语料源文件例外为 gb18030）
- 联网行为仅音频次级兜底一处（用户主动触发）
