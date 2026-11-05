# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：《帷幕》后端 sidecar（**onedir** 模式）。

⛔ 禁止 onefile（架构文档 §一 红线 / §五 构建与分发）：
   onnxruntime、sqlite-vec、faster-whisper 模型等大件在 onefile 下每次启动都要解压到临时目录，
   启动慢、易被 Windows Defender 误伤；必须用 onedir。

产物命名约定（Tauri externalBin 要求，target-triple 后缀不可省）：
   PyInstaller 产出：backend/dist/curtain-backend/curtain-backend.exe
   复制进 Tauri：   src-tauri/binaries/curtain-backend-x86_64-pc-windows-msvc.exe
   Tauri 打包时复制到主程序同目录并去掉后缀 → 运行时为 curtain-backend.exe（见 src-tauri/src/sidecar.rs）

⚠️ 完整构建链路（uv sync → pyinstaller → 按 target-triple 复制 → pnpm build → tauri build）
   在 **Day 10 R1 收口**；本轮（R2）只保证 spec 语法有效、结构与 hiddenimports 清单正确。

构建命令（Day 10 起由 scripts/build.ps1 调用）：
   cd backend
   uv run --with pyinstaller pyinstaller --noconfirm --clean curtain-backend.spec
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

# ---------------------------------------------------------------------------
# hiddenimports：uvicorn / fastapi / starlette / pydantic 大量模块是动态导入的，
# PyInstaller 静态分析抓不到；这里显式列全，避免打包后运行时报 ModuleNotFoundError。
# ---------------------------------------------------------------------------
HIDDEN_IMPORTS = [
    # uvicorn：loop / http / websocket / lifespan 四类实现均为字符串动态加载
    "uvicorn",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # Web 框架与数据校验
    "fastapi",
    "starlette",
    "pydantic",
    "pydantic_core",
    "anyio",
    "h11",
    "sniffio",
    "click",
    # 本应用包（后续 api/modules 下的 router 由 collect_submodules 自动收集）
    "app",
    "app.main",
]
HIDDEN_IMPORTS += collect_submodules("app")

# sqlite-vec 以包数据携带平台动态库（Windows = vec0.dll）；onedir 必须显式收集，
# 否则打包产物在 conn.load_extension(...) 时会找不到扩展文件（D2-R4 登记）。
SQLITE_VEC_BINARIES = collect_dynamic_libs("sqlite_vec")

# prompt 模板（``backend/app/templates/*.md``，D4R1）必须随包收集：运行时由
# ``app/core/console/prompts.py`` 经 ``sys._MEIPASS/app/templates`` 读取（参照 sqlite-vec 先例）。
# onedir 实测归 D9/D10 打包轮。
# noqa: F821 - PyInstaller 运行 spec 时注入 SPECPATH
_SPEC_DIR = Path(SPECPATH)  # noqa: F821
# Silero VAD 的 ONNX 是 faster-whisper 包数据；运行时离线门控必须随 sidecar 收集。
ASR_VAD_DATA = collect_data_files("faster_whisper", includes=["assets/*.onnx"])
PROMPT_TEMPLATE_DATA = [(str(_SPEC_DIR / "app" / "templates"), "app/templates")]
PRESET_SEED_DATA = [(str(_SPEC_DIR / "app" / "core" / "presets" / "seed"), "app/core/presets/seed")]

# TODO(D9/D10 打包轮): fastembed（D3-R1 引入）的 bge-small-zh-v1.5 模型文件
# （~180MB ONNX，首次运行时下载到 FASTEMBED_CACHE_PATH）**不随包收集**；
# 随包分发方案（resources/ 外置 or 首次启动下载）在 Day 9/10 打包时定。
# onnxruntime 的动态库由 PyInstaller 自动 hook 收集，onedir 实测留 D9。

# 明确排除的包：⛔ PyTorch / sentence-transformers（架构文档 §一 技术栈：向量化只用 fastembed + ONNX）
EXCLUDES = [
    "torch",
    "torchvision",
    "sentence_transformers",
    "transformers",
    "matplotlib",
    "tkinter",
    "IPython",
    "pytest",
]

# ⛔ 仓库顶层 corpus/（不全书加工管线，D3-R2）**不收集、不进 exe**：它是 release
# 构建期私有工具，backend/app 运行时零 import corpus（红线），本 spec 唯一入口
# sidecar_entry.py 的依赖闭包天然不含它；Phase 3 公开仓库时该目录整目录移出/排除。

a = Analysis(  # noqa: F821 - PyInstaller 运行 spec 时注入 Analysis/PYZ/EXE/COLLECT
    ["sidecar_entry.py"],
    pathex=[],
    binaries=SQLITE_VEC_BINARIES,
    # 大件资源（GPL 语料 / 曲库 / ASR 模型）不进 exe：随 release 放在 resources/，见架构文档 §五
    datas=PROMPT_TEMPLATE_DATA + ASR_VAD_DATA + PRESET_SEED_DATA,
    hiddenimports=HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="curtain-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # 保留控制台：Rust 壳需要 stdout/stderr 才能落日志
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="curtain-backend",
)
