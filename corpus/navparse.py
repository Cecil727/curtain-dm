"""导航页判定分流与三张结构化表解析（kb-spec §六之二，排期 D3-R2）。

判定口径（**按页面特征不按文件夹**，与勘察脚本 ``curtain_index_survey.py``
参照实现对齐）：

- **纯导航页**：链接文本占比 > 90% 且链接数 ≥ 10 → 不喂向量库，解析为
  ``alias_table`` / ``nav_edges``；
- **混合型大全页**：链接占比 40%~70% 且链接 ≥ 100 → 正文照常切块入库 +
  表格并行结构化解析（``spell_meta``）；
- **内容页**：其余（含 ``速查/资源简写.htm`` 这类 0 链接纯内容页）→ 照常入向量库，
  ⛔ 这就是不能按文件夹一刀切实证。

链接文本形态（勘察实测）：``学派 - 中文名English Name``，学派前缀可选；
``<sup>XGE</sup>`` 来源书标记跟在 ``<a>`` 后。href 形态 = 相对语料根路径 +
``#锚点``（勘察实测 99.7% 可达；断链仍落库标 ``reachable=0``，⛔ 不静默丢弃）。
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from typing import Final, Literal
from urllib.parse import unquote

from bs4 import BeautifulSoup, Tag

from app.db import AliasEntry, NavEdgeEntry, SpellMetaEntry

PageKind = Literal["nav", "hybrid", "content"]

#: 判定阈值（kb-spec §六之二）
NAV_MIN_LINKS: Final[int] = 10
NAV_RATIO: Final[float] = 0.90
HYBRID_MIN_LINKS: Final[int] = 100
HYBRID_RATIO_LOW: Final[float] = 0.40
HYBRID_RATIO_HIGH: Final[float] = 0.70

_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")

#: 学派前缀（2~4 个汉字 + 分隔符），如「塑能 - 」「死灵 - 」
_SCHOOL_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^([一-鿿]{2,4})\s*[-–—]\s*(.+)$"
)

#: 中文名 + 英文名切分（英文名 = 尾部拉丁段）
_ZH_EN_RE: Final[re.Pattern[str]] = re.compile(
    r"^(.+?)\s*([A-Za-z][A-Za-z0-9'’\-–—&().,/ ]*)$"
)

_EXTERNAL_PREFIXES: Final[tuple[str, ...]] = (
    "http://", "https://", "mailto:", "javascript:", "#",
)

#: spell_meta 表头识别签名（万法大全表格）
_SPELL_HEADER_REQUIRED: Final[frozenset[str]] = frozenset({"法术名", "环阶", "学派"})

#: 表格列名 → SpellMetaEntry 字段
_SPELL_COLUMNS: Final[dict[str, str]] = {
    "法术名": "name",
    "环阶": "level",
    "学派": "school",
    "职业": "classes",
    "时间": "casting_time",
    "言语": "verbal",
    "姿势": "somatic",
    "材料": "material",
    "仪式": "ritual",
    "专注": "concentration",
    "来源": "source_book",
}

#: 成分 / 标志列中视为「假」的取值（其余非空取值视为真）
_FALSE_TOKENS: Final[frozenset[str]] = frozenset({"", "×", "-", "—", "否"})


@dataclass(frozen=True, slots=True)
class PageClass:
    """导航页判定结果（占比与链接数一并保留供统计汇报）。"""

    kind: PageKind
    link_ratio: float
    link_count: int


@dataclass(frozen=True, slots=True)
class ResolvedHref:
    """一条内部 href 的解析结果（外部链接 / 空 href 不进入本结构）。"""

    target_rel_path: str
    anchor: str | None
    reachable: bool


def parse_soup(html_text: str) -> BeautifulSoup:
    """解析 HTML 为 bs4 树（lxml 解析器；导航判定与清洗各自持有独立树）。"""
    return BeautifulSoup(html_text, "lxml")


def _visible_len(text: str) -> int:
    return len(_WHITESPACE_RE.sub("", text))


def classify_page(soup: BeautifulSoup) -> PageClass:
    """按页面特征判定导航 / 混合 / 内容页（阈值见模块常量）。"""
    links = soup.find_all("a", href=True)
    body_len = _visible_len(soup.get_text())
    link_text_len = sum(_visible_len(a.get_text()) for a in links)
    ratio = link_text_len / max(1, body_len)
    count = len(links)
    if count >= NAV_MIN_LINKS and ratio > NAV_RATIO:
        return PageClass(kind="nav", link_ratio=ratio, link_count=count)
    if count >= HYBRID_MIN_LINKS and HYBRID_RATIO_LOW <= ratio <= HYBRID_RATIO_HIGH:
        return PageClass(kind="hybrid", link_ratio=ratio, link_count=count)
    return PageClass(kind="content", link_ratio=ratio, link_count=count)


def split_zh_en(text: str) -> tuple[str, str | None]:
    """把「中文名English Name」形态切成（中文名, 英文名）；无英文段时英文为 None。"""
    cleaned = text.strip()
    if not cleaned:
        return "", None
    match = _ZH_EN_RE.match(cleaned)
    if match is None:
        return cleaned, None
    zh_name = match.group(1).strip(" -–—")
    en_name = match.group(2).strip()
    if not zh_name or not en_name:
        return cleaned, None
    return zh_name, en_name


def resolve_href(
    href: str,
    source_rel_path: str,
    known_files: frozenset[str],
) -> ResolvedHref | None:
    """解析一条 href：外部链接 / 纯锚点返回 ``None``；内部链接归一为 posix 相对路径。

    解析顺序：先按**相对语料根**（勘察实测主形态），再退回按页面所在目录相对；
    两者都不命中既有文件集时按根相对路径落库并标 ``reachable=False``。
    ``known_files`` 为全语料文件的 casefold 后 posix 相对路径集合。
    """
    cleaned = href.strip()
    if not cleaned or cleaned.lower().startswith(_EXTERNAL_PREFIXES):
        return None
    path_part, sep, raw_anchor = cleaned.partition("#")
    path_part = unquote(path_part).replace("\\", "/").lstrip("/").strip()
    if not path_part:
        return None
    anchor = unquote(raw_anchor) if sep and raw_anchor else None

    root_candidate = posixpath.normpath(path_part)
    if root_candidate.casefold() in known_files:
        return ResolvedHref(root_candidate, anchor, True)
    page_candidate = posixpath.normpath(
        posixpath.join(posixpath.dirname(source_rel_path), path_part)
    )
    if page_candidate.casefold() in known_files:
        return ResolvedHref(page_candidate, anchor, True)
    return ResolvedHref(root_candidate, anchor, False)


def _next_sup_text(anchor_tag: Tag) -> str | None:
    """取紧跟在 <a> 后的 <sup> 来源书标记（如 XGE / TCE），没有返回 None。"""
    sibling = anchor_tag.next_sibling
    if isinstance(sibling, Tag) and sibling.name == "sup":
        text = sibling.get_text(strip=True)
        return text or None
    return None


def parse_aliases(
    soup: BeautifulSoup,
    source_rel_path: str,
    known_files: frozenset[str],
) -> list[AliasEntry]:
    """把导航页链接文本解析为别名记录（中文名 ↔ 英文名 ↔ 学派 ↔ 目标 + 锚点）。"""
    entries: list[AliasEntry] = []
    for anchor_tag in soup.find_all("a", href=True):
        resolved = resolve_href(anchor_tag["href"], source_rel_path, known_files)
        if resolved is None:
            continue
        text = anchor_tag.get_text(strip=True)
        if not text:
            continue
        school: str | None = None
        rest = text
        school_match = _SCHOOL_PREFIX_RE.match(text)
        if school_match is not None:
            school = school_match.group(1)
            rest = school_match.group(2)
        zh_name, en_name = split_zh_en(rest)
        if not zh_name:
            continue
        entries.append(
            AliasEntry(
                zh_name=zh_name,
                en_name=en_name,
                school=school,
                source_book=_next_sup_text(anchor_tag),
                target_rel_path=resolved.target_rel_path,
                anchor=resolved.anchor,
                source_rel_path=source_rel_path,
            )
        )
    return entries


def parse_nav_edges(
    soup: BeautifulSoup,
    source_rel_path: str,
    known_files: frozenset[str],
) -> list[NavEdgeEntry]:
    """把导航页全部内部 href 解析为 doc→doc 跳转边（断链保留，reachable=False）。"""
    entries: list[NavEdgeEntry] = []
    for anchor_tag in soup.find_all("a", href=True):
        resolved = resolve_href(anchor_tag["href"], source_rel_path, known_files)
        if resolved is None:
            continue
        entries.append(
            NavEdgeEntry(
                source_rel_path=source_rel_path,
                target_rel_path=resolved.target_rel_path,
                anchor=resolved.anchor,
                link_text=anchor_tag.get_text(strip=True) or None,
                reachable=resolved.reachable,
            )
        )
    return entries


def _row_cells(row: Tag) -> list[Tag]:
    """取表格行的直接单元格（td / th）。"""
    return row.find_all(["td", "th"], recursive=False)


def parse_spell_tables(
    soup: BeautifulSoup,
    source_rel_path: str,
    known_files: frozenset[str],
) -> list[SpellMetaEntry]:
    """解析万法大全形态的法术属性表（表头含 法术名 / 环阶 / 学派 即命中）。

    列位按表头文本映射（⛔ 不硬编码列序）；首列单元格内的 ``<a>`` 提供目标
    rel_path 与锚点。非签名表头的表格跳过（数量计入管线统计）。
    """
    entries: list[SpellMetaEntry] = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        header_texts = [cell.get_text(strip=True) for cell in _row_cells(rows[0])]
        if not _SPELL_HEADER_REQUIRED.issubset(set(header_texts)):
            continue
        column_map = {
            index: _SPELL_COLUMNS[text]
            for index, text in enumerate(header_texts)
            if text in _SPELL_COLUMNS
        }

        def cell_text(cells: list[Tag], field: str) -> str | None:
            for index, mapped in column_map.items():
                if mapped == field and index < len(cells):
                    return cells[index].get_text(strip=True) or None
            return None

        def cell_flag(cells: list[Tag], field: str) -> bool:
            value = cell_text(cells, field)
            return value is not None and value not in _FALSE_TOKENS

        for row in rows[1:]:
            cells = _row_cells(row)
            if not cells:
                continue
            name_cell = cells[0]
            zh_name, en_name = split_zh_en(name_cell.get_text(strip=True))
            if not zh_name:
                continue
            link = name_cell.find("a", href=True)
            target: str | None = None
            anchor: str | None = None
            if link is not None:
                resolved = resolve_href(link["href"], source_rel_path, known_files)
                if resolved is not None:
                    target = resolved.target_rel_path
                    anchor = resolved.anchor
            entries.append(
                SpellMetaEntry(
                    zh_name=zh_name,
                    en_name=en_name,
                    level=cell_text(cells, "level"),
                    school=cell_text(cells, "school"),
                    classes=cell_text(cells, "classes"),
                    casting_time=cell_text(cells, "casting_time"),
                    component_verbal=cell_flag(cells, "verbal"),
                    component_somatic=cell_flag(cells, "somatic"),
                    component_material=cell_flag(cells, "material"),
                    ritual=cell_flag(cells, "ritual"),
                    concentration=cell_flag(cells, "concentration"),
                    source_book=cell_text(cells, "source_book"),
                    target_rel_path=target,
                    anchor=anchor,
                    source_rel_path=source_rel_path,
                )
            )
    return entries


__all__ = [
    "HYBRID_MIN_LINKS",
    "HYBRID_RATIO_HIGH",
    "HYBRID_RATIO_LOW",
    "NAV_MIN_LINKS",
    "NAV_RATIO",
    "PageClass",
    "PageKind",
    "ResolvedHref",
    "classify_page",
    "parse_aliases",
    "parse_nav_edges",
    "parse_soup",
    "parse_spell_tables",
    "resolve_href",
    "split_zh_en",
]
