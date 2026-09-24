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


def parse_pdf(path: Path) -> ParsedDocument:
    """pdf → 干净文本：pypdf 逐页 ``extract_text()``，页间空行分隔。

    无文本层 / 扫描件 = 空白文本返回（不做 OCR，由管线按空壳显式计数）；
    损坏 / 加密不可读抛 ``parse_failed``。
    """
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        page_count = len(reader.pages)
        pages = [(page.extract_text() or "") for page in reader.pages]
    except IngestParseError:
        raise
    except Exception as exc:  # noqa: BLE001 - 损坏 pdf 统一归类，显式计数不崩任务
        raise IngestParseError(
            CATEGORY_PARSE_FAILED, path.name, f"pdf 解析失败（{type(exc).__name__}）"
        ) from exc
    return ParsedDocument(
        text=_compact_text("\n\n".join(pages)),
        fmt=FORMAT_PDF,
        detail={"page_count": page_count},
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
]
