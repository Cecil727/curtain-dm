"""F-05：真库预设、音乐特征改写、双通道命中数与次级搜索页推荐。"""

import asyncio
import json
import sqlite3
from pathlib import Path
from urllib.parse import quote_plus

from pydantic.alias_generators import to_camel

from app.core import config
from app.core.audio import prompts
from app.core.llm import ERROR_CODE_UPSTREAM_ERROR, LlmClient, LlmError
from app.core.rag import retrieval
from app.db import DB_KIND_AUDIO, db_connect
from app.db.paths import resolve_db_target

# D8R2-R3 裁定：实机探针 completion_tokens=960/1024，推理占预算导致截断竞态。
AUDIO_COMPLETE_MAX_TOKENS = 4096

ERROR_CODE_AUDIO_INVALID = "AUDIO_INVALID"
ERROR_CODE_AUDIO_LIBRARY_NOT_FOUND = "AUDIO_LIBRARY_NOT_FOUND"
FALLBACK_NOTICE = "次级｜可能非免费｜未验证：仅推荐曲名与搜索关键词，不承诺可用性。"
META_KEYS = ("seq", "category", "tag_l2", "tag_sub", "title", "url", "author",
             "plays", "likes", "duration", "features", "query_scene")


class AudioLibraryError(Exception):
    """曲库资产缺失、不可读或损坏。"""


class AudioInvalidError(Exception):
    """类别不在真库预设内。"""


def library_path() -> Path:
    path = resolve_db_target(DB_KIND_AUDIO).path
    if not path.is_file():
        raise AudioLibraryError("曲库未就绪，请重装应用")
    return path


def presets() -> dict:
    """按 documents rowid 首次出现顺序去重派生大类和标签，保留原文。"""
    try:
        path = library_path()
        manifest = json.loads((path.parent.parent / "manifest.json").read_text(encoding="utf-8"))
        library = {key: manifest[key] for key in ("version", "cardTotal", "byCategory", "builtAt")}
        groups: dict[str, list[str]] = {}
        with db_connect(DB_KIND_AUDIO) as conn:
            for row in conn.execute("SELECT meta FROM documents ORDER BY rowid"):
                meta = json.loads(row["meta"])
                category, tag = meta["category"], meta["tag_l2"]
                if not isinstance(category, str) or not isinstance(tag, str):
                    raise ValueError("标签类型异常")
                tags = groups.setdefault(category, [])
                if tag not in tags:
                    tags.append(tag)
        if not groups:
            raise ValueError("曲库没有预设")
        return {"presets": [{"category": category, "tags": tags} for category, tags in groups.items()],
                "library": library}
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        raise AudioLibraryError("曲库未就绪，请重装应用") from exc


def preset_query(category: str, tag_l2: str | None) -> str:
    return f"类别：{category}" + (f"｜二级标签：{tag_l2}" if tag_l2 else "")


def _retrieve(query: str, top_k: int) -> tuple[list[dict], list[retrieval.SearchHit]]:
    """公共 RAG 唯一检索通道；URL 直接来自 documents.meta。"""
    try:
        library_path()
        hits = retrieval.search(query, db_kind=DB_KIND_AUDIO, top_k=top_k)
        if not hits:
            return [], []
        with db_connect(DB_KIND_AUDIO) as conn:
            tracks = []
            for hit in hits:
                row = conn.execute("SELECT meta FROM documents WHERE doc_id=?", (hit.doc_id,)).fetchone()
                meta = json.loads(row["meta"])
                track = {to_camel(key): meta[key] for key in META_KEYS}
                track.update(score=hit.score, channel="hybrid" if len(hit.channels) > 1 else next(iter(hit.channels)))
                tracks.append(track)
        return tracks, hits
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
        raise AudioLibraryError("曲库未就绪，请重装应用") from exc


def retrieve(query: str, top_k: int) -> list[dict]:
    """保留曲目投影入口；编排同时消费原始 hits 的 channels。"""
    return _retrieve(query, top_k)[0]


def build_client() -> LlmClient:
    return LlmClient(config.resolve_endpoint_config("play"), page="play")


async def complete(name: str, request: dict) -> str:
    client = await asyncio.to_thread(build_client)
    chat_messages = await asyncio.to_thread(prompts.messages, name, request)
    outcome = await client.chat(chat_messages, max_tokens=AUDIO_COMPLETE_MAX_TOKENS)
    if outcome.finish_reason == "length":
        outcome = await client.chat(
            chat_messages, max_tokens=3 * AUDIO_COMPLETE_MAX_TOKENS, total_timeout_seconds=240,
        )
        if outcome.finish_reason == "length":
            raise prompts.AudioFormatError("音频生成在救济调用后仍被截断，请稍后重试")
    return outcome.content


async def search(*, category: str, tag_l2: str | None = None,
                 free_text: str | None = None, top_k: int = 5) -> dict:
    available = await asyncio.to_thread(presets)
    if category not in [item["category"] for item in available["presets"]]:
        raise AudioInvalidError("类别不在曲库预设内")
    query = preset_query(category, tag_l2)
    rewrite = None
    if free_text is not None:
        try:
            rewrite = prompts.parse_rewrite(await complete("audio_rewrite", {
                "category": category, "tagL2": tag_l2, "freeText": free_text,
            }))
        except prompts.AudioFormatError as exc:
            raise LlmError(ERROR_CODE_UPSTREAM_ERROR, str(exc)) from exc
        query = rewrite["query"]
    tracks, hits = await asyncio.to_thread(_retrieve, query, top_k)
    min_hybrid_hits = (await asyncio.to_thread(config.load_config)).audio_min_hybrid_hits
    hybrid_hits = sum({"fts", "vec"} <= set(hit.channels) for hit in hits)
    triggered = not hits or hybrid_hits < min_hybrid_hits
    fallback = {"triggered": triggered, "items": [], "notice": None}
    # 无 freeText 时严格零 LLM，双通道不足仍显示次级状态并提示补充描述。
    if triggered:
        fallback["notice"] = FALLBACK_NOTICE
        if free_text is None:
            fallback["notice"] += " 次级推荐暂不可用，请补充音乐描述后检索。"
        else:
            try:
                items = prompts.parse_fallback(await complete("audio_fallback", {
                    "category": category, "tagL2": tag_l2, "freeText": free_text, "query": query,
                }))
                fallback["items"] = [dict(item, searchUrl="https://search.bilibili.com/all?keyword="
                                          + quote_plus(item["keywords"])) for item in items]
            except (LlmError, prompts.AudioFormatError):
                fallback["notice"] += " 次级推荐暂不可用，请稍后重试。"
    return {"tracks": tracks, "fallback": fallback, "rewrite": rewrite}
