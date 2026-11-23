"""模组文件三格式解析器（排期 D3-R3，F-02-4 向量化线）：txt / docx / pdf → 干净 UTF-8 文本。

统一产出**干净 UTF-8 文本**，供 :func:`app.core.rag.chunking.chunk_text` 切块：

- **txt**：走 :mod:`app.core.ingest.decoding` 解码链（BOM → utf-8 strict →
  gb18030 → 全失败显式计数）；
- **docx**：python-docx 按文档顺序取**段落 + 表格**文本（不提取图片）；
  Heading 1~6 / 标题 1~6 样式段落转 Markdown 标题行（``#``~``######``），
  由切块层映射为 ``title_path`` 子路径（kb-spec §三「标题行作切块边界」）；
- **pdf**：pypdf 逐页 ``extract_text()``（无文本层 / 扫描件 = 空白文本，
  由管线按**空壳**显式计数，不做 OCR）。

失败口径（红线 5 不静默回退）：损坏 / 不可解析的文件抛
:class:`IngestParseError`（``category`` 区分 ``decode_failed`` / ``parse_failed``），
由管线显式计数并列清单，不静默跳过、不当合格语料入库。

core 层公共服务：不 import fastapi、无 HTTP 概念；零 corpus import。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from app.core.ingest.decoding import decode_bytes

#: 输入格式标识（扩展名白名单唯一定义在 pipeline，本模块只做分派）
FORMAT_TXT: Final[str] = "txt"
FORMAT_DOCX: Final[str] = "docx"
FORMAT_PDF: Final[str] = "pdf"

#: 失败类别：txt 解码链全失败
CATEGORY_DECODE_FAILED: Final[str] = "decode_failed"

#: 失败类别：docx / pdf 解析异常（损坏、加密、结构非法等）
CATEGORY_PARSE_FAILED: Final[str] = "parse_failed"

#: docx 标题样式名（英文 Word 存 "Heading N"，中文 Word 存 "标题 N"；内置样式名大小写不敏感）
_HEADING_STYLE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:heading|标题)\s*([1-6])$", re.IGNORECASE
)

#: docx 文档标题样式（"Title" / "标题"）→ 视为一级标题
_TITLE_STYLE_RE: Final[re.Pattern[str]] = re.compile(r"^(?:title|标题)$", re.IGNORECASE)

#: 连续空行压缩（清洗口径：保留段落边界，3+ 换行压成 1 个空行）
_BLANK_RUN_RE: Final[re.Pattern[str]] = re.compile(r"\n{3,}")
#: PDF 附录标题行（独立短行；D7R0.5 包B，真件实证：茶会模组 p11/p12/p13 三条）
_PDF_APPENDIX_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^附录\s*[A-Za-z0-9一二三四五六七八九十]+\s*[：:．.、]?\s*\S{0,30}$"
)
#: PDF 章/回标题行（独立短行；真件无样本，合成用例锁定）
_PDF_CHAPTER_HEADING_RE: Final[re.Pattern[str]] = re.compile(
    r"^第\s*[一二三四五六七八九十百0-9]+\s*[章回]\s*[：:．.、]?\s*\S{0,30}$"
)
#: 标题行升格的行长上限（防正文长句误升格；真件实证附录行 7~9 字）
_PDF_HEADING_MAX_LEN: Final[int] = 40
_COLUMN_GAP = re.compile(r"(?<=\S) {6,}(?=\S)")
_INLINE_HEADING_PUNCTUATION = re.compile(r"[。！？；：，,.!?;:\n\t]")


def synthesize_pdf_headings(text: str) -> tuple[str, int]:
    """PDF 平文本标题合成（D7R0.5 包B B1）：独立短行命中标题族 → 升格 Markdown 二级标题。

    逐行扫描：行 strip 后命中标题族、行长 ≤ 上限、且不以 # 开头时升格。
    返回 (新文本, 升格行数)。纯函数零 I/O；空文本原样返回 (text, 0)。
    行序与未命中行内容保持原样。
    """
    if not text:
        return text, 0
    lines = text.splitlines(keepends=True)
    count = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if (
            len(stripped) <= _PDF_HEADING_MAX_LEN
            and not stripped.startswith("#")
            and (_PDF_APPENDIX_HEADING_RE.fullmatch(stripped)
                 or _PDF_CHAPTER_HEADING_RE.fullmatch(stripped))
        ):
            ending = line[len(line.rstrip("\r\n")):]
            lines[index] = "## " + stripped + ending
            count += 1
    return "".join(lines), count


class IngestParseError(Exception):
    """模组文件解析失败（``category`` 供管线显式计数分类；消息只带原因与文件名）。"""

    def __init__(self, category: str, filename: str, reason: str) -> None:
        super().__init__(f"{filename}：{reason}")
        self.category = category
        self.filename = filename
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """一个解析完成的模组文件（干净 UTF-8 文本 + 格式 + 解析侧细节）。"""

    text: str
    fmt: str
    detail: dict[str, Any] = field(default_factory=dict)


def _compact_text(text: str) -> str:
    """清洗：换行符归一、行尾空白 strip、压缩连续空行（保留段落边界供切块）。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    return _BLANK_RUN_RE.sub("\n\n", "\n".join(lines)).strip()


def parse_txt(path: Path) -> ParsedDocument:
    """txt → 干净文本（解码链；全失败抛 ``decode_failed``，乱码文本不入库）。"""
    decoded = decode_bytes(path.read_bytes())
    if decoded.failed:
        raise IngestParseError(
            CATEGORY_DECODE_FAILED,
            path.name,
            "解码链全失败（utf-8 与 gb18030 均不可解，乱码文本不入库）",
        )
    return ParsedDocument(
        text=_compact_text(decoded.text),
        fmt=FORMAT_TXT,
        detail={"source_encoding": decoded.encoding},
    )


def _docx_heading_level(style_name: str | None) -> int | None:
    """段落样式名 → 标题层级（1~6）；非标题样式返回 ``None``。"""
    if not style_name:
        return None
    normalized = style_name.strip()
    match = _HEADING_STYLE_RE.match(normalized)
    if match:
        return int(match.group(1))
    if _TITLE_STYLE_RE.match(normalized):
        return 1
    return None


def parse_docx(path: Path) -> ParsedDocument:
    """docx → 干净文本：段落 + 表格按文档顺序提取；Heading 样式转 Markdown 标题行。

    不提取图片（绘图 / 嵌入对象整块跳过）。损坏文件（非 zip / XML 非法）
    抛 ``parse_failed``。
    """
    try:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        document = docx.Document(str(path))
        blocks: list[str] = []
        heading_count = 0
        table_count = 0
        for child in document.element.body.iterchildren():
            if child.tag.endswith("}p"):
                paragraph = Paragraph(child, document)
                text = paragraph.text.strip()
                if not text:
                    continue
                level = _docx_heading_level(
                    paragraph.style.name if paragraph.style is not None else None
                )
                if level is None and len(text) <= 30 and not _INLINE_HEADING_PUNCTUATION.search(text):
                    runs = [run for run in paragraph.runs if run.text.strip()]
                    if runs and all(run.bold is True for run in runs):
                        level = 2
                if level is not None:
                    heading_count += 1
                    blocks.append(f"{'#' * level} {text}")
                else:
                    blocks.append(text)
            elif child.tag.endswith("}tbl"):
                table = Table(child, document)
                rows = [
                    " | ".join(cell.text.strip() for cell in row.cells if cell.text.strip())
                    for row in table.rows
                ]
                rows = [row for row in rows if row]
                if rows:
                    table_count += 1
                    blocks.extend(rows)
    except IngestParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - 损坏 docx 统一归类，显式计数不崩任务
        raise IngestParseError(
            CATEGORY_PARSE_FAILED, path.name, f"docx 解析失败（{type(exc).__name__}）"
        ) from exc
    return ParsedDocument(
        text=_compact_text("\n\n".join(blocks)),
        fmt=FORMAT_DOCX,
        detail={"heading_count": heading_count, "table_count": table_count},
    )


def _pdf_page_text(page: Any) -> str:
    plain = page.extract_text() or ""
    if not plain.strip():
        return ""
    try:
        layout = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False)
    except (ValueError, TypeError, KeyError):
        return plain
    lines = [line for line in layout.splitlines() if line.strip()]
    width = max(map(len, lines), default=0)
    # 只在多行共享一条明确的栏边界时，按左栏、右栏还原阅读顺序。
    starts = Counter(gap.end() for line in lines for gap in _COLUMN_GAP.finditer(line)
                     if width * 0.33 <= gap.end() <= width * 0.75)
    if not starts:
        return plain
    column, count = starts.most_common(1)[0]
    if count < 2 or count * 2 < len(lines):
        return plain
    output: list[str] = []
    left: list[str] = []
    right: list[str] = []
    for line in lines:
        gap = next((gap for gap in _COLUMN_GAP.finditer(line) if gap.end() == column), None)
        if gap is not None:
            left.append(line[:gap.start()].strip())
            right.append(line[gap.end():].strip())
        elif len(line) <= column:
            left.append(line.strip())
        elif not line[:column].strip():
            right.append(line.strip())
        else:
            output.extend("\n".join(part) for part in (left, right) if part)
            left.clear()
            right.clear()
            output.append(line.strip())
    output.extend("\n".join(part) for part in (left, right) if part)
    ordered = "\n\n".join(output)
    # layout 模式可能忽略旋转文字或改变某些字形。字形集合改变时沿用原提取。
    return ordered if Counter(re.sub(r"\s+", "", ordered)) == Counter(re.sub(r"\s+", "", plain)) else plain


def parse_pdf(path: Path) -> ParsedDocument:
    """pdf → 干净文本：pypdf 逐页 ``extract_text()``，页间空行分隔。

    无文本层 / 扫描件 = 空白文本返回（不做 OCR，由管线按空壳显式计数）；
    损坏 / 加密不可读抛 ``parse_failed``。
    清洗后合成独立短行附录 / 章回标题为 Markdown 二级标题，并记录升格数。
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        page_count = len(reader.pages)
        pages = [_pdf_page_text(page) for page in reader.pages]
    except IngestParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - 损坏 pdf 统一归类，显式计数不崩任务
        raise IngestParseError(
            CATEGORY_PARSE_FAILED, path.name, f"pdf 解析失败（{type(exc).__name__}）"
        ) from exc
    parts: list[str] = []
    spans: list[list[int]] = []
    heading_count = 0
    offset = 0
    for number, page in enumerate(pages, 1):
        body, count = synthesize_pdf_headings(_compact_text(page))
        if not body:
            continue
        if parts:
            offset += 2
        parts.append(body)
        spans.append([number, offset, offset + len(body)])
        offset += len(body)
        heading_count += count
    return ParsedDocument(
        text="\n\n".join(parts),
        fmt=FORMAT_PDF,
        detail={"page_count": page_count, "headings_synthesized": heading_count, "pdf_page_spans": spans},
    )


def parse_file(path: Path, fmt: str) -> ParsedDocument:
    """按格式分派解析（白名单过滤在管线层；未知格式属编程错误）。"""
    if fmt == FORMAT_TXT:
        return parse_txt(path)
    if fmt == FORMAT_DOCX:
        return parse_docx(path)
    if fmt == FORMAT_PDF:
        return parse_pdf(path)
    raise ValueError(f"未知输入格式：{fmt}（支持：txt / docx / pdf）")


__all__ = [
    "CATEGORY_DECODE_FAILED",
    "CATEGORY_PARSE_FAILED",
    "FORMAT_DOCX",
    "FORMAT_PDF",
    "FORMAT_TXT",
    "IngestParseError",
    "ParsedDocument",
    "parse_docx",
    "parse_file",
    "parse_pdf",
    "parse_txt",
    "synthesize_pdf_headings",
]
