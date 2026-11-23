"""HTML 清洗（kb-spec §六 / RAG 技术方案 §2.5.2，排期 D3-R2）。

bs4 + lxml 把已解码的 HTML 文本转成**干净 Markdown 文本**：

- 去 ``head`` / ``script`` / ``style`` / ``nav`` / ``footer``；
- ``h1``~``h6`` 转 Markdown 标题行（``#``~``######``），供 core/rag
  :func:`chunk_text` 作语义边界（标题层级 → title_path 子路径）；
- 表格保留为「行 = 一行、单元格两空格分隔」的文本结构（spell_meta 的结构化解析
  走 :mod:`corpus.navparse` 直接读 DOM，不经过本文本）；
- 相邻重复标题去重（「梭螺鱼人 梭螺鱼人 Triton」→「梭螺鱼人 Triton」，kb-spec
  §六.3 清洗契约；中英文名对本身必须保留，⛔ 不得删英文名）；
- 压实空白 / 空行；全文统一 UTF-8。

语言标记（kb-spec §四 ``lang`` 字段）：启发式 zh / en / mixed——未翻译页
（纯英文正文）保留入库标 ``en``，由 FTS5/BM25 兜底召回，⛔ 不做机翻。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from bs4 import BeautifulSoup, NavigableString, Tag

#: 整棵移除的标签
_REMOVABLE_TAGS: Final[tuple[str, ...]] = ("script", "style", "nav", "footer", "head")

#: 块级标签（内容前后各补一个段落边界）
_BLOCK_TAGS: Final[frozenset[str]] = frozenset(
    {
        "p", "div", "li", "ul", "ol", "dl", "dt", "dd", "table", "blockquote",
        "section", "article", "main", "aside", "form", "fieldset", "pre", "hr",
    }
)

#: 标题标签 → 层级
_HEADING_LEVELS: Final[dict[str, int]] = {
    f"h{level}": level for level in range(1, 7)
}

_MULTI_NEWLINE_RE: Final[re.Pattern[str]] = re.compile(r"\n{3,}")
_TRAILING_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"[ \t]+\n")
_CJK_RE: Final[re.Pattern[str]] = re.compile(r"[一-鿿]")
_LATIN_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]")
_NON_CONTENT_RE: Final[re.Pattern[str]] = re.compile(r"[\s#*]+")


@dataclass(frozen=True, slots=True)
class CleanResult:
    """清洗产出：Markdown 文本 + 正文有效字符数（空壳判定）+ 语言标记。"""

    markdown: str
    text_len: int
    lang: str


def _dedup_repeated(text: str) -> str:
    """相邻重复片段去重：连续重复词折叠 + 整串左右两半相同折半。"""
    collapsed = text.strip()
    if not collapsed:
        return collapsed
    half, remainder = divmod(len(collapsed), 2)
    if remainder == 0 and half > 0 and collapsed[:half] == collapsed[half:]:
        collapsed = collapsed[:half]
    tokens = collapsed.split()
    deduped = [token for index, token in enumerate(tokens) if index == 0 or token != tokens[index - 1]]
    return " ".join(deduped)


def _serialize(node: Tag | NavigableString, out: list[str]) -> None:
    """递归序列化 DOM：标题转 Markdown、块级补段落边界、表格行展平。"""
    if isinstance(node, NavigableString):
        out.append(str(node))
        return
    name = (node.name or "").lower()
    if name in _HEADING_LEVELS:
        heading = _dedup_repeated(node.get_text(" ", strip=True))
        if heading:
            out.append("\n\n" + "#" * _HEADING_LEVELS[name] + " " + heading + "\n\n")
        return
    if name == "br":
        out.append("\n")
        return
    if name == "tr":
        cells = [
            cell.get_text(" ", strip=True)
            for cell in node.find_all(["td", "th"], recursive=False)
        ]
        line = "  ".join(cell for cell in cells if cell)
        if line:
            out.append("\n" + line + "\n")
        return
    if name in _BLOCK_TAGS:
        out.append("\n\n")
        for child in node.children:
            _serialize(child, out)
        out.append("\n\n")
        return
    for child in node.children:
        _serialize(child, out)


def detect_lang(text: str) -> str:
    """启发式语言标记：CJK 占比 ≥50% 为 zh，无 CJK 为 en，其余 mixed。"""
    cjk = len(_CJK_RE.findall(text))
    latin = len(_LATIN_RE.findall(text))
    if cjk == 0:
        return "en" if latin > 0 else "mixed"
    return "zh" if cjk >= latin else "mixed"


def html_to_markdown(html_text: str) -> CleanResult:
    """已解码 HTML → 干净 Markdown（清洗契约见模块 docstring）。"""
    # CHM 导出常为 CRLF。统一输入换行，避免回车混入切块而改变向量。
    normalized = html_text.replace("\r\n", "\n").replace("\r", "\n")
    soup = BeautifulSoup(normalized, "lxml")
    for tag in soup(list(_REMOVABLE_TAGS)):
        tag.decompose()
    out: list[str] = []
    body = soup.body if soup.body is not None else soup
    for child in body.children:
        _serialize(child, out)
    text = "".join(out)
    text = _TRAILING_SPACE_RE.sub("\n", text)
    text = _MULTI_NEWLINE_RE.sub("\n\n", text).strip()
    text_len = len(_NON_CONTENT_RE.sub("", text))
    return CleanResult(markdown=text, text_len=text_len, lang=detect_lang(text))


__all__ = ["CleanResult", "detect_lang", "html_to_markdown"]
