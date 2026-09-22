"""不全书加工管线 CLI（排期 D3-R2；构建期跑批唯一入口，自然退出）。

用法（仓库根目录，venv python 直启）::

    backend\\.venv\\Scripts\\python.exe -m corpus.cli --source <语料目录> --out <产物目录>
        [--limit N] [--resume] [--stats] [--corpus-version X]

- ``--source``：语料根目录（目录直读，唯一入口；F-02-3 已删除，⛔ 无 zip 通道）；
- ``--out``：产物目录（开发期 = ``resources\\corpus-gpl\\``；经 CURTAIN_DATA_DIR
  staging 落 ``<out>/db/corpus-global.db``）；
- ``--limit N``：只处理排序后前 N 个文件（小样自测 / 断点续传分段模拟）；
- ``--resume``：续跑（产物库已有断点状态时必填，防误混跑；中断重跑自动跳过
  ``done`` 文件）；
- ``--stats``：只读打印既有产物的 corpus_meta 与各表计数后退出（进度可查询口径）；
- 退出码：0 成功 / 1 失败 / 2 需 --resume。

进度日志：跑批期间每 200 文件或每 30 秒至少一行（``corpus.pipeline`` 内实现）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import corpus  # noqa: F401  # sys.path bootstrap（插入 <仓库根>/backend）
from corpus.pipeline import ResumeRequiredError, print_stats, run_build


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m corpus.cli",
        description="《帷幕》不全书加工管线（release 构建期工具）："
        "目录直读 → 转码 → 清洗 → 导航分流 → 切块 → 向量化 → 建索引",
    )
    parser.add_argument("--source", required=True, help="语料根目录（只读）")
    parser.add_argument("--out", required=True, help="产物输出目录")
    parser.add_argument("--limit", type=int, default=None, help="只处理前 N 个文件")
    parser.add_argument("--resume", action="store_true", help="断点续跑")
    parser.add_argument("--stats", action="store_true", help="只读打印产物统计后退出")
    parser.add_argument(
        "--corpus-version", default=None, help="覆盖语料版本标识（默认确定性派生）"
    )
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    if args.stats:
        return print_stats(out_dir)
    if args.limit is not None and args.limit <= 0:
        print("--limit 必须是正整数", file=sys.stderr)
        return 1

    try:
        stats = run_build(
            Path(args.source),
            out_dir,
            limit=args.limit,
            resume=args.resume,
            corpus_version=args.corpus_version,
        )
    except ResumeRequiredError as exc:
        print(f"[中断] {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1

    print(
        f"[完成] 处理 {stats.processed}（断点跳过 {stats.resumed_skip}）："
        f"向量文档 {stats.vector_docs} / 导航页 {stats.nav_pages}"
        f" / 混合页 {stats.hybrid_pages} / 空壳 {len(stats.empty_pages)}"
        f" / 非文本 {stats.skipped_nontext} / 失败 {len(stats.failed_files)}；"
        f"chunks +{stats.chunk_total}；三表 alias={stats.alias_rows}"
        f" spell_meta={stats.spell_meta_rows} nav_edges={stats.nav_edge_rows}"
        f"（断链 {stats.nav_edges_broken}）；"
        f"解码 gb18030={stats.decode_gb18030} utf-8={stats.decode_utf8}"
        f" 失败={len(stats.decode_failures)}；"
        f"wall={stats.wall_seconds:.1f}s"
        f"（扫描 {stats.stage_scan:.1f} / 解析清洗 {stats.stage_decode_clean:.1f}"
        f" / 导航解析 {stats.stage_nav_parse:.1f} / 切块嵌入建索引 {stats.stage_ingest:.1f}"
        f" / 收尾 {stats.stage_finalize:.1f}）",
        flush=True,
    )
    if stats.decode_failures:
        print(f"[警告] 解码失败清单（{len(stats.decode_failures)}）：{stats.decode_failures}")
    if stats.failed_files:
        print(f"[警告] 处理失败清单（{len(stats.failed_files)}）：{stats.failed_files}")
    return 1 if stats.failed_files else 0


if __name__ == "__main__":
    sys.exit(main())
