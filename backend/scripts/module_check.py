"""
D3-R3 模组投喂向量化线验收自检（排期 R3 验收资产，拍板 #10；⛔ 不起服务、自然退出）。

用法::

    backend\\.venv\\Scripts\\python.exe backend/scripts/module_check.py
    backend\\.venv\\Scripts\\python.exe backend/scripts/module_check.py ^
        --source <模组目录或文件> [--source ...] [--module-name 名] [--query 词 ...]

断言链（逐条打印 PASS / FAIL，任一失败 exit 1）：

① 投喂统计总账对齐：``ingested + skipped + 各类失败/拒绝 == 输入文件总数``；
② 检索模组独有词 Top-3 命中（打印 title_path + score + ≤100 字摘要）；
③ 两档案隔离：A/B 投喂不同源，各自检索命中自己、互查 top-k 内**无对方标记**；
④ 幂等重投：同批再投 → ``ingested=0``、``skipped == 首轮 ingested``；
⑤ ``documents.meta`` 含 ``module_id``（与 ``module_id_for(档案, 模组名)`` 一致）。

数据目录：``--staging``（默认 ``.cache/module-check-data``，每次运行先清空重建），
经 ``CURTAIN_DATA_DIR`` 注入；⛔ 不进 git、⛔ 不碰 ``backend/.userdata/``。

无 ``--source`` 时自动生成合成 mini 模组（txt 三编码 + docx + pdf + png 拒绝件 +
解码失败件 + 损坏 docx，全合成、⛔ 真实模组正文不进本脚本与测试）。合成 fixture
生成器同时供 ``backend/tests`` 复用（保持单一出处）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _BACKEND_DIR.parent
sys.path.insert(0, str(_BACKEND_DIR))

# ---------------------------------------------------------------------------
# 合成 fixture 生成器（tests 复用；全合成文本，⛔ 不搬真实模组）
# ---------------------------------------------------------------------------

#: 双解码均失败的字节序列（0xFF 在 utf-8 与 gb18030 中均非法）
GARBAGE_BYTES: bytes = b"\xff\xfe\xfd\xfc\xfb\xfa" * 8

#: 最小合法 PNG 文件头（非文本件，用于扩展名白名单拒绝计数）
PNG_BYTES: bytes = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c626001000000ffff030000060005"
    "57bfabd40000000049454e44ae426082"
)


def build_minimal_pdf(lines: list[str], *, right_column: list[str] | None = None) -> bytes:
    """手写最小 PDF（单页、Helvetica 文本层；xref 偏移实算，pypdf 可解析）。

    ⚠️ Type1/WinAnsi 仅支持 ASCII 可见文本：中文断言词放 txt/docx fixture，
    pdf fixture 用 ASCII 独有词（申报口径，见本轮总结 §3）。
    """
    for line in [*lines, *(right_column or [])]:
        line.encode("latin-1")  # 提前暴露不可编码字符（编程错误，⛔ 不静默替换）

    def _esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream_lines = []
    for x, column in ((72, lines), (322, right_column or [])):
        if not column:
            continue
        stream_lines.extend(["BT", "/F1 12 Tf", "14 TL", f"{x} 720 Td"])
        for index, line in enumerate(column):
            if index:
                stream_lines.append("T*")
            stream_lines.append(f"({_esc(line)}) Tj")
        stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("latin-1")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_pos = len(output)
    output += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    output += b"0000000000 65535 f \n"
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n".encode("ascii")
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    ).encode("ascii")
    return bytes(output)


def write_synthetic_docx(path: Path, *, zh_marker: str) -> None:
    """生成 mini docx（Heading 1/2 + 段落 + 表格；独有词 = ``zh_marker`` 系列）。"""
    import docx

    document = docx.Document()
    document.add_heading(f"第一章 {zh_marker}龙之影", level=1)
    document.add_paragraph(
        f"旅人们在暮色里抵达{zh_marker}龙的领地。传说{zh_marker}龙王蛰伏于断塔之下，"
        f"任何举火靠近的人都会听见鳞甲刮过石壁的声响。"
    )
    document.add_heading(f"{zh_marker}龙巢穴", level=2)
    document.add_paragraph(f"巢穴深处堆着被{zh_marker}龙焰烧熔的金币，踩上去会发出脆响。")
    table = document.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = f"{zh_marker}雏龙"
    table.rows[0].cells[1].text = "AC16 HP42"
    table.rows[1].cells[0].text = f"{zh_marker}龙卫"
    table.rows[1].cells[1].text = "AC18 HP95"
    document.save(str(path))


def write_synthetic_module(root: Path, *, zh_marker: str, ascii_marker: str) -> Path:
    """在 ``root`` 下生成一整套合成 mini 模组（8 个输入件），返回目录路径。

    构成（总账断言的口径来源）：

    - 可入库 5 件：``intro_utf8.txt``（utf-8 无 BOM）/ ``boss_bom.txt``（UTF-8 BOM）/
      ``monsters_gbk.txt``（gb18030）/ ``chapter.docx`` / ``handout.pdf``；
    - 拒绝 1 件：``cover.png``（扩展名白名单外）；
    - 解码失败 1 件：``garbage.txt``（utf-8 与 gb18030 均不可解）；
    - 解析失败 1 件：``broken.docx``（非 zip 的伪 docx）。
    """
    root.mkdir(parents=True, exist_ok=True)
    (root / "intro_utf8.txt").write_text(
        f"{zh_marker}龙裔的村庄依山而建，村口立着一块刻满{zh_marker}龙鳞纹的石碑。\n"
        f"每逢满月，村民们会把鲜奶与铁钉摆上祭台，祈求{zh_marker}龙王不要苏醒。\n",
        encoding="utf-8",
    )
    (root / "boss_bom.txt").write_bytes(
        b"\xef\xbb\xbf"
        + (
            f"{zh_marker}龙王：超大型龙类，AC20，HP312。喷吐武器为六十尺锥形寒雾，\n"
            f"区域内生物须通过 DC19 体质豁免，失败受 12d8 寒冷伤害。\n"
        ).encode("utf-8")
    )
    (root / "monsters_gbk.txt").write_bytes(
        (
            f"{zh_marker}雏龙：中型龙类，AC16，HP42。惯用俯冲突袭，\n"
            f"咬击命中后目标须通过 DC13 力量豁免否则倒地。\n"
        ).encode("gb18030")
    )
    write_synthetic_docx(root / "chapter.docx", zh_marker=zh_marker)
    (root / "handout.pdf").write_bytes(
        build_minimal_pdf(
            [
                f"{ascii_marker} RITE OF THE ROOST",
                f"The {ascii_marker} wyrmling matriarch slumbers below the broken tower.",
                "Handout for the table: bring cold iron and fresh milk.",
            ]
        )
    )
    (root / "cover.png").write_bytes(PNG_BYTES)
    (root / "garbage.txt").write_bytes(GARBAGE_BYTES)
    (root / "broken.docx").write_bytes("这不是 zip，是损坏的伪 docx。".encode("utf-8"))
    return root


def write_prepare_eval_sample(root: Path) -> Path:
    """固定备团验收样本；真值与供投喂的文件分目录保存。"""
    import docx

    root.mkdir(parents=True, exist_ok=False)
    sources = root / "模组原件"
    sources.mkdir()
    intro = "雾港北门的灯每天在日落时点亮，往返商队按旧例从北桥通行。"
    appendix = "附录：暮钟伯爵维兰（Veylan）藏起了红印戒。守卫只知道北门点灯，无从得知红印戒的位置。"
    (sources / "01-风灯村主卷.txt").write_text(
        "\n\n".join(["第一章 赴约", *(f"第 {i:04d} 段。{intro}" for i in range(1, 2801)), appendix]),
        encoding="utf-8",
    )
    (sources / "02-双栏线索.pdf").write_bytes(build_minimal_pdf(
        ["North Gate", "The guard lights the lamp at sunset."],
        right_column=["The Red Seal", "Veylan hides the seal below the bridge."],
    ))
    document = docx.Document()
    document.add_paragraph().add_run("出场人物").bold = True
    document.add_paragraph("维兰又名暮钟伯爵。守卫伊芙（Eve）负责点亮北门的灯。")
    document.save(str(sources / "03-人物小传.docx"))
    truth = {
        "expectedNpcAliases": {"维兰": ["暮钟伯爵", "Veylan"], "伊芙": ["Eve"]},
        "appendixEvidence": {"file": "01-风灯村主卷.txt", "quote": appendix},
        "publicEvidence": {"file": "02-双栏线索.pdf", "page": 1, "quote": "The guard lights the lamp at sunset."},
        "forbiddenNpcKnowledge": {"伊芙": ["红印戒藏在北桥下"]},
    }
    (root / "验收真值.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return sources


#: 合成模组的总账预期（断言①对照；8 = 5 入库 + 1 拒绝 + 1 解码失败 + 1 解析失败）
SYNTHETIC_TOTAL: int = 8
SYNTHETIC_INGESTED: int = 5

# ---------------------------------------------------------------------------
# 验收主流程
# ---------------------------------------------------------------------------

_PROFILE_A = "自检档案甲"
_PROFILE_B = "自检档案乙"
_MODULE_A = "合成模组甲"
_MODULE_B = "合成模组乙"


def _failures_note(failures: list[str], label: str, detail: str) -> None:
    failures.append(f"{label}：{detail}")
    print(f"  FAIL {label} → {detail}")


def _pass(label: str, detail: str) -> None:
    print(f"  PASS {label} → {detail}")


async def _run_ingest_task(
    manager, sources: list[str], module_name: str
) -> tuple[list, dict]:
    """经任务模型跑一轮投喂（创建 → 收全事件），返回 (事件列表, done 的 result 载荷)。"""
    from app.core import tasks as tasks_core

    snapshot = manager.create(
        "module_ingest", {"filePaths": sources, "moduleName": module_name}
    )
    events = [event async for event in manager.stream_events(snapshot.task_id)]
    done = next((event for event in events if event.event == "done"), None)
    if done is None:
        raise RuntimeError("任务未产出 done 终局事件")
    if done.data.get("finishReason") != "stop":
        raise RuntimeError(f"任务终局异常：{done.data}")
    result = done.data.get("result")
    if not isinstance(result, dict):
        raise RuntimeError("done 事件缺少 result 载荷")
    return events, result


def _check_progress_monotonic(events, failures: list[str], label: str) -> None:
    percents = [
        int(event.data["percent"]) for event in events if event.event == "progress"
    ]
    if percents and all(b >= a for a, b in zip(percents, percents[1:])):
        _pass(f"{label} 进度单调", f"percent 序列 {percents}")
    else:
        _failures_note(failures, f"{label} 进度单调", f"percent 序列 {percents}")


def main() -> int:
    parser = argparse.ArgumentParser(description="D3-R3 模组投喂向量化线验收自检")
    parser.add_argument(
        "--source",
        action="append",
        default=None,
        help="真实模组目录或文件（可多次；缺省 = 合成 mini 模组）",
    )
    parser.add_argument("--module-name", default=None, help="A 侧模组名（缺省自动）")
    parser.add_argument("--write-prepare-eval-sample", type=Path,
                        help="在新目录生成固定备团验收样本及真值后退出")
    parser.add_argument(
        "--query",
        action="append",
        default=None,
        help="真实源的独有检索词（可多次；仅 --source 模式需要）",
    )
    parser.add_argument(
        "--staging",
        default=str(_REPO_ROOT / ".cache" / "module-check-data"),
        help="staging 数据目录（每次运行先清空重建）",
    )
    args = parser.parse_args()

    if args.write_prepare_eval_sample is not None:
        print(write_prepare_eval_sample(args.write_prepare_eval_sample.resolve()))
        return 0

    staging = Path(args.staging).resolve()
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    os.environ["CURTAIN_DATA_DIR"] = str(staging)

    from app.core import config as config_core
    from app.core import ingest as ingest_core
    from app.core import tasks as tasks_core
    from app.core.rag.retrieval import search
    from app.core.rag.store import DOCS_TABLE
    from app.db import DB_KIND_MODULE_KB, db_connect
    from app.db.migrations import initialize_business_db

    initialize_business_db()  # 任务终局快照审计表（app.main 启动 lifespan 的同款幂等迁移）

    failures: list[str] = []
    fixtures = staging / "_fixtures"
    synthetic = args.source is None

    # ---- 源准备 ------------------------------------------------------------
    if synthetic:
        source_a = str(write_synthetic_module(fixtures / "module-a", zh_marker="苍银", ascii_marker="AZUREWING"))
        module_a = _MODULE_A
        queries_a = ["苍银龙王", "苍银雏龙", "AZUREWING"]
        marker_a, marker_b = "苍银", "赤铜"
    else:
        source_a_list = [str(Path(item).resolve()) for item in args.source]
        module_a = args.module_name or "实跑模组"
        queries_a = list(args.query or [])
        marker_a = ""  # 真实模式隔离断言用 B 侧标记单向检查
        marker_b = "赤铜"
    source_b = str(write_synthetic_module(fixtures / "module-b", zh_marker="赤铜", ascii_marker="CRIMSONWING"))

    config_core.create_profile(_PROFILE_A)
    config_core.create_profile(_PROFILE_B)

    manager = tasks_core.TaskManager()

    # ---- A 侧投喂（档案甲，经任务模型） --------------------------------------
    print(f"\n[投喂 A] 档案={_PROFILE_A} 模组={module_a} 源={'合成' if synthetic else '实跑'}")
    config_core.set_active_profile(_PROFILE_A)
    sources_a = [source_a] if synthetic else source_a_list
    events_a, result_a = asyncio.run(_run_ingest_task(manager, sources_a, module_a))
    print(
        "  统计：total={total} ingested={ingested} skipped={skipped} "
        "failedTotal={failedTotal} chunkTotal={chunkTotal} wall={wallSeconds}s".format(**result_a)
    )
    _check_progress_monotonic(events_a, failures, "A")

    # ① 总账对齐
    category_sum = result_a["ingested"] + result_a["skipped"] + result_a["failedTotal"]
    if category_sum == result_a["total"]:
        _pass("①总账对齐", f"{category_sum} == total {result_a['total']}")
    else:
        _failures_note(failures, "①总账对齐", f"{category_sum} != total {result_a['total']}")
    if synthetic:
        ok = (
            result_a["total"] == SYNTHETIC_TOTAL
            and result_a["ingested"] == SYNTHETIC_INGESTED
            and result_a["failedTotal"] == SYNTHETIC_TOTAL - SYNTHETIC_INGESTED
        )
        if ok:
            _pass("①合成计数", f"total={SYNTHETIC_TOTAL} ingested={SYNTHETIC_INGESTED} failed=3")
        else:
            _failures_note(failures, "①合成计数", json.dumps(result_a["failed"], ensure_ascii=False))

    # ② 独有词检索 Top-3
    if not queries_a:
        print("  SKIP ②独有词检索（--source 模式需 --query 提供独有词）")
    for query in queries_a:
        hits = search(query, db_kind=DB_KIND_MODULE_KB, profile=_PROFILE_A, top_k=3)
        found = any(query in hit.content or query in (hit.title_path or "") for hit in hits)
        if found:
            top = hits[0]
            excerpt = top.content.replace("\n", " ")[:100]
            _pass(f"②检索「{query}」", f"top1 score={top.score:.4f} title={top.title_path} 摘={excerpt}")
        else:
            _failures_note(failures, f"②检索「{query}」", f"Top-3 未命中（hits={len(hits)}）")

    # ---- B 侧投喂（档案乙，合成模组乙） --------------------------------------
    print(f"\n[投喂 B] 档案={_PROFILE_B} 模组={_MODULE_B}（合成）")
    config_core.set_active_profile(_PROFILE_B)
    events_b, result_b = asyncio.run(_run_ingest_task(manager, [source_b], _MODULE_B))
    print(f"  统计：ingested={result_b['ingested']} failedTotal={result_b['failedTotal']}")
    _check_progress_monotonic(events_b, failures, "B")

    # ③ 两档案隔离（互查 top-k 内无对方标记）
    print("\n[隔离] 两档案互查")
    isolation_cases = []
    if synthetic:
        isolation_cases.append(("苍银龙王", _PROFILE_B, marker_a))
    isolation_cases.append(("赤铜龙王", _PROFILE_A, marker_b))
    for query, profile, foreign_marker in isolation_cases:
        hits = search(query, db_kind=DB_KIND_MODULE_KB, profile=profile, top_k=5)
        leaked = [
            hit for hit in hits
            if foreign_marker in hit.content or foreign_marker in (hit.title_path or "")
        ]
        if not leaked:
            _pass(f"③隔离 {profile} 查「{query}」", f"top-{len(hits)} 内无「{foreign_marker}」标记")
        else:
            _failures_note(
                failures, f"③隔离 {profile} 查「{query}」", f"串台 {len(leaked)} 条"
            )

    # ④ 幂等重投（档案甲同批再投）
    print("\n[幂等] 档案甲同批重投")
    config_core.set_active_profile(_PROFILE_A)
    _, result_a2 = asyncio.run(_run_ingest_task(manager, sources_a, module_a))
    if result_a2["ingested"] == 0 and result_a2["skipped"] == result_a["ingested"]:
        _pass("④幂等重投", f"ingested=0 skipped={result_a2['skipped']}")
    else:
        _failures_note(
            failures, "④幂等重投",
            f"ingested={result_a2['ingested']} skipped={result_a2['skipped']}（首轮 ingested={result_a['ingested']}）",
        )

    # ⑤ documents.meta 含 module_id
    print("\n[meta] documents.meta module_id 对账")
    expected_module_id = ingest_core.module_id_for(_PROFILE_A, module_a)
    with db_connect(DB_KIND_MODULE_KB, profile=_PROFILE_A) as conn:
        rows = conn.execute(f"SELECT doc_id, meta FROM {DOCS_TABLE}").fetchall()
    bad = []
    for doc_id, raw_meta in rows:
        meta = json.loads(raw_meta) if raw_meta else {}
        if meta.get("module_id") != expected_module_id:
            bad.append(doc_id)
    if rows and not bad:
        _pass("⑤meta.module_id", f"{len(rows)} 篇全部 = {expected_module_id}")
    else:
        _failures_note(
            failures, "⑤meta.module_id", f"rows={len(rows)} 不符 {len(bad)} 篇（期望 {expected_module_id}）"
        )

    # ---- 吞吐与汇总 ----------------------------------------------------------
    wall = float(result_a["wallSeconds"])
    chunks = int(result_a["chunkTotal"])
    rate = chunks / wall if wall > 0 else 0.0
    print(f"\n[吞吐] A 侧 {chunks} 块 / {wall:.2f}s = {rate:.1f} 块/秒")

    print("\n" + "=" * 60)
    if failures:
        print(f"自检失败 {len(failures)} 项：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("自检全部通过（断言链 ①-⑤ 全 PASS）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
