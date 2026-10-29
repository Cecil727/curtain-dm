"""总控台本地取证：只选原文完整区间，不改写事实，不做跨来源去重。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from collections.abc import Sequence

from app.core.rag.chunking import BIG_DOC_THRESHOLD

FULL_REQUEST = re.compile(r"面板|完整.{0,6}(?:数据|数值|能力|职业|词条)|全部(?:数据|数值|能力)|所有(?:数值|能力)|全文|原文|逐字|stat\s*block", re.I)
_DEPENDENCY = re.compile(r"参见|详见|见下|见上|如下|下述|前述|上述|上文|下文|前文|后文|上表|下表|以下规则|以上规则")
_CONTINUATION = re.compile(r"^(?:[*_#\s]*)(?:但|然而|除非|除了|否则|只有|若|如果|当|直到|同时|此外|注意|例外|限制|因此|一旦|该|此|这些)")
MAX_SECTION_CHARACTERS = 2500


@dataclass(frozen=True, slots=True)
class EvidenceSlice:
    text: str
    baseline_characters: int
    mode: str


def requires_full_evidence(query: str) -> bool:
    return bool(FULL_REQUEST.search(query))


def _normalized(text: str) -> tuple[str, list[int]]:
    positions = [index for index, char in enumerate(text) if not char.isspace()]
    return "".join(text[index] for index in positions), positions


def _headings(text: str) -> list[tuple[int, int, int]]:
    """代码围栏中的 # 不作为资料小节。"""
    result = []
    offset = 0
    fence: str | None = None
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        marker = re.match(r"(`{3,}|~{3,})", stripped)
        if marker:
            character = marker[1][0]
            if fence is None:
                fence = character
            elif fence == character:
                fence = None
        elif fence is None:
            heading = re.match(r"^(#{1,6})\s+\S", line)
            if heading:
                result.append((offset, offset + len(line), len(heading[1])))
        offset += len(line)
    return result


def _legacy_body(text: str, chunks: Sequence[tuple[int, str]], ordinals: set[int]) -> str:
    if len(text) <= BIG_DOC_THRESHOLD:
        return text
    low, high = min(ordinals) - 1, max(ordinals) + 1
    return "\n\n".join(content for ordinal, content in chunks if low <= ordinal <= high)


def select_evidence(
    text: str, chunks: Sequence[tuple[int, str]], hit_ordinals: set[int], *, full: bool = False,
) -> EvidenceSlice:
    """短页完整保留；长页取命中邻块对应的原文段落/完整小节。

    映射不可靠或存在跨段指代时保守保留原文/既有上下文。选中区间合并，
    所有条件、骰子、表格、豁免和例外都以原文形式保留，不按关键词删句。
    """
    if not hit_ordinals:
        return EvidenceSlice(text, len(text), "full")
    legacy = _legacy_body(text, chunks, hit_ordinals)
    if full or len(text) <= BIG_DOC_THRESHOLD:
        return EvidenceSlice(text, len(legacy), "full")
    normalized, positions = _normalized(text)
    if not normalized:
        return EvidenceSlice(legacy, len(legacy), "fallback")
    spans: dict[int, tuple[int, int]] = {}
    headings = _headings(text)
    heading_names = {"".join(re.sub(r"^#{1,6}\s+", "", text[start:end]).split())
                     for start, end, _ in headings}
    cursor = 0
    for ordinal, content in chunks:
        candidates = [content]
        if "\n" in content and "".join(content.split("\n", 1)[0].split()) in heading_names:
            # 切块器在后续块重复添加小节标题；正文区间不应包含虚构的重复标题。
            candidates.append(content.split("\n", 1)[1])
        for candidate in candidates:
            needle = "".join(candidate.split())
            if not needle:
                continue
            start = normalized.find(needle, cursor)
            if start < 0:
                continue
            spans[ordinal] = (positions[start], positions[start + len(needle) - 1] + 1)
            cursor = start + 1
            break
    wanted = {ordinal for ordinal, _ in chunks
              if any(abs(ordinal - hit) <= 1 for hit in hit_ordinals)}
    if not wanted.issubset(spans):
        return EvidenceSlice(legacy, len(legacy), "fallback")
    paragraphs = [(match.start(), match.end()) for match in
                  re.finditer(r"\S.*?(?=\n[ \t]*\n|\Z)", text, re.S)]
    if not paragraphs:
        return EvidenceSlice(legacy, len(legacy), "fallback")
    selected: set[int] = set()
    heading_ranges: list[tuple[int, int]] = []
    for ordinal in wanted:
        start, end = spans[ordinal]
        # 命中小节可完整保留时取整节，不从能力的条件/例外中间截断。
        preceding = [index for index, heading in enumerate(headings) if heading[0] <= start]
        if preceding:
            index = preceding[-1]
            section_start, _, depth = headings[index]
            section_end = next((item[0] for item in headings[index + 1:] if item[2] <= depth), len(text))
            if section_end - section_start <= MAX_SECTION_CHARACTERS:
                start, end = section_start, max(end, section_end)
            # 保存祖先标题与其引导段（可能含整节适用条件），不复制兄弟小节。
            heading_ranges.append((headings[index][0], headings[index][1]))
            ancestors = []
            level = depth
            for previous in reversed(headings[:index]):
                if previous[2] < level:
                    ancestors.append(previous)
                    level = previous[2]
            for parent in ancestors:
                next_heading = next((item[0] for item in headings if item[0] > parent[0]), len(text))
                heading_ranges.append((parent[0], next_heading))
        intersecting = [index for index, (a, b) in enumerate(paragraphs) if a < end and b > start]
        for index in intersecting:
            selected.update(range(max(0, index - 1), min(len(paragraphs), index + 2)))
    # 连续的条件/例外段归入证据；不把“但/除非”后面的限定独立丢掉。
    while True:
        added = {index + 1 for index in selected if index + 1 < len(paragraphs)
                 and _CONTINUATION.match(text[slice(*paragraphs[index + 1])])}
        if added.issubset(selected):
            break
        selected.update(added)
    ranges = [paragraphs[index] for index in selected] + heading_ranges
    merged: list[list[int]] = []
    for start, end in sorted(ranges):
        if merged and not text[merged[-1][1]:start].strip():
            merged[-1][1] = max(merged[-1][1], end)
        elif merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    excerpts = [text[start:end] for start, end in merged]
    if any(_DEPENDENCY.search(part) for part in excerpts):
        return EvidenceSlice(text, len(legacy), "dependency-full")
    result = "\n\n（原文中间段落未展示）\n\n".join(excerpts)
    # 完整小节/父级条件可能比旧邻块稍长；准确性优先，不为净收益截断。
    return EvidenceSlice(result, len(legacy), "excerpts" if len(result) < len(legacy) else "expanded")
