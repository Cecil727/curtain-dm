# 随包 ASR 模型

运行时使用 `Systran/faster-whisper-small`（faster-whisper 1.2.1 / CTranslate2 CPU int8）。
模型随安装包放在本目录，模型权重不提交 Git、不进入 exe。

目录采用 Hugging Face 缓存布局：

```text
asr-models/
  models--Systran--faster-whisper-small/
    refs/main
    snapshots/<revision>/
      model.bin
      config.json
      tokenizer.json
      vocabulary.txt
```

运行时唯一资源根入口是 `app.core.config.resolve_resources_root()`，可通过
`CURTAIN_RESOURCES_DIR=<安装目录>/resources` 注入。引擎只读取本地 snapshot，
`local_files_only=True`；资源缺失或不完整返回 `ASR_MODEL_NOT_FOUND`，读权限或加载
失败返回 `ASR_MODEL_UNAVAILABLE`，不会创建目录、联网或下载。

构建期/安装期获取命令（在仓库根执行）：

```powershell
backend\.venv\Scripts\python.exe backend/scripts/fetch_asr_model.py
backend\.venv\Scripts\python.exe backend/scripts/fetch_asr_model.py --model-size small --dest resources/asr-models
```

默认 `--model-size small`，`--dest <仓库根>/resources/asr-models`。
脚本默认 `HF_ENDPOINT=https://hf-mirror.com`（环境变量可覆写），并在导入 HF 客户端前
强制 `HF_HUB_DISABLE_XET=1`，避免镜像不支持 Xet 导致大文件挂起。
已有四件非空模型资产时跳过并 exit 0；下载失败 exit 1，不自动重试。
完成或跳过均打印 `ASSET <文件名> bytes=<大小>` 和 `TOTAL`。
其它 model-size 仅供构建工具显式使用，当前产品运行时固定 small。

模型来源：https://huggingface.co/Systran/faster-whisper-small
原始 Whisper 权重：https://github.com/openai/whisper
转换模型与原始 Whisper 权重采用 MIT License；版权归 OpenAI，转换工具归 SYSTRAN。
分发时保留版权及 MIT 全文，依赖署名见仓库 `THIRD_PARTY_NOTICES.md`。

## MIT License（Whisper 模型）

Copyright (c) 2022 OpenAI

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.