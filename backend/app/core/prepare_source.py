"""备团取证使用已入库原文及其位置，独立于检索用的重叠知识块。"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from app.core.rag.store import DOCS_TABLE
from app.db import db_connect

BATCH_CHARS = 18_000
PASSAGE_CHARS = 2_400
CHARACTER_CHARS = 18_000
SHORT_NAME_NEARBY_PARAGRAPHS = 4
REVISION_ERROR_CODE = "MODULE_REVISION_CHANGED"
_HEADING = re.compile(r"^#{1,6}\s+(.+)$")
_SENTENCE_BREAK = r"(?<=[。！？；!?;])\s*|(?<=\.)\s+"
_SENTENCE = re.compile(_SENTENCE_BREAK + r"|\n+")
_PDF_SENTENCE = re.compile(_SENTENCE_BREAK)
_CJK_LINE_WRAP = re.compile(r"(?<=[\u3400-\u9fff])\s*\n\s*(?=[\u3400-\u9fff])")
_PRIVATE = re.compile(
    r"仅(?:供|限)(?:主持人|DM|GM)|主持人专用|幕后真相|(?:DM|GM)[ -]?only|for the (?:DM|GM) only",
    re.I,
)
_NEGATED = re.compile(
    r"不(?:知道|知晓|知情|清楚|了解)|从未(?:见过|听说|得知)|未(?:曾)?(?:得知|告知)|"
    r"无从得知|瞒着|不得(?:向|告知)|对.{0,24}保密|刻意隐瞒|未被告知|"
    r"\b(?:unaware|unknown to|kept from|hidden from|does not know|doesn't know|never told)\b|"
    r"\bhides?\b.{0,90}\bfrom\b",
    re.I,
)
_EXCLUSIVE = re.compile(r"(?:只有|仅有|唯有|只有\s*|(?<!\w)only\s+)(.{1,60}?)(?:知道|知晓|知情|见过|听见|\bknows?\b|\bsees?\b)", re.I)
_SHORT_NAME = re.compile(r"^([\u3400-\u9fff]{2,8})\s*[·・‧]")
_CONTRAST = re.compile(r"[,，]\s*(?:但|不过|然而|but\b|yet\b)", re.I)


class ModuleRevisionChanged(Exception):
    """本轮使用的文档集合或上一步确认结果已经变化。"""


@dataclass(frozen=True, slots=True)
class Passage:
    id: str
    text: str
    file: str
    paragraph: int
    page: int | None = None
    section: str | None = None

    def position(self) -> dict[str, str | int]:
        position: dict[str, str | int] = {"file": self.file, "paragraph": self.paragraph}
        if self.page is not None:
            position["page"] = self.page
        if self.section is not None:
            position["section"] = self.section
        return position

    def rendered(self) -> str:
        location = f"{self.file} · 第 {self.paragraph} 段"
        if self.page is not None:
            location = f"{self.file} · 第 {self.page} 页 · 第 {self.paragraph} 段"
        if self.section is not None:
            location += f" · {self.section}"
        return f"[{self.id} | {location}]\n{self.text}"


@dataclass(frozen=True, slots=True)
class Snapshot:
    revision: str | None
    passages: tuple[Passage, ...]


def _document_rows(profile: str, module_id: str, *, include_text: bool) -> list:
    projection = "doc_id, title_path, content, meta" if include_text else "doc_id"
    with db_connect("module_kb", profile=profile) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (DOCS_TABLE,)).fetchone() is None:
            return []
        return conn.execute(
            f"SELECT {projection} FROM {DOCS_TABLE} WHERE json_extract(meta, '$.module_id') = ? "
            "ORDER BY doc_id", (module_id,),
        ).fetchall()


def _revision(document_ids: Iterable[str]) -> str:
    return hashlib.sha256("\n".join(document_ids).encode("utf-8")).hexdigest()


def require_current(profile: str, module_id: str, revision: str | None) -> None:
    if revision is not None and revision != _revision(
        row[0] for row in _document_rows(profile, module_id, include_text=False)
    ):
        raise ModuleRevisionChanged("模组原文已更新，请重新提取并确认出场人格。")


def include_revision(snapshot: Snapshot, expected: str | None) -> None:
    if expected is not None and snapshot.revision != expected:
        raise ModuleRevisionChanged("模组原文已更新，请重新提取并确认出场人格。")


def _pages(text: str, spans: list) -> Iterator[tuple[int | None, str]]:
    if spans:
        for number, start, end in spans:
            yield number, text[start:end]
    else:
        yield None, text


def _parts(text: str) -> Iterator[str]:
    # 特长段沿句末或行尾切分，留少量重叠，避免名字和称谓恰好位于切口。
    start = 0
    while len(text) - start > PASSAGE_CHARS:
        end = start + PASSAGE_CHARS
        boundary = max(text.rfind(mark, end - 400, end) for mark in ("\n", "。", "！", "？", ". "))
        if boundary >= 0:
            end = boundary + 1
        yield text[start:end]
        start = end - 120
    if start < len(text):
        yield text[start:]


def _passages(
    file: str, text: str, spans: list, start_id: int,
) -> Iterator[Passage]:
    section = None
    index = start_id
    for page, page_text in _pages(text, spans):
        paragraph = 0
        current: list[str] = []
        for line in page_text.splitlines() + [""]:
            heading = _HEADING.fullmatch(line.strip())
            if (heading or not line.strip()) and current:
                paragraph += 1
                for part in _parts("\n".join(current).strip()):
                    yield Passage(f"S{index}", part, file, paragraph, page, section)
                    index += 1
                current.clear()
            if heading:
                section = heading.group(1)
                # 标题本身也可能含有角色名，必须进入候选覆盖。
                current.append(section)
            elif line.strip():
                current.append(line)
    # 段号为页内段号；无页码的文档按文件顺序计算。


def read_snapshot(profile: str, module_id: str) -> Snapshot:
    rows = _document_rows(profile, module_id, include_text=True)
    passages: list[Passage] = []
    documents = []
    for doc_id, title, content, raw_meta in rows:
        meta = json.loads(raw_meta)
        documents.append((meta.get("source_file") or title or doc_id, doc_id, content, meta))
    for file, _, content, meta in sorted(documents, key=lambda doc: (doc[0].casefold(), doc[1])):
        passages.extend(_passages(file, content, meta.get("pdf_page_spans") or [], len(passages) + 1))
    return Snapshot(_revision(row[0] for row in rows), tuple(passages))


def render(passages: Sequence[Passage], *, locations: bool = True) -> str:
    return "\n\n".join(passage.rendered() if locations else f"[{passage.id}]\n{passage.text}" for passage in passages)


def overview(snapshot: Snapshot) -> list[Passage]:
    """为 0 号卡选取跨全文抽样，避免长篇让后半部完全缺席。"""
    passages = snapshot.passages
    total_chars = sum(len(passage.rendered()) + 2 for passage in passages)
    budget = 90_000
    if total_chars <= budget:
        return list(passages)
    step = (total_chars + budget - 1) // budget
    limit = budget - len(passages[-1].rendered()) - 2
    selected: list[Passage] = []
    for passage in passages[:-1:step]:
        size = len(passage.rendered()) + 2
        if size > limit:
            break
        selected.append(passage)
        limit -= size
    return [*selected, passages[-1]]


def batches(passages: Sequence[Passage]) -> Iterator[list[Passage]]:
    batch: list[Passage] = []
    total = 0
    for passage in passages:
        size = len(passage.rendered()) + 2
        if batch and total + size > BATCH_CHARS:
            yield batch
            batch = []
            total = 0
        batch.append(passage)
        total += size
    if batch:
        yield batch


def normalized_name(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name).casefold()
    return " ".join(_CJK_LINE_WRAP.sub("", normalized).split())


def name_pattern(names: Iterable[str]) -> re.Pattern:
    parts = []
    for name in sorted({normalized_name(value) for value in names if value.strip()}, key=lambda value: (-len(value), value)):
        left = r"(?<![a-z0-9])" if name[0].isascii() and name[0].isalnum() else ""
        right = r"(?![a-z0-9])" if name[-1].isascii() and name[-1].isalnum() else ""
        parts.append(left + re.escape(name) + right)
    return re.compile("|".join(parts) or r"(?!x)x")


def mentions(text: str, name: str) -> bool:
    return bool(name_pattern([name]).search(normalized_name(text)))


def character_sentences(
    snapshot: Snapshot, *, keep_known_clause: bool = False,
) -> Iterator[tuple[Passage, str, str, str | None]]:
    """在角色循环前拆句并规范化，保留原文与出处供后续核验。"""
    for passage in snapshot.passages:
        if _PRIVATE.search(passage.section or ""):
            continue
        splitter = _PDF_SENTENCE if passage.file.lower().endswith(".pdf") else _SENTENCE
        for raw in splitter.split(passage.text):
            sentence = raw.strip()
            if not sentence or _PRIVATE.search(sentence):
                continue
            if _NEGATED.search(sentence):
                # 如“A 知道 X，但不知道 Y”，只保留可逐字取证的前半句。
                clauses = _CONTRAST.split(sentence, maxsplit=1) if keep_known_clause else [sentence]
                if len(clauses) != 2 or _NEGATED.search(clauses[0]) or not _NEGATED.search(clauses[1]):
                    continue
                sentence = clauses[0].rstrip()
            exclusive = _EXCLUSIVE.search(sentence)
            yield passage, sentence, normalized_name(sentence), normalized_name(exclusive.group(1)) if exclusive else None


def short_character_name(character: dict, candidates: Sequence[dict]) -> str | None:
    """从中点复名提取无同名前缀冲突的短称，只用于附近原文。"""
    match = _SHORT_NAME.match(character["name"])
    if not match or character.get("identity"):
        return None
    short = match.group(1)
    if any(normalized_name(name).startswith(short)
           for other in candidates if other is not character
           for name in (other["name"], *(other.get("aliases") or []))):
        return None
    return short


def _nearby_short_name_passages(snapshot: Snapshot, full_name: re.Pattern) -> set[str]:
    nearby: set[str] = set()
    for index, passage in enumerate(snapshot.passages):
        if (_PRIVATE.search(passage.section or "") or _PRIVATE.search(passage.text)
                or not full_name.search(normalized_name(passage.text))):
            continue
        for adjacent in snapshot.passages[index:index + SHORT_NAME_NEARBY_PARAGRAPHS + 1]:
            if ((adjacent.file, adjacent.page, adjacent.section) != (passage.file, passage.page, passage.section)
                    or adjacent.paragraph - passage.paragraph > SHORT_NAME_NEARBY_PARAGRAPHS
                    or _PRIVATE.search(adjacent.text)):
                break
            nearby.add(adjacent.id)
    return nearby


def character_evidence(
    snapshot: Snapshot, character: dict, *,
    sentences: Iterable[tuple[Passage, str, str, str | None]] | None = None,
    short_name: str | None = None,
) -> tuple[list[Passage], bool]:
    """保守保留目标角色直接出现的语句，省去邻近角色及明确标为私密的上下文。"""
    pattern = name_pattern([character["name"], *(character.get("aliases") or [])])
    identity = character.get("identity")
    identity_pattern = name_pattern([identity]) if identity else None
    short_pattern = re.compile(rf"{re.escape(short_name)}(?!\s*[·・‧])") if short_name else None
    short_passages = _nearby_short_name_passages(snapshot, name_pattern([character["name"]])) if short_name else set()
    seen: set[str] = set()
    picked: list[Passage] = []
    size = 0
    truncated = False
    for passage, sentence, normalized, exclusive in (character_sentences(snapshot) if sentences is None else sentences):
        local_short_match = short_pattern if passage.id in short_passages else None
        if sentence in seen or not (pattern.search(normalized) or
                                    (local_short_match and local_short_match.search(normalized))):
            continue
        if identity_pattern is not None and not identity_pattern.search(normalized):
            continue
        if exclusive is not None and not (pattern.search(exclusive) or
                                          (local_short_match and local_short_match.search(exclusive))):
            continue
        excerpt = Passage(f"E{len(picked) + 1}", sentence, passage.file,
                          passage.paragraph, passage.page, passage.section)
        length = len(excerpt.rendered()) + 2
        if size + length > CHARACTER_CHARS:
            truncated = True
            continue
        picked.append(excerpt)
        seen.add(sentence)
        size += length
    return picked, truncated


def find_quote(passages: Sequence[Passage], quote: str, source_id: str | None = None) -> tuple[Passage, str] | None:
    """匹配本次输入中的原文，PDF 自动折行可还原为精确原文。"""
    if not quote.strip():
        return None
    eligible = [passage for passage in passages if source_id is None or source_id == passage.id]
    matches = [(passage, quote) for passage in eligible if quote in passage.text]
    if not matches and len(quote) <= 500:
        compact = "".join(quote.split())
        for passage in eligible:
            if "\n" not in passage.text or not passage.file.lower().endswith(".pdf"):
                continue
            positions = [index for index, char in enumerate(passage.text) if not char.isspace()]
            joined = "".join(passage.text[index] for index in positions)
            start = joined.find(compact)
            if start >= 0:
                original = passage.text[positions[start]:positions[start + len(compact) - 1] + 1]
                if "\n" in original:
                    matches.append((passage, original))
    # 模型省略编号时，只有唯一出处才可自动补全。
    return matches[0] if len(matches) == 1 else None
