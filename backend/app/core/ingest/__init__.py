"""模组投喂解析管线包（排期 D3-R3，F-02-4 ①线：txt/docx/pdf 解析 → 切块 → 向量化入库）。

core 级公共服务，⛔ 不 import fastapi、无 HTTP / 错误码概念；⛔ 零 corpus import
（解码链口径与 D3-R2 corpus 管线一致，在 app 内重新实现）。

组成：

- :mod:`app.core.ingest.decoding`：txt 解码链（BOM → utf-8 strict → gb18030 →
  全失败 replace 保底 + ``failed=True`` 显式计数，⛔ 乱码文本不入库）；
- :mod:`app.core.ingest.parsers`：三格式解析器（统一产出干净 UTF-8 文本；
  失败抛 :class:`IngestParseError`，``category`` 区分解码失败 / 解析失败）；
- :mod:`app.core.ingest.pipeline`：批次编排（清单 → 解析 → 入库 → 源文件归档；
  入库唯一入口 ``register_documents(db_kind="module_kb")``；失败 / 拒绝全部
  显式计数 + 清单留痕）。
"""

from app.core.ingest.decoding import (
    ENC_GB18030,
    ENC_GB18030_REPLACE,
    ENC_UTF8,
    ENC_UTF8_SIG,
    UTF8_BOM,
    DecodeResult,
    decode_bytes,
)
from app.core.ingest.parsers import (
    CATEGORY_DECODE_FAILED,
    CATEGORY_PARSE_FAILED,
    FORMAT_DOCX,
    FORMAT_PDF,
    FORMAT_TXT,
    IngestParseError,
    ParsedDocument,
    parse_docx,
    parse_file,
    parse_pdf,
    parse_txt,
)
from app.core.ingest.pipeline import (
    ARCHIVE_COPIED,
    ARCHIVE_FAILED,
    ARCHIVE_SKIPPED,
    CAT_CONFLICT,
    CAT_DECODE_FAILED,
    CAT_DUPLICATE,
    CAT_EMPTY,
    CAT_INGESTED,
    CAT_MISSING,
    CAT_PARSE_FAILED,
    CAT_SKIPPED,
    CAT_SOURCE_CONFLICT,
    CAT_UNSUPPORTED,
    MAX_BATCH_FILES,
    MODULES_DIRNAME,
    SUPPORTED_EXTENSIONS,
    FileOutcome,
    FilePlanItem,
    IngestPlan,
    ModuleIngestReport,
    build_plan,
    doc_id_for,
    finalize_report,
    ingest_one,
    module_id_for,
    title_path_for,
)

__all__ = [
    "ARCHIVE_COPIED",
    "ARCHIVE_FAILED",
    "ARCHIVE_SKIPPED",
    "CAT_CONFLICT",
    "CAT_DECODE_FAILED",
    "CAT_DUPLICATE",
    "CAT_EMPTY",
    "CAT_INGESTED",
    "CAT_MISSING",
    "CAT_PARSE_FAILED",
    "CAT_SKIPPED",
    "CAT_SOURCE_CONFLICT",
    "CAT_UNSUPPORTED",
    "CATEGORY_DECODE_FAILED",
    "CATEGORY_PARSE_FAILED",
    "ENC_GB18030",
    "ENC_GB18030_REPLACE",
    "ENC_UTF8",
    "ENC_UTF8_SIG",
    "FORMAT_DOCX",
    "FORMAT_PDF",
    "FORMAT_TXT",
    "MAX_BATCH_FILES",
    "MODULES_DIRNAME",
    "SUPPORTED_EXTENSIONS",
    "UTF8_BOM",
    "DecodeResult",
    "FileOutcome",
    "FilePlanItem",
    "IngestParseError",
    "IngestPlan",
    "ModuleIngestReport",
    "ParsedDocument",
    "build_plan",
    "decode_bytes",
    "doc_id_for",
    "finalize_report",
    "ingest_one",
    "module_id_for",
    "parse_docx",
    "parse_file",
    "parse_pdf",
    "parse_txt",
    "title_path_for",
]
