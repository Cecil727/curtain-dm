"""D3-R2 不全书加工管线测试（hermetic：tmp_path 自制 mini 语料，⛔ 不含真实语料正文）。

覆盖（排期验收口径）：

- 解码链四分支（BOM / utf-8 / gb18030 / 失败计数）；
- 导航页判定（高链接占比分流 / 低占比保留 / 0 链接「资源简写」反例 / 混合大全页）；
- 三表解析字段正确性（alias 中英文名对 / spell_meta 表格 / nav_edges 可达性）；
- 断点续传（--limit 先跑 3 个再全量：前 3 跳过、后续完成、无重复入库）；
- doc_id 与 corpus_version 确定性；corpus_meta 写入；
- 小样端到端（fixture 树 → 产出六件套齐全 + 抽样检索命中）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from app.db import (  # noqa: E402
    DB_KIND_GLOBAL_CORPUS,
    db_connect,
    get_corpus_meta,
)
from corpus.cleaning import html_to_markdown  # noqa: E402
from corpus.decoding import decode_bytes  # noqa: E402
from corpus.navparse import (  # noqa: E402
    classify_page,
    parse_aliases,
    parse_soup,
    parse_spell_tables,
    split_zh_en,
)
from corpus.pipeline import (  # noqa: E402
    ResumeRequiredError,
    compute_corpus_version,
    doc_id_for,
    run_build,
    scan_source,
    title_path_for,
)

# ---------------------------------------------------------------------------
# fixture：mini 语料树（全文自编）
# ---------------------------------------------------------------------------

_FIREBALL_HTML = (
    "<html><head><title>火球术</title></head><body>"
    "<h1>火球术 火球术 Fireball</h1>"
    "<p>三环塑能系法术。施法时间1动作，射程150尺。</p>"
    "<p>指定一点爆炸，20尺半径球状区域内生物受8d6火焰伤害，敏捷豁免成功减半。</p>"
    "<script>var x = 1;</script>"
    "</body></html>"
)

_OPPORTUNITY_HTML = (
    "<html><body><h1>借机攻击</h1>"
    "<p>当敌方生物主动离开你的触及范围时，你可以用反应对其发动一次近战攻击。</p>"
    "<p>撤离动作不会触发借机攻击。</p></body></html>"
)

_CITY_HTML = "<html><body><h1>深水城</h1><p>剑湾最繁荣的港口都市，号称辉煌之城。</p></body></html>"

_CANTRIP_HTML = (
    "<html><body><h1>戏法</h1>"
    "<h2>酸液飞溅 Acid Splash</h2>"
    "<p>咒法系戏法。向60尺内一个目标掷出酸液，目标敏捷豁免失败受1d6强酸伤害。</p>"
    "<h2>剑刃防护 Blade Ward</h2>"
    "<p>防护系戏法。你伸出手臂并画出防护符文，获得对钝击、穿刺与挥砍伤害的抗性。</p>"
    "</body></html>"
)

_ABBREV_HTML = (
    "<html><head><title>资源简写</title></head><body>"
    "<h1>资源名称译名缩写对照</h1>"
    "<table><tr><td>英文名</td><td>译名</td><td>常用简写</td></tr>"
    "<tr><td>Player's Handbook</td><td>玩家手册</td><td>PHB</td></tr>"
    "<tr><td>Monster Manual</td><td>怪物图鉴</td><td>MM</td></tr></table>"
    "<p>本页为纯内容页，没有任何跳转链接。</p></body></html>"
)

_EMPTY_HTML = "<html><head><title>空</title></head><body><p> </p></body></html>"

_BROKEN_BYTES = b"<html><body>\xff\xfe\x81\x81abc</body></html>"

_NAV_SPELLS: list[tuple[str, str, str]] = [
    ("塑能", "酸液飞溅", "Acid_Splash"),
    ("防护", "剑刃防护", "Blade_Ward"),
    ("死灵", "颤栗之触", "Chill_Touch"),
    ("幻术", "舞光术", "Dancing_Lights"),
    ("塑能", "火焰箭", "Fire_Bolt"),
    ("惑控", "交友术", "Friends"),
    ("塑能", "光亮术", "Light"),
    ("咒法", "法师之手", "Mage_Hand"),
    ("变化", "修复术", "Mending"),
    ("死灵", "毒气喷涌", "Poison_Spray"),
]


def _nav_page_html() -> str:
    links = []
    for index, (school, zh, anchor) in enumerate(_NAV_SPELLS):
        sup = "<sup>XGE</sup>" if index == 0 else ""
        links.append(
            f'<a href="玩家手册2024/法术详述/0环.htm#{anchor}">'
            f"{school} - {zh}{anchor.replace('_', ' ')}</a>{sup}"
        )
    return (
        "<html><head><title>法师法术列表</title></head><body>"
        "<h2>戏法</h2><p>" + "<br>".join(links) + "</p></body></html>"
    )


def _hybrid_page_html() -> str:
    rows = [
        '<tr><td><a href="玩家手册2024/法术详述/0环.htm#Acid_Splash">酸液飞溅Acid Splash</a></td>'
        "<td>戏法</td><td>咒法</td><td>术 法</td><td>动作</td>"
        "<td>V</td><td>S</td><td>×</td><td>×</td><td>×</td><td>PHB24</td></tr>",
        '<tr><td><a href="玩家手册2024/法术详述/0环.htm#Blade_Ward">剑刃防护Blade Ward</a></td>'
        "<td>戏法</td><td>防护</td><td>术 法</td><td>动作</td>"
        "<td>V</td><td>S</td><td>×</td><td>×</td><td>×</td><td>PHB24</td></tr>",
        '<tr><td><a href="玩家手册2024/法术详述/0环.htm#Chill_Touch">颤栗之触Chill Touch</a></td>'
        "<td>戏法</td><td>死灵</td><td>术 法</td><td>动作</td>"
        "<td>V</td><td>S</td><td>×</td><td>×</td><td>×</td><td>XGE</td></tr>",
    ]
    header = (
        "<tr><td>法术名</td><td>环阶</td><td>学派</td><td>职业</td><td>时间</td>"
        "<td>言语</td><td>姿势</td><td>材料</td><td>仪式</td><td>专注</td><td>来源</td></tr>"
    )
    links = [
        f'<a href="玩家手册2024/法术详述/0环.htm#Extra_{i:03d}">'
        f"变化 - 测试法术{i:03d}TestSpell{i:03d}</a>"
        for i in range(100)
    ]
    filler = "这是一段用于调节链接占比的大全页正文。" * 120
    return (
        "<html><head><title>万法大全速查表</title></head><body>"
        f"<p>{filler}</p>"
        f"<table>{header}{''.join(rows)}</table>"
        f"<p>{'<br>'.join(links)}</p>"
        "</body></html>"
    )


def _write(path: Path, payload: str | bytes, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, bytes):
        path.write_bytes(payload)
    else:
        path.write_bytes(payload.encode(encoding))


@pytest.fixture()
def mini_corpus(tmp_path: Path) -> Path:
    """自制 mini 语料树：三种编码 + 导航页 + 混合页 + 空壳 + 损坏页 + 非文本。"""
    root = tmp_path / "src"
    root.mkdir()
    _write(root / "书甲" / "法术" / "火球术.htm", _FIREBALL_HTML, "gb18030")
    _write(root / "书甲" / "规则" / "借机攻击.html", _OPPORTUNITY_HTML, "utf-8")
    _write(root / "书乙" / "地理" / "深水城.htm", _CITY_HTML, "utf-8-sig")
    _write(root / "书甲" / "损坏页.htm", _BROKEN_BYTES)
    _write(root / "书甲" / "空壳.htm", _EMPTY_HTML, "utf-8")
    _write(root / "速查" / "法术速查" / "法师法术速查.html", _nav_page_html(), "gb18030")
    _write(root / "玩家手册2024" / "法术详述" / "0环.htm", _CANTRIP_HTML, "gb18030")
    _write(root / "速查" / "法术速查" / "5E万法大全.html", _hybrid_page_html(), "gb18030")
    _write(root / "速查" / "资源简写.htm", _ABBREV_HTML, "utf-8")
    _write(root / "notes" / "readme.txt", "非文本说明文件", "utf-8")
    _write(
        root / "LICENSE",
        "GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007\n（测试占位文本）\n",
        "utf-8",
    )
    return root


# ---------------------------------------------------------------------------
# 解码链
# ---------------------------------------------------------------------------


def test_decode_chain_four_branches() -> None:
    bom = decode_bytes(b"\xef\xbb\xbf" + "中文内容".encode("utf-8"))
    assert (bom.encoding, bom.failed, bom.text) == ("utf-8-sig", False, "中文内容")

    plain = decode_bytes("无 BOM 中文".encode("utf-8"))
    assert (plain.encoding, plain.failed) == ("utf-8", False)

    gbk = decode_bytes("国标编码中文".encode("gb18030"))
    assert (gbk.encoding, gbk.failed, gbk.text) == ("gb18030", False, "国标编码中文")

    broken = decode_bytes(_BROKEN_BYTES)
    assert broken.failed is True
    assert broken.encoding == "gb18030-replace"
    # replace 保底读出、不丢文件：无效字节成 U+FFFD，残余可解字节保留
    # （⚠️ ASCII 'a' 会被 gb18030 双字节序列吞并，只剩 "bc"——对保底行为做稳健断言）
    assert "bc" in broken.text
    assert "\ufffd" in broken.text


# ---------------------------------------------------------------------------
# 清洗
# ---------------------------------------------------------------------------


def test_cleaning_heading_dedup_and_structure() -> None:
    result = html_to_markdown(_FIREBALL_HTML)
    assert result.lang == "zh"
    assert result.text_len > 0
    # 相邻重复标题去重 + 中英文名对保留（⛔ 不删英文名）
    assert "# 火球术 Fireball" in result.markdown
    assert "火球术 火球术" not in result.markdown
    # script 移除、段落边界保留
    assert "var x" not in result.markdown
    assert "三环塑能系法术" in result.markdown
    assert "20尺半径球状区域" in result.markdown


def test_cleaning_normalizes_html_line_endings() -> None:
    html = "<h1>酸液飞溅</h1>\n<p>施法距离：60\n 尺</p>"
    expected = html_to_markdown(html)
    assert html_to_markdown(html.replace("\n", "\r\n")) == expected
    assert html_to_markdown(html.replace("\n", "\r")) == expected


def test_cleaning_table_flatten() -> None:
    result = html_to_markdown(_ABBREV_HTML)
    assert "Player's Handbook  玩家手册  PHB" in result.markdown


def test_cleaning_empty_shell() -> None:
    assert html_to_markdown(_EMPTY_HTML).text_len == 0


# ---------------------------------------------------------------------------
# 导航判定与三表解析
# ---------------------------------------------------------------------------


def test_nav_classification() -> None:
    assert classify_page(parse_soup(_nav_page_html())).kind == "nav"
    assert classify_page(parse_soup(_hybrid_page_html())).kind == "hybrid"
    # 0 链接纯内容页（资源简写反例）必须判定为内容页
    zero_link = classify_page(parse_soup(_ABBREV_HTML))
    assert zero_link.kind == "content"
    assert zero_link.link_count == 0
    # 低链接占比普通内容页保留入向量库
    assert classify_page(parse_soup(_FIREBALL_HTML)).kind == "content"


def test_split_zh_en() -> None:
    assert split_zh_en("酸液飞溅Acid Splash") == ("酸液飞溅", "Acid Splash")
    assert split_zh_en("纯中文名") == ("纯中文名", None)
    assert split_zh_en("繁彩球Chromatic Orb") == ("繁彩球", "Chromatic Orb")


def test_alias_parse_fields() -> None:
    known = frozenset({"玩家手册2024/法术详述/0环.htm"})
    entries = parse_aliases(parse_soup(_nav_page_html()), "速查/法术速查/法师法术速查.html", known)
    assert len(entries) == 10
    acid = next(e for e in entries if e.zh_name == "酸液飞溅")
    assert acid.en_name == "Acid Splash"
    assert acid.school == "塑能"
    assert acid.target_rel_path == "玩家手册2024/法术详述/0环.htm"
    assert acid.anchor == "Acid_Splash"
    assert acid.source_book == "XGE"  # <sup> 标记捕获
    assert acid.source_rel_path == "速查/法术速查/法师法术速查.html"


def test_spell_table_parse_fields() -> None:
    known = frozenset({"玩家手册2024/法术详述/0环.htm"})
    entries = parse_spell_tables(
        parse_soup(_hybrid_page_html()), "速查/法术速查/5E万法大全.html", known
    )
    assert len(entries) == 3
    acid = next(e for e in entries if e.zh_name == "酸液飞溅")
    assert acid.en_name == "Acid Splash"
    assert acid.level == "戏法"
    assert acid.school == "咒法"
    assert acid.classes == "术 法"
    assert acid.casting_time == "动作"
    assert (acid.component_verbal, acid.component_somatic, acid.component_material) == (
        True,
        True,
        False,
    )
    assert acid.ritual is False and acid.concentration is False
    assert acid.source_book == "PHB24"
    assert acid.target_rel_path == "玩家手册2024/法术详述/0环.htm"
    assert acid.anchor == "Acid_Splash"


# ---------------------------------------------------------------------------
# 确定性
# ---------------------------------------------------------------------------


def test_doc_id_and_version_deterministic(mini_corpus: Path) -> None:
    candidates, _, _ = scan_source(mini_corpus)
    v1 = compute_corpus_version(mini_corpus, candidates)
    v2 = compute_corpus_version(mini_corpus, candidates)
    assert v1 == v2
    assert "+" in v1  # slug + 源清单摘要
    d1 = doc_id_for(v1, "书甲/法术/火球术.htm")
    assert d1 == doc_id_for(v1, "书甲/法术/火球术.htm")
    assert d1 != doc_id_for(v1 + "-x", "书甲/法术/火球术.htm")
    assert title_path_for("书甲/法术/火球术.htm") == "书甲 > 法术 > 火球术"


# ---------------------------------------------------------------------------
# 管线：断点续传 / corpus_meta / 端到端六件套
# ---------------------------------------------------------------------------

#: fixture 账底（改动 fixture 时同步更新）
_CANDIDATES = 9
_VECTOR_DOCS = 6  # 损坏页解码失败零入库（L1 裁定），不算向量文档
_NONTEXT = 2  # readme.txt + LICENSE


def _counts(out_dir: Path) -> dict[str, int]:
    import os

    os.environ["CURTAIN_DATA_DIR"] = str(out_dir)
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        return {
            "documents": conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0],
            "chunks": conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0],
            "jobs": conn.execute("SELECT COUNT(*) FROM ingest_jobs").fetchone()[0],
        }


def test_resume_with_limit(
    mini_corpus: Path, tmp_path: Path, embedding_model: None
) -> None:
    out = tmp_path / "out"
    stats1 = run_build(mini_corpus, out, limit=3, quiet=True)
    assert stats1.processed == 3
    # 确定性排序前 3 = 书乙/地理/深水城.htm、书甲/损坏页.htm、书甲/法术/火球术.htm
    # （损坏页解码失败零入库；空壳.htm 排第 4，limit=3 切不到）
    assert stats1.vector_docs == 2
    assert stats1.empty_pages == []
    assert stats1.decode_failures == ["书甲/损坏页.htm"]

    # 已有断点状态但未 --resume：拒绝混跑
    with pytest.raises(ResumeRequiredError):
        run_build(mini_corpus, out, quiet=True)

    stats2 = run_build(mini_corpus, out, resume=True, quiet=True)
    assert stats2.resumed_skip == 3
    assert stats2.vector_docs == _VECTOR_DOCS - 2
    assert stats2.nav_pages == 1 and stats2.hybrid_pages == 1
    assert len(stats2.empty_pages) == 1

    counts = _counts(out)
    assert counts["documents"] == _VECTOR_DOCS  # 无重复入库
    assert counts["jobs"] == _CANDIDATES

    # 第三次全量续跑：全部跳过、零处理
    stats3 = run_build(mini_corpus, out, resume=True, quiet=True)
    assert stats3.resumed_skip == _CANDIDATES
    assert stats3.processed == 0
    assert _counts(out)["documents"] == _VECTOR_DOCS


def test_decode_failed_file_not_ingested(
    mini_corpus: Path, tmp_path: Path, embedding_model: None
) -> None:
    """锁死 L1 裁定：解码失败文件零入库（⛔切块/嵌入/写三表），终态 decode_failed。"""
    out = tmp_path / "out"
    stats = run_build(mini_corpus, out, quiet=True)
    assert stats.decode_failures == ["书甲/损坏页.htm"]
    assert stats.vector_docs == _VECTOR_DOCS
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        broken_docs = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE meta LIKE '%损坏页%'"
        ).fetchone()[0]
        assert broken_docs == 0
        row = conn.execute(
            "SELECT kind, status, chunk_count FROM ingest_jobs"
            " WHERE rel_path = '书甲/损坏页.htm'"
        ).fetchone()
        assert (row[0], row[1], row[2]) == ("decode_failed", "done", 0)
        # 跑批收尾后断点表全为 done 明确终态（无中间状态残留）
        non_terminal = conn.execute(
            "SELECT COUNT(*) FROM ingest_jobs WHERE status != 'done'"
        ).fetchone()[0]
        assert non_terminal == 0


def test_e2e_six_artifacts(
    mini_corpus: Path, tmp_path: Path, embedding_model: None
) -> None:
    out = tmp_path / "out"
    stats = run_build(mini_corpus, out, quiet=True)
    assert stats.files_total == _CANDIDATES + _NONTEXT
    assert stats.skipped_nontext == _NONTEXT
    assert stats.vector_docs == _VECTOR_DOCS
    assert stats.nav_pages == 1 and stats.hybrid_pages == 1
    assert stats.empty_pages == ["书甲/空壳.htm"]
    assert stats.decode_failures == ["书甲/损坏页.htm"]
    assert not stats.failed_files
    assert stats.alias_rows == 113 and stats.nav_edge_rows == 113
    assert stats.spell_meta_rows == 3

    # 六件套：索引 / 文本树 / manifest / 许可证 / 来源声明 / 库内 corpus_meta
    assert (out / "db" / "corpus-global.db").is_file()
    fireball_md = out / "text" / "书甲" / "法术" / "火球术.md"
    assert fireball_md.is_file()
    assert "火球术" in fireball_md.read_text(encoding="utf-8")
    assert (out / "text" / "速查" / "资源简写.md").is_file()
    assert not (out / "text" / "速查" / "法术速查" / "法师法术速查.md").exists()

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["corpus_version"] == stats.corpus_version
    assert manifest["doc_count"] == _VECTOR_DOCS
    assert manifest["chunk_count"] > 0
    assert manifest["skipped_empty"] == 1
    assert manifest["decode_fail_count"] == 1
    assert manifest["license_source"] == "source-tree"
    assert "GNU GENERAL PUBLIC LICENSE" in (out / "LICENSE.gpl-3.0.txt").read_text(
        encoding="utf-8"
    )
    assert f"语料快照：{mini_corpus.name}（" in (out / "SOURCES.md").read_text(encoding="utf-8")

    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        meta = get_corpus_meta(conn)
        for key in (
            "corpus_version", "doc_count", "chunk_count",
            "built_at", "source_statement", "nav_page_count",
        ):
            assert meta.get(key), f"corpus_meta 缺字段 {key}"
        assert meta["doc_count"] == str(_VECTOR_DOCS)

        # 别名归一：中文名与英文名指向同一目标 + 锚点
        zh_targets = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT target_rel_path, anchor FROM alias_table WHERE zh_name = ?",
                ("酸液飞溅",),
            ).fetchall()
        }
        en_targets = {
            (row[0], row[1])
            for row in conn.execute(
                "SELECT target_rel_path, anchor FROM alias_table WHERE en_name = ?",
                ("Acid Splash",),
            ).fetchall()
        }
        assert zh_targets & en_targets

        # 导航页不喂向量库；0 链接纯内容页必须保留
        nav_doc = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE meta LIKE '%法师法术速查%'"
        ).fetchone()[0]
        assert nav_doc == 0
        abbrev_doc = conn.execute(
            "SELECT COUNT(*) FROM documents WHERE meta LIKE '%速查/资源简写.htm%'"
        ).fetchone()[0]
        assert abbrev_doc == 1

        spell_rows = conn.execute(
            "SELECT COUNT(*) FROM spell_meta WHERE level IS NOT NULL"
            " AND school IS NOT NULL AND classes IS NOT NULL"
            " AND source_book IS NOT NULL"
        ).fetchone()[0]
        assert spell_rows == 3
        edge_count = conn.execute("SELECT COUNT(*) FROM nav_edges").fetchone()[0]
        assert edge_count > 0

    # 抽样检索：火球术 Top-3 命中
    from app.core.rag import search

    hits = search("火球术", db_kind=DB_KIND_GLOBAL_CORPUS, top_k=3)
    assert hits, "检索零命中"
    assert any("火球术" in (h.title_path or "") or "火球术" in h.content for h in hits)
