"""职业基础资料直取：从语料目录识别基础职业页，避免泛词补全到同名前缀法术。

只用于规划后的职业子查询；名字和规则都来自只读语料，不维护职业数值副本。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.rag import SearchHit
from app.db import DB_KIND_GLOBAL_CORPUS, db_connect

MAX_CLASS_CONTEXT_CHARS = 4000


@dataclass(frozen=True, slots=True)
class ClassFacts:
    hit: SearchHit
    context: str


def find_class_facts(query: str) -> ClassFacts | None:
    """匹配核心职业页，按所问等级选核心特质与已解锁能力；未匹配返回 None。

    不匹配法术、子职或三方扩展页。版本未明确时沿用既有 2024 核心优先口径；
    主持人明确旧版时只取旧核心，禁止将两个版本的职业数值拼成一份资料。
    """
    level_match = re.search(r"(?<!\d)([1-9]|1\d|20)\s*级", query)
    if not level_match and not re.search(r"职业|生命[值]?骰|豁免.{0,4}熟练|核心特质|关键能力", query):
        return None
    level = int(level_match[1]) if level_match else None
    legacy = bool(re.search(r"2014|旧版|旧核心", query)) and "2024" not in query
    modern = "2024" in query
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        docs = conn.execute(
            "SELECT doc_id, title_path FROM documents WHERE title_path LIKE ? OR title_path LIKE ?",
            ("玩家手册2024 > 角色职业 > %", "玩家手册 > 职业 > %"),
        ).fetchall()
        candidates = []
        for doc in docs:
            parts = str(doc["title_path"]).split(" > ")
            is_modern = parts[0] == "玩家手册2024"
            is_base = ((is_modern and len(parts) == 4 and parts[2] == parts[3])
                       or (not is_modern and len(parts) == 3))
            if (not is_base or len(parts[-1]) < 2 or parts[-1] not in query
                    or (legacy and is_modern) or (modern and not is_modern)):
                continue
            candidates.append((is_modern, len(parts[-1]), -query.index(parts[-1]), doc))
        if not candidates:
            return None
        doc = max(candidates, key=lambda item: item[:3])[3]
        rows = conn.execute(
            "SELECT id, ordinal, content FROM chunks WHERE doc_id=? ORDER BY ordinal",
            (doc["doc_id"],),
        ).fetchall()
    if not rows:
        return None

    # 核心生命骰/豁免可能被分到第一个块之后；按内容识别，不能仅拿职业简介。
    chosen = {0}
    for index, row in enumerate(rows):
        text = str(row["content"])
        if re.search(r"生命[值]?骰|生命骰|豁免熟练|豁免：|豁免:|Hit Point Die|Saving Throw Proficiencies", text, re.I):
            chosen.add(index)
        if level is not None:
            required = re.findall(r"(?:^|\n)(\d{1,2})级[：:]|从(\d{1,2})级起", text)
            if any(1 <= int(a or b) <= level for a, b in required):
                chosen.add(index)
                # 能力段可能跨块；相邻块仍带原等级标题，正文须按所问等级解读。
                if index + 1 < len(rows):
                    chosen.add(index + 1)
    title = str(doc["title_path"])
    header = f"（来源：{title}；职业基础资料"
    header += f"；角色等级 {level}，高于此等级的能力不视为已获得）" if level else "）"
    pieces = [header]
    truncated = False
    for index in sorted(chosen):
        text = str(rows[index]["content"])
        if sum(map(len, pieces)) + len(text) + len(pieces) > MAX_CLASS_CONTEXT_CHARS - 60:
            truncated = True
            continue
        pieces.append(text)
    if truncated:
        pieces.append("（职业资料已按长度预算截取；未列出的能力不可据此认定不存在。）")
    first = rows[0]
    return ClassFacts(
        hit=SearchHit(chunk_id=int(first["id"]), doc_id=str(doc["doc_id"]),
                      ordinal=int(first["ordinal"]), content=str(first["content"]),
                      title_path=title, score=1.0, channels=frozenset({"alias"})),
        context="\n".join(pieces),
    )
