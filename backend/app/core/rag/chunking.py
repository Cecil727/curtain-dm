"""
切块定案实现（kb-spec §三 / RAG 技术方案 §3，排期 D3-R1）。

拍板口径：

- chunk 上限 **400 字**（bge-small-zh-v1.5 的 512 token 硬约束，留标题路径余量）；
- 边界优先级：**Markdown 标题行（``#``~``######``）→ 段落（空行）→ 句读硬切**；
- **overlap 40 字，仅对句读硬切产生的跨界块**（语义边界切块不带 overlap）；
- ≤400 字的小词条**不拆**；
- 每 chunk 带 ``title_path``（书 > 章节 > 词条）；文内命中的标题行作为子路径
  追加（``title_path > 小节标题``）；
- small-to-big 阈值：``is_big_aggregate``（>4000 字为大聚合页）。

输入口径：本模块接收**已解码干净的 UTF-8 文本**（gb18030 解码链是 R2 corpus/ 的事）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Final

#: chunk 正文上限（字）
DEFAULT_CHUNK_SIZE: Final[int] = 400

#: 硬切跨界重叠（字，30~50 区间定值，kb-spec §三）
DEFAULT_OVERLAP: Final[int] = 40

#: small-to-big 阈值：正文 >4000 字视为大聚合页（kb-spec §三）
BIG_DOC_THRESHOLD: Final[int] = 4000

#: Markdown 标题行（清洗契约 kb-spec §六.3：h1-h6 转 Markdown）
_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^#{1,6}\s+(\S.*?)\s*$")

#: 段落边界：一个及以上空行
_PARAGRAPH_RE: Final[re.Pattern[str]] = re.compile(r"\n[ \t]*\n+")

#: 句读边界（保留标点尾）
_SENTENCE_RE: Final[re.Pattern[str]] = re.compile(r"[^。！？；!?\n]+[。！？；!?\n]?")

#: 次硬切边界（超长句再按逗号 / 顿号切）
_CLAUSE_RE: Final[re.Pattern[str]] = re.compile(r"[^，、,]+[，、,]?")


@dataclass(frozen=True, slots=True)
class Chunk:
    """一个切块：纯正文（不含 title_path 前缀）+ 元数据。"""

    content: str
    title_path: str | None
    ordinal: int
    meta: dict[str, Any] = field(default_factory=dict)


def is_big_aggregate(text_len_chars: int) -> bool:
    """按正文有效字符数判断大聚合页（>4000 字；⚠️ 不是字节数）。"""
    return text_len_chars > BIG_DOC_THRESHOLD


def _split_sections(text: str) -> list[tuple[str | None, str]]:
    """按 Markdown 标题行切节，返回 ``(标题 | None, 正文)`` 列表。"""
    sections: list[tuple[str | None, str]] = []
    heading: str | None = None
    body_lines: list[str] = []

    def flush() -> None:
        body = "\n".join(body_lines).strip()
        if heading is not None or body:
            sections.append((heading, body))

    for line in text.split("\n"):
        match = _HEADING_RE.match(line)
        if match:
            flush()
            heading = match.group(1)
            body_lines = []
        else:
            body_lines.append(line)
    flush()
    return sections


def _split_long_unit(unit: str, size: int) -> list[str]:
    """单个超上限的句子再按逗号 / 顿号切，仍超长则按字符硬切。"""
    pieces: list[str] = []
    current = ""
    for clause in _CLAUSE_RE.findall(unit):
        if len(clause) > size:
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(
                clause[start : start + size] for start in range(0, len(clause), size)
            )
        elif current and len(current) + len(clause) > size:
            pieces.append(current)
            current = clause
        else:
            current += clause
    if current:
        pieces.append(current)
    return pieces


def _hard_cut(text: str, chunk_size: int, overlap: int, prefix: str) -> list[str]:
    """超长段落句读硬切，跨界块带 ``overlap`` 字重叠。

    为保证「加完重叠后仍 ≤ chunk_size」，打包容量预留 ``overlap`` 字；
    ``prefix``（标题行）作为每个子块的首行，其长度同样计入上限。

    装载宽度恒为 ``max(1, chunk_size - 标题行 - overlap)``（复盘 S6：病态参数下
    ⛔ 不允许出现 ≤0 的装载宽度——0 会让 ``range`` 步长崩溃、负数会静默丢字）。
    """
    head_room = len(prefix) + 1 if prefix else 0
    room = chunk_size - head_room
    # 复盘 S6：overlap ≥ room 的病态参数会把装载宽度压到 ≤0——0 会让 range 步长为 0
    # 直接抛错、负数会让按逗号切片静默丢字；统一 clamp 到 ≥1（正常参数逐字不变）。
    pack_room = max(1, room - overlap)
    units: list[str] = []
    for sentence in _SENTENCE_RE.findall(text):
        if not sentence.strip():
            continue
        if len(sentence) > pack_room:
            units.extend(_split_long_unit(sentence, pack_room))
        else:
            units.append(sentence)

    blocks: list[str] = []
    current = ""
    for unit in units:
        if current and len(current) + len(unit) > pack_room:
            blocks.append(current)
            current = (current[-overlap:] if overlap else "") + unit
        else:
            current += unit
    if current:
        blocks.append(current)
    return [f"{prefix}\n{block}" if prefix else block for block in blocks]


def _section_blocks(
    heading: str | None,
    body: str,
    chunk_size: int,
    overlap: int,
) -> list[str]:
    """单节切块：标题行作首行，段落贪心打包，超长段落句读硬切。"""
    head_line = heading or ""
    paragraphs = [p.strip() for p in _PARAGRAPH_RE.split(body) if p.strip()]

    def compose(lines: list[str]) -> str:
        return "\n".join(([head_line] if head_line else []) + lines)

    blocks: list[str] = []
    current: list[str] = []
    for paragraph in paragraphs:
        if len(compose([paragraph])) > chunk_size:
            if current:
                blocks.append(compose(current))
                current = []
            blocks.extend(_hard_cut(paragraph, chunk_size, overlap, head_line))
        elif current and len(compose([*current, paragraph])) > chunk_size:
            blocks.append(compose(current))
            current = [paragraph]
        else:
            current.append(paragraph)
    if current:
        blocks.append(compose(current))
    return blocks


def chunk_text(
    text: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
    title_path: str | None = None,
) -> list[Chunk]:
    """把干净文本切成若干 :class:`Chunk`（语义边界优先，定案口径见模块 docstring）。

    Args:
        text: 已解码干净的 UTF-8 文本。
        chunk_size: 正文上限（字），默认 400。
        overlap: 硬切跨界重叠（字），默认 40；仅硬切生效。
        title_path: 标题路径（书 > 章节 > 词条），文内小节标题会追加为子路径。

    Returns:
        切块列表；空白文本返回空列表（空壳过滤由入库原语拒绝，见 store.py）。

    Raises:
        ValueError: ``chunk_size`` / ``overlap`` 参数非法。
    """
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size < 1:
        raise ValueError("chunk_size 必须是正整数")
    if (
        isinstance(overlap, bool)
        or not isinstance(overlap, int)
        or not 0 <= overlap < chunk_size
    ):
        raise ValueError("overlap 必须是 [0, chunk_size) 内的整数")

    cleaned = text.strip()
    if not cleaned:
        return []

    chunks: list[Chunk] = []

    def emit(content: str, heading: str | None) -> None:
        path = title_path
        if heading:
            path = f"{title_path} > {heading}" if title_path else heading
        chunks.append(
            Chunk(
                content=content,
                title_path=path,
                ordinal=len(chunks),
                meta={"chunk_index": len(chunks), "heading_path": path},
            )
        )

    # 小词条不拆（kb-spec §三）
    if len(cleaned) <= chunk_size:
        emit(cleaned, None)
        return chunks

    for heading, body in _split_sections(cleaned):
        if not body and heading is not None:
            # 纯标题节（连续标题）：标题本身成块，避免丢失语义
            emit(heading, heading)
            continue
        for block in _section_blocks(heading, body, chunk_size, overlap):
            emit(block, heading)
    return chunks


__all__ = [
    "BIG_DOC_THRESHOLD",
    "DEFAULT_CHUNK_SIZE",
    "DEFAULT_OVERLAP",
    "Chunk",
    "chunk_text",
    "is_big_aggregate",
]
