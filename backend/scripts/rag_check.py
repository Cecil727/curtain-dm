"""
D3-R1 RAG 基础管线验收自检（排期 R1 验收门，一次性脚本，⛔ 不起服务、自然退出）。

流程：
1. 临时数据目录（``--data-dir`` 参数化，默认 ``.cache/rag-check-data``，自建自清）；
2. 内置 50 段 DND 中文测试文本（法术/怪物/机制/物品/地名各 10，⛔ 不搬语料）
   入全局库，输出入库统计与嵌入吞吐实测；
3. 10 条中文语义查询（含同义/近义/口语化变体）逐条输出 Top-5
   （title_path + score + 命中通道）+ 分段计时（KNN / FTS / 单查询总 wall），
   断言每查询 Top-3 内含目标条目；
4. 双库隔离段：全局库 + 模组库 A/B 各入不同 doc，各自检索命中、互查零串台；
5. 全部通过 exit 0，任一失败 exit 1。

用法：``backend\\.venv\\Scripts\\python.exe backend/scripts/rag_check.py``
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

_BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND_DIR))

from app.core import config as config_core  # noqa: E402
from app.core.rag.embedding import embed_query  # noqa: E402
from app.core.rag.retrieval import search  # noqa: E402
from app.core.rag.store import (  # noqa: E402
    CHUNKS_TABLE,
    FTS_TABLE,
    VEC_TABLE,
    DocumentInput,
    register_documents,
)
from app.db import (  # noqa: E402
    DB_KIND_GLOBAL_CORPUS,
    DB_KIND_MODULE_KB,
    db_connect,
    fts_search,
    knn_query,
)

# ---------------------------------------------------------------------------
# 内置 fixture：50 段 DND 中文测试文本（五类各 10，自编，⛔ 不搬语料）
# ---------------------------------------------------------------------------

_SPELLS: list[tuple[str, str]] = [
    ("火球术", "火球术：三环塑能系法术。施法时间1动作，射程150尺。指定一点爆炸，"
     "20尺半径球状区域内生物受8d6火焰伤害，敏捷豁免成功减半。升环施法每高一环伤害加1d6。"),
    ("魔法飞弹", "魔法飞弹：一环力场系法术。造出三枚发光飞弹自动命中120尺内目标，"
     "每枚造成1d4+1力场伤害。升环每高一环多一枚飞弹。"),
    ("隐形术", "隐形术：二环幻术系法术，需专注至多1小时。触碰的生物变为隐形，"
     "直到其发动攻击或施放法术时结束。升环每高一环多一个目标。"),
    ("治愈真言", "治愈真言：一环塑能系法术，附赠动作施放。60尺内一个生物恢复"
     "1d4+施法属性调整值的生命值，对不死生物无效。"),
    ("酸液飞溅", "酸液飞溅：咒法系戏法。向60尺内一个目标掷出酸液，目标敏捷豁免失败"
     "受1d6强酸伤害。5级起伤害升为2d6，11级3d6，17级4d6。"),
    ("闪电束", "闪电束：三环塑能系法术。释放100尺长、5尺宽的闪电，区域内生物敏捷豁免"
     "失败受8d6闪电伤害，成功减半。可以击碎不在手中的脆弱物体。"),
    ("复活术", "复活术：三环死灵系法术。触碰一个死亡不超过一分钟的生物使其复活，"
     "生命值变为1。消耗价值300金币的钻石。不能复活老死者，也不能恢复缺失的身体部位。"),
    ("侦测魔法", "侦测魔法：一环预言系法术，可作为仪式施放，需专注至多10分钟。"
     "感知30尺内魔法的存在，并能识别其所属学派。会被1尺石墙或薄铅板阻挡。"),
    ("护盾术", "护盾术：一环防护系法术。当你被攻击命中或被魔法飞弹指定时，可用反应施放，"
     "AC获得+5加值直到你的下一回合开始，且魔法飞弹对你无效。"),
    ("任意门", "任意门：四环咒法系法术。你将自身传送到500尺内能看到的、能描述的或"
     "能说明方向距离的地点，并可携带一个自愿的同体型或更小生物。"),
]

_MONSTERS: list[tuple[str, str]] = [
    ("哥布林", "哥布林：小型类人生物，AC15，HP7，速度30尺。短弯刀攻击+4，"
     "伤害1d6+2挥砍。可用附赠动作撤离或躲藏。群居，惯用伏击与数量优势。"),
    ("红龙幼龙", "红龙幼龙：大型龙类，AC18，HP178。火焰喷吐为30尺锥形，"
     "造成16d6火焰伤害，敏捷豁免减半。喷吐后需骰充能。免疫火焰伤害。"),
    ("骷髅", "骷髅：中型不死生物，AC13，HP13。短剑近战1d6+2，短弓1d6+2。"
     "免疫毒素与力竭，易受钝击伤害。不需饮食睡眠，被死灵法术驱动。"),
    ("兽人", "兽人：中型类人生物，AC13，HP15。巨斧攻击1d12+3挥砍。"
     "好斗：可用附赠动作向敌对生物移动。崇尚力量，成群劫掠。"),
    ("眼魔", "眼魔：大型异怪，AC18，HP180。主眼射出150尺反魔法锥，"
     "小眼柄各发射一种魔法射线，包括麻痹、解离、石化与恐惧。"),
    ("胶质怪", "胶质怪：大型软泥怪，AC6，HP84。透明身躯，猎物常未察觉即被吞噬。"
     "被吞噬者每回合受强酸伤害并逐渐溶解。"),
    ("吸血鬼", "吸血鬼：中型不死生物。每回合再生20点生命，可蛛行攀墙，"
     "弱点是阳光与流水。被其啃咬至死的类人生物会化为吸血鬼衍体。"),
    ("狼", "狼：中型野兽，AC13，HP11。啃咬命中后目标需力量豁免否则倒地。"
     "群体战术：当盟友在目标5尺内时攻击具有优势。"),
    ("拟身怪", "拟身怪：中型变形生物，常伪装成宝箱或门。被触碰者会被黏住，"
     "挣脱需力量检定。原形攻击附带酸性黏液伤害。"),
    ("石像鬼", "石像鬼：中型元素生物，AC15，HP52。对非魔法武器有抗性，"
     "可飞行60尺。常静立于屋顶装作雕像，等待猎物经过。"),
]

_MECHANICS: list[tuple[str, str]] = [
    ("借机攻击", "借机攻击：当敌方生物主动离开你的触及范围时，你可以用反应"
     "对其发动一次近战攻击。撤离动作不会触发借机攻击。"),
    ("先攻", "先攻：战斗开始时每个参与者骰先攻（d20+敏捷调整值），"
     "按结果从高到低决定每回合的行动顺序。数值相同由主持人裁定或再骰。"),
    ("优势与劣势", "优势与劣势：具有优势时骰两枚d20取高者，劣势取低者。"
     "二者同时存在则相互抵消，且无论几个来源都只按一次计算。"),
    ("短休与长休", "长休：至少8小时休整，结束后恢复全部生命值与已耗法术位，"
     "并恢复已用骰数一半的生命骰。短休：至少1小时，可花费生命骰回血。"),
    ("专注", "专注：部分法术需要专注维持。受到伤害时须进行体质豁免"
     "（DC取10或伤害一半中的高值），失败则专注中断、法术提前结束。"),
    ("麻痹状态", "麻痹：麻痹的生物陷入失能，无法移动与说话，力量与敏捷豁免自动失败，"
     "对其攻击具有优势，且5尺内命中即为重击。"),
    ("豁免检定", "豁免检定：用于抵抗法术、陷阱与毒素等威胁，对应六项属性。"
     "骰d20加相应属性调整值，若熟练该豁免再加熟练加值。"),
    ("技能检定", "技能检定：d20加相关属性调整值，若熟练该技能再加熟练加值。"
     "主持人按难度定DC：容易10、中等15、困难20、极难25。"),
    ("掩体", "掩体：半掩体提供AC与敏捷豁免+2；四分之三掩体+5；"
     "全掩体后的生物不能被直接选为攻击目标，但范围效果仍可能波及。"),
    ("坠落伤害", "坠落伤害：坠落结束时每坠落10尺受1d6钝击伤害，至多20d6。"
     "若无能力抵消，坠落后通常倒地。"),
]

_ITEMS: list[tuple[str, str]] = [
    ("盗贼工具", "盗贼工具：含撬锁器与小锉刀等。用于开锁与解除陷阱的敏捷检定，"
     "熟练者可加熟练加值。普通锁DC约15，精良锁DC更高。"),
    ("治疗药水", "治疗药水：饮用或用动作喂给队友，恢复2d4+2点生命值。"
     "常见冒险补给，市价约50金币。"),
    ("长剑", "长剑：军用近战武器，伤害1d8挥砍，具有多用属性——双手持用时1d10。"
     "重约3磅，市价15金币。"),
    ("法术书", "法术书：法师记录法术的皮面册子。每抄录一个法术需按其环级花费"
     "时间与金币，每环占两页。丢失后只能靠备份重抄。"),
    ("麻绳", "麻绳：50尺一捆，承重约500磅。配合攀爬工具使用，"
     "割断一根麻绳需造成5点挥砍伤害。"),
    ("火焰抗性戒指", "火焰抗性戒指：珍稀魔法戒指，佩戴者获得火焰伤害抗性，"
     "所受火焰伤害减半。需要同调。"),
    ("次元袋", "次元袋：内部空间达64立方尺、承重500磅的魔法口袋，外观仅2尺宽。"
     "袋中空气约够一个生物呼吸10分钟。"),
    ("火把", "火把：燃烧1小时，提供20尺明亮光照与额外20尺微光。"
     "可作临时武器造成1点火焰伤害。"),
    ("圣水", "圣水：泼洒到不死生物或邪魔身上造成2d6光耀伤害。"
     "可由牧师以仪式祝福制作，市价25金币。"),
    ("法术卷轴", "法术卷轴：抄有一个法术的魔法卷轴，任何能读其语言的施法者"
     "都可一次性施放该法术，施放后卷轴化为灰烬。"),
]

_PLACES: list[tuple[str, str]] = [
    ("幽暗地域", "幽暗地域：延伸于地底深处的庞大洞窟网络。没有阳光，"
     "依赖黑暗视觉或冷光真菌照明。卓尔城市、真菌森林与夺心魔巢穴散布其间，"
     "旅者常因迷路、塌方与伏击而丧命。"),
    ("费伦大陆", "费伦：被遗忘国度主大陆，剑湾沿岸城市林立，"
     "是绝大多数冒险的舞台。"),
    ("深水城", "深水城：剑湾最繁荣的港口都市，号称辉煌之城。"
     "由蒙面领主议会统治，地下压着著名的地脉迷城。"),
    ("博德之门", "博德之门：剑湾重要的贸易港口，鱼龙混杂，"
     "以佣兵生意与隐秘公会闻名。"),
    ("无冬城", "无冬城：北方明珠，以永不结冰的河流与精工锻造闻名，"
     "曾在火山喷发后重建。"),
    ("地脉迷城", "地脉迷城：深水城地下的传奇迷宫，由疯法师海拉斯特建造，"
     "共二十三层，每层生态与威胁各不相同。"),
    ("烛堡", "烛堡：矗立在剑湾海岸悬崖上的大图书馆，求学者须以一本藏书"
     "未收录的典籍作为入城代价。"),
    ("冰风谷", "冰风谷：世界之脊以北的极寒冻原，十镇依湖而建，"
     "常年风雪，居民以渔猎为生。"),
    ("迷雾森林", "迷雾森林：古精灵帝国遗迹所在的广袤林地，"
     "雾气终年不散，传说有守护遗迹的幽灵与树人。"),
    ("骸骨荒原", "骸骨荒原：远古战争留下的焦土，白骨暴露于野，"
     "亡灵于夜间游荡，冒险者结伴才敢穿越。"),
]


def build_fixture() -> list[DocumentInput]:
    """组装 50 篇测试文档。"""
    groups = [
        ("法术详述", _SPELLS),
        ("怪物图鉴", _MONSTERS),
        ("游戏规则", _MECHANICS),
        ("装备物品", _ITEMS),
        ("地理志", _PLACES),
    ]
    docs: list[DocumentInput] = []
    for category, entries in groups:
        for title, text in entries:
            docs.append(
                DocumentInput(
                    doc_id=f"fixture-{title}",
                    text=text,
                    title_path=f"5E不全书 > {category} > {title}",
                    meta={"category": category},
                )
            )
    return docs


#: (查询, 目标关键词, 意图说明)
QUERIES: list[tuple[str, str, str]] = [
    ("火球术的射程", "火球术", "精确名+属性"),
    ("离开敌人身边会触发什么攻击", "借机攻击", "口语化近义"),
    ("酸液飞溅", "酸液飞溅", "精确名"),
    ("队友刚死一分钟内怎么救回来", "复活术", "同义改写"),
    ("撬锁开门用什么工具", "盗贼工具", "口语化"),
    ("巨龙朝我们喷火，伤害多少怎么躲", "红龙", "场景描述"),
    ("地下洞窟里有哪些危险", "幽暗地域", "上位语义"),
    ("受伤后维持中的法术会不会中断", "专注", "口语化机制"),
    ("从高处掉下来会受多少伤", "坠落伤害", "同义改写"),
    ("隐形之后什么时候会现形", "隐形术", "机制追问"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description="D3-R1 RAG 管线验收自检")
    parser.add_argument(
        "--data-dir",
        default=str(_BACKEND_DIR.parent / ".cache" / "rag-check-data"),
        help="临时数据目录（默认 .cache/rag-check-data，自建自清）",
    )
    args = parser.parse_args()

    data_dir = Path(args.data_dir).resolve()
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True)
    os.environ[config_core.DATA_DIR_ENV_VAR] = str(data_dir)

    failures: list[str] = []

    # ---- 阶段 1：入库 ------------------------------------------------------
    docs = build_fixture()
    print(f"[入库] fixture 文档数：{len(docs)}")
    t_ingest0 = time.perf_counter()
    results = register_documents(docs, db_kind=DB_KIND_GLOBAL_CORPUS)
    t_ingest = time.perf_counter() - t_ingest0
    chunk_total = sum(r.chunk_count for r in results)
    print(f"[入库] chunks 总数：{chunk_total}，总耗时 {t_ingest:.1f}s")
    if any(r.skipped for r in results):
        failures.append("入库出现意外跳过")

    # 纯嵌入吞吐实测（供 R2 跑批策略参考）：对全部 chunk 文本再跑一遍纯嵌入
    from app.core.rag.chunking import chunk_text
    from app.core.rag.embedding import embed_documents

    all_chunk_texts: list[str] = []
    for doc in docs:
        for chunk in chunk_text(doc.text, title_path=doc.title_path):
            prefix = f"{chunk.title_path}\n" if chunk.title_path else ""
            all_chunk_texts.append(prefix + chunk.content)
    t_embed0 = time.perf_counter()
    embed_documents(all_chunk_texts)
    t_embed = time.perf_counter() - t_embed0
    per_chunk_ms = t_embed * 1000 / len(all_chunk_texts)
    full_estimate_min = per_chunk_ms * 30_000 / 1000 / 60
    print(
        f"[吞吐] 纯嵌入 {len(all_chunk_texts)} 块耗时 {t_embed:.1f}s "
        f"（{per_chunk_ms:.1f}ms/块）；按全量 3 万块外推 ≈ {full_estimate_min:.1f} 分钟"
    )

    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        vec_count = conn.execute(f"SELECT COUNT(*) FROM {VEC_TABLE}").fetchone()[0]
        fts_count = conn.execute(f"SELECT COUNT(*) FROM {FTS_TABLE}").fetchone()[0]
        chk_count = conn.execute(f"SELECT COUNT(*) FROM {CHUNKS_TABLE}").fetchone()[0]
    print(f"[三表] chunks={chk_count} vec_index={vec_count} fts_index={fts_count}")
    if not (vec_count == fts_count == chk_count == chunk_total):
        failures.append("三表计数不一致")

    # ---- 阶段 2：查询验收 ---------------------------------------------------
    print("\n[查询] 10 条语义查询逐条验收（目标：Top-3 内含目标条目）")
    stage_ms: list[tuple[float, float, float, float]] = []
    for query, target, intent in QUERIES:
        # 分段计时（KNN 段 / FTS 段 / 单查询总 wall 分开）
        t0 = time.perf_counter()
        query_vector = embed_query(query)
        t1 = time.perf_counter()
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            fts_search(conn, FTS_TABLE, query, 5)
        t2 = time.perf_counter()
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            knn_query(conn, VEC_TABLE, query_vector, 5)
        t3 = time.perf_counter()
        hits = search(query, db_kind=DB_KIND_GLOBAL_CORPUS, top_k=5)
        t4 = time.perf_counter()
        stage_ms.append(
            ((t2 - t1) * 1000, (t3 - t2) * 1000, (t4 - t0) * 1000, (t1 - t0) * 1000)
        )

        top3 = hits[:3]
        hit_ok = any(target in (h.title_path or "") or target in h.content for h in top3)
        mark = "PASS" if hit_ok else "FAIL"
        if not hit_ok:
            failures.append(f"查询未命中：{query!r}（目标 {target!r}）")
        print(
            f"\n  {mark} [{intent}] {query}  (目标：{target}) "
            f"FTS={stage_ms[-1][0]:.1f}ms KNN={stage_ms[-1][1]:.1f}ms "
            f"总wall={stage_ms[-1][2]:.1f}ms（含查询嵌入 {stage_ms[-1][3]:.1f}ms）"
        )
        for rank, hit in enumerate(hits, start=1):
            channels = "+".join(sorted(hit.channels))
            print(f"    {rank}. {hit.title_path}  score={hit.score:.4f}  [{channels}]")

    avg_fts = sum(s[0] for s in stage_ms) / len(stage_ms)
    avg_knn = sum(s[1] for s in stage_ms) / len(stage_ms)
    avg_wall = sum(s[2] for s in stage_ms) / len(stage_ms)
    print(f"\n[计时均值] FTS={avg_fts:.1f}ms KNN={avg_knn:.1f}ms 单查询总wall={avg_wall:.1f}ms")

    # ---- 阶段 3：双库隔离 ---------------------------------------------------
    print("\n[隔离] 全局库 + 模组库 A/B 双库物理隔离验收")
    profile_a, profile_b = "自检档案甲", "自检档案乙"
    config_core.create_profile(profile_a)
    config_core.create_profile(profile_b)
    register_documents(
        [DocumentInput(doc_id="mod-a-1", text="模组甲机密：村口的古井底沉着一枚青色的龙蛋。",
                       title_path="模组甲 > 第一章 > 古井")],
        db_kind=DB_KIND_MODULE_KB, profile=profile_a,
    )
    register_documents(
        [DocumentInput(doc_id="mod-b-1", text="模组乙机密：酒馆老板其实是一只化形的变形怪。",
                       title_path="模组乙 > 序章 > 酒馆")],
        db_kind=DB_KIND_MODULE_KB, profile=profile_b,
    )

    isolation_cases = [
        ("古井龙蛋", DB_KIND_MODULE_KB, profile_a, {"mod-a-1"}, {"mod-b-1"}),
        ("变形怪", DB_KIND_MODULE_KB, profile_b, {"mod-b-1"}, {"mod-a-1"}),
        ("古井龙蛋", DB_KIND_MODULE_KB, profile_b, set(), {"mod-a-1"}),
        ("变形怪", DB_KIND_MODULE_KB, profile_a, set(), {"mod-b-1"}),
        ("古井龙蛋", DB_KIND_GLOBAL_CORPUS, None, set(), {"mod-a-1", "mod-b-1"}),
    ]
    for query, kind, profile, must_hit, must_not in isolation_cases:
        hits = search(query, db_kind=kind, profile=profile, top_k=5)
        hit_ids = {h.doc_id for h in hits}
        ok = must_hit <= hit_ids and not (hit_ids & must_not)
        label = f"{kind}/{profile or '-'} 查「{query}」"
        if ok:
            print(f"  PASS {label} → 命中 {sorted(hit_ids) if hit_ids else '∅（合法零命中）'}")
        else:
            failures.append(f"隔离失败：{label} → {sorted(hit_ids)}")
            print(f"  FAIL {label} → {sorted(hit_ids)}")

    # ---- 汇总 ---------------------------------------------------------------
    print("\n" + "=" * 60)
    if failures:
        print(f"自检失败 {len(failures)} 项：")
        for failure in failures:
            print(f"  - {failure}")
        print(f"（数据目录保留供排查：{data_dir}）")
        return 1
    shutil.rmtree(data_dir, ignore_errors=True)
    print("RAG_CHECK 全部通过（数据目录已自清理）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
