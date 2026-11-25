"""对明确指定版本、可由本地语料确定性作答的规则短问给出原文依据。"""
from __future__ import annotations

import asyncio
import re
import sqlite3
from dataclasses import dataclass

from app.core.console import knowledge
from app.core.console.entities import doc_id_for_rel_path
from app.core.console.intent import SpellFilter
from app.core.rag.store import CHUNKS_TABLE
from app.db import DB_KIND_GLOBAL_CORPUS, SPELL_META_TABLE, db_connect, get_corpus_meta

_BOOKS = {"2014": ("PHB14", "玩家手册"), "2024": ("PHB24", "玩家手册2024")}
_RANGE_QUERY = re.compile(
    r"(2014|2024)\s*版\s*(?:玩家手册(?:中的?|里的?|的)?\s*|的)?"
    r"([\u3400-\u9fff]{2,24}?)(?:的)?(?:射程|施法距离)(?:是多少|是多远|多少|多远)?[？?。]?"
)
_LIST_QUERY = re.compile(
    r"(?:列出|请列出)(2014|2024)\s*版\s*玩家手册(?:的|中|里的)?\s*(?:全部|所有)?"
    r"(吟游诗人|牧师|德鲁伊|圣武士|圣骑士|游侠|术士|法师|邪术师|魔契师)"
    r"(?:的)?(戏法|[一二三四五六七八九]环)\s*"
    r"(?:(防护|咒法|预言|惑控|塑能|幻术|死灵|变化)(?:学派|系)?)?法术[？?。]?"
)
_RANGE_FIELD = re.compile(r"(?m)^施法距离[：:]\s*([\s\S]*?)\n法术成分[：:]")
_SIMPLE_RANGE = re.compile(r"\d{1,4}\s*(?:尺|英尺|里|英里)|触及|自身|视线|无限")


@dataclass(frozen=True, slots=True)
class DirectRuleAnswer:
    text: str
    reference: dict[str, object]


def _spell_range(edition: str, name: str) -> DirectRuleAnswer | None:
    code, book = _BOOKS[edition]
    knowledge._require_global_corpus()
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        entries = conn.execute(
            f"SELECT DISTINCT target_rel_path, anchor FROM {SPELL_META_TABLE}"
            " WHERE zh_name = ? AND source_book = ?",
            (name, code),
        ).fetchall()
        if len(entries) != 1:
            return None
        path, anchor = entries[0]
        version = get_corpus_meta(conn).get("corpus_version")
        if not version or not anchor or not path or not path.startswith(f"{book}/"):
            return None
        doc_id = doc_id_for_rel_path(version, path)
        chunks = conn.execute(
            f"SELECT content, json_extract(meta, '$.heading_path') AS title FROM {CHUNKS_TABLE}"
            " WHERE doc_id = ? ORDER BY ordinal",
            (doc_id,),
        ).fetchall()
    matches: list[tuple[str, str]] = []
    for content, title in chunks:
        if not title:
            continue
        heading = title.rsplit(" > ", 1)[-1]
        zh, separator, en = heading.partition("｜")
        if not separator or zh.strip() != name or en.strip().casefold() != anchor.casefold():
            continue
        fields = _RANGE_FIELD.findall(content)
        if not fields:
            continue
        if len(fields) != 1 or not _SIMPLE_RANGE.fullmatch(fields[0].strip()):
            return None
        matches.append((re.sub(r"\s+", "", fields[0]), title))
    if len(matches) != 1:
        return None
    value, title = matches[0]
    return DirectRuleAnswer(
        f"**{name}（{edition} 版）**的施法距离是 **{value}**。\n\n出处：《{edition} 版玩家手册》法术详述。",
        {"docId": doc_id, "titlePath": title, "score": 1.0, "scope": knowledge.SCOPE_GLOBAL},
    )


def _spell_list(edition: str, class_name: str, level: str, school: str | None) -> DirectRuleAnswer | None:
    code, _ = _BOOKS[edition]
    listing = knowledge.search_spell_listing(
        SpellFilter(
            level=knowledge.SPELL_LEVEL_LABELS.index(level),
            class_name=class_name, school=school,
        ),
        source_book=code,
    )
    if not listing.shown or listing.shown != listing.total:
        return None
    body = listing.context.removeprefix(knowledge.CONTEXT_HEADER + "\n")
    return DirectRuleAnswer(
        f"**《{edition} 版玩家手册》{class_name}{level}{school or ''}法术**\n\n{body}",
        listing.to_reference(),
    )


async def find_direct_rule_answer(query: str) -> DirectRuleAnswer | None:
    question = query.strip()
    try:
        range_match = _RANGE_QUERY.fullmatch(question)
        if range_match is not None:
            return await asyncio.to_thread(_spell_range, *range_match.groups())
        list_match = _LIST_QUERY.fullmatch(question)
        if list_match is not None:
            return await asyncio.to_thread(_spell_list, *list_match.groups())
    except (knowledge.CorpusUnavailableError, sqlite3.Error):
        return None
    except RuntimeError as exc:
        if knowledge._sqlite_failure(exc) is None:
            raise
    return None
