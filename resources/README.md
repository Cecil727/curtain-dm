# resources/ — 随 release 分发的数据目录（不进 exe、不进 git 大文件）

```
corpus-gpl/     # 加工后的《5E不全书》语料（GPL-3.0 隔离区）
                # 必须随附：GPL-3.0 许可证全文 + 来源声明（DND5eChm）
                # 由 backend/app/corpus/ 管线产出，release 打包时放入；git 不追踪内容
audio-library/  # 预建曲库 237 张卡片（战斗56/氛围71/环境音效30/情绪80）
                # 卡片=元数据+外部音源链接，不分发音频本体
                # 源数据：workspace\Curtain\预建曲库\（塞西尔侧权威），开发期导入打标向量化
asr-models/     # faster-whisper small 模型（CTranslate2 格式）
                # release 打包时放入；git 不追踪
```

⚠️ 本目录大体积内容一律走 release 管线（构建时注入），git 仓库只保留 README 与 .gitkeep。
