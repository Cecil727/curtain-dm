"""构建期模型获取工具。运行时代码禁止 import；默认 small，HF 缓存布局。

python backend/scripts/fetch_asr_model.py [--model-size small] [--dest resources/asr-models]
仅此脚本允许获取模型；完成输出逐件 ASSET 与总字节数。
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys

REQUIRED_FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")
MODEL_SIZES = ("tiny", "base", "small", "medium", "large-v2", "large-v3")
DEFAULT_DEST = Path(__file__).resolve().parents[2] / "resources/asr-models"


def ready_snapshot(dest: Path, model_size: str) -> Path | None:
    cache = dest / f"models--Systran--faster-whisper-{model_size}"
    ref = cache / "refs/main"
    if ref.is_file():
        revision = ref.read_text(encoding="utf-8").strip()
        candidates = [cache / "snapshots" / revision] if re.fullmatch(r"[0-9a-fA-F]{40}", revision) else []
    else:
        snapshots = cache / "snapshots"
        candidates = sorted(snapshots.iterdir(), reverse=True) if snapshots.is_dir() else []
    for path in candidates:
        if re.fullmatch(r"[0-9a-fA-F]{40}", path.name) and all(
            (path / name).is_file() and (path / name).stat().st_size > 0 for name in REQUIRED_FILES
        ):
            return path
    return None


def report(path: Path, *, skipped: bool) -> None:
    print(f"{'SKIP already present' if skipped else 'READY downloaded'} {path}")
    total = 0
    for name in REQUIRED_FILES:
        size = (path / name).stat().st_size
        total += size
        print(f"ASSET {name} bytes={size}")
    print(f"TOTAL assets={len(REQUIRED_FILES)} bytes={total}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-size", choices=MODEL_SIZES, default="small")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    args = parser.parse_args(argv)
    # 必须早于 huggingface_hub import；禁 Xet，防止镜像大文件下载永久卡死。
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    try:
        snapshot = ready_snapshot(args.dest, args.model_size)
        if snapshot is not None:
            report(snapshot, skipped=True)
            return 0
        from huggingface_hub import snapshot_download

        snapshot_download(
            repo_id=f"Systran/faster-whisper-{args.model_size}",
            cache_dir=str(args.dest), endpoint=os.environ["HF_ENDPOINT"],
            allow_patterns=list(REQUIRED_FILES),
        )
        snapshot = ready_snapshot(args.dest, args.model_size)
        if snapshot is None:
            raise RuntimeError("下载结果不完整")
        report(snapshot, skipped=False)
        return 0
    except Exception as exc:
        print(f"ERROR model fetch failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())