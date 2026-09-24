"""模组投喂 txt 解码链（kb-spec §二 / RAG 技术方案 §6.0，排期 D3-R3）。

口径与 D3-R2 corpus 管线**完全一致**（同款口径在 app 内重新实现——红线：
backend/app ⛔ 零 corpus import，corpus/ 是 release 构建期私有工具）：

解码检测链（顺序固定，⛔ 不可调换）：**BOM（EF BB BF）→ utf-8 strict → gb18030
兜底**。⚠️ 禁止 gb18030 优先：其解码极度宽容，会把 utf-8 文件静默解成乱码。

失败口径（红线 5 不静默回退）：双解码都失败时以 ``gb18030 + errors=replace``
保底读出（内容含 U+FFFD），同时 ``failed=True`` 显式计数并列入清单——
**replace 保底只用于「读出并计数列清单」，⛔ 不得当合格语料入库**
（D3-R2 L1 裁定，模组投喂沿用同口径）。

本解码链**仅适用 txt**（docx = zip+XML、pdf = 文本层提取，编码由解析库内部处理）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

#: UTF-8 BOM
UTF8_BOM: Final[bytes] = b"\xef\xbb\xbf"

#: 编码标签（统计与清单用）
ENC_UTF8_SIG: Final[str] = "utf-8-sig"
ENC_UTF8: Final[str] = "utf-8"
ENC_GB18030: Final[str] = "gb18030"
ENC_GB18030_REPLACE: Final[str] = "gb18030-replace"


@dataclass(frozen=True, slots=True)
class DecodeResult:
    """一次解码的结果（``failed=True`` 表示走了 replace 保底，须显式计数、⛔ 不入库）。"""

    text: str
    encoding: str
    failed: bool


def decode_bytes(raw: bytes) -> DecodeResult:
    """按固定检测链解码文件字节：BOM → utf-8 strict → gb18030 → replace 保底。"""
    if raw.startswith(UTF8_BOM):
        return DecodeResult(
            text=raw[len(UTF8_BOM) :].decode("utf-8", errors="replace"),
            encoding=ENC_UTF8_SIG,
            failed=False,
        )
    try:
        return DecodeResult(text=raw.decode("utf-8"), encoding=ENC_UTF8, failed=False)
    except UnicodeDecodeError:
        pass
    try:
        return DecodeResult(
            text=raw.decode("gb18030"), encoding=ENC_GB18030, failed=False
        )
    except UnicodeDecodeError:
        return DecodeResult(
            text=raw.decode("gb18030", errors="replace"),
            encoding=ENC_GB18030_REPLACE,
            failed=True,
        )


__all__ = [
    "ENC_GB18030",
    "ENC_GB18030_REPLACE",
    "ENC_UTF8",
    "ENC_UTF8_SIG",
    "UTF8_BOM",
    "DecodeResult",
    "decode_bytes",
]
