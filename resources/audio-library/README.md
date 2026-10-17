# 预建曲库构建产物

此目录承载 F-05 本地音频检索资产：`db/audio.db`、`manifest.json`、`SOURCES.md`。
真实产物由 release 构建管线生成，git 仅保留本文档。源 xlsx 不复制入仓库，音频本体不分发。

在仓库根目录执行以下命令，使用已经预装构建期依赖的 backend venv：

```powershell
backend\.venv\Scripts\python.exe scripts\build_audio_library.py --source "C:\Users\shiyaolin\.openclaw\workspace\Curtain\预建曲库" --out resources\audio-library --version audio-v1
backend\.venv\Scripts\python.exe backend\scripts\audio_check.py --lib resources\audio-library --source "C:\Users\shiyaolin\.openclaw\workspace\Curtain\预建曲库"
backend\.venv\Scripts\python.exe scripts\build_audio_library.py --out resources\audio-library --stats
```

构建只读四份定稿 xlsx，按 11 列位置映射，强校验 237 张（战斗56/氛围71/环境音效30/情绪80）。
同版本同序号的 doc_id 稳定，重建从新 staging 入库后覆盖三件产物，不追加旧库。
来源摘要、卡数、模型与数据库字节数记录在 manifest；逐卡作者和跳转链接记录在 SOURCES。
免费完整播放验证、死链/VIP 巡检与人工复核属于发版流程，重建和验收脚本不联网验证链接。

验收要求 documents=chunks=237、源/manifest/db 三方一致、immutable 直读零副产物、
「Boss战」「阴森地牢」「克苏鲁」Top3 内容级命中，当前脚本为 23 个检查点。
发布前必须 checkpoint 后干净关闭，产物旁不得残留 `-wal`、`-shm`、`-journal`。

构建与验收脚本均为仓库级工具，不进入 exe。D8R1 不改运行时路径解析；
D8R2 接入 `paths.py` 的 audio 随包只读分支后再由产品面消费此库。
