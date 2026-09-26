"""prompt 模板加载器（架构文档 §三 ``app/templates/``；排期 D4R1 拍板 #7）。

设计口径：

- 模板 = ``backend/app/templates/<模块>.md``（中文 prompt，与代码逻辑分离）；
- **加载函数带缓存**（``functools.lru_cache``，进程内一次读盘）；
- 占位替换只用标准库字符串替换（``str.replace``）——⛔ 不用 ``str.format``：模板里的
  JSON 示例（``{"narrative": ...}``）会被 ``format`` 当成占位符炸掉；
- 占位符清单**单点登记**：加载时校验模板确实含全部占位符（模板被误改 → 显式报错，
  ⛔ 不静默产出半截 prompt）。登记表分两张：:data:`TEMPLATE_PLACEHOLDERS`（D4R1 冻结，
  ``test_d4r1_contracts.py`` 对其做等值断言、本轮 ⛔ 不动）与
  :data:`D4R2_TEMPLATE_PLACEHOLDERS`（D4R2 新增两模板）；加载 / 渲染统一走合并后的
  **有效登记表** :data:`ALL_TEMPLATE_PLACEHOLDERS`，校验强度完全一致（申报见 D4R2 总结）；
- ⛔ 零新依赖；打包收集（PyInstaller datas）见 ``backend/curtain-backend.spec``。
"""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path
from typing import Final

#: 总控台自由对话模板名（F-01-2）
TEMPLATE_CONSOLE_CHAT: Final[str] = "console_chat"

#: 叙事化重写模板名（F-02-1）
TEMPLATE_DICT_REWRITE: Final[str] = "dict_rewrite"

#: 意图分类模板名（F-01-3 静默前置步，D4R2）
TEMPLATE_INTENT_CLASSIFY: Final[str] = "intent_classify"

#: 兜底自由对话模板名（F-01-3 fallback 路，D4R2）
TEMPLATE_CONSOLE_FALLBACK: Final[str] = "console_fallback"

#: 模板名 → 文件名
TEMPLATE_FILENAMES: Final[dict[str, str]] = {
    TEMPLATE_CONSOLE_CHAT: "console_chat.md",
    TEMPLATE_DICT_REWRITE: "dict_rewrite.md",
    TEMPLATE_INTENT_CLASSIFY: "intent_classify.md",
    TEMPLATE_CONSOLE_FALLBACK: "console_fallback.md",
}

#: 模板名 → 必填占位符（顺序即替换顺序；模板缺失任一占位符 = 显式报错）
TEMPLATE_PLACEHOLDERS: Final[dict[str, tuple[str, ...]]] = {
    TEMPLATE_CONSOLE_CHAT: ("context", "query"),
    TEMPLATE_DICT_REWRITE: ("text", "hint"),
}

#: D4R2 追加模板的占位符登记（**与 D4R1 冻结表分离**：
#: ``test_d4r1_contracts.py`` 对 :data:`TEMPLATE_PLACEHOLDERS` 的等值断言是冻结契约，
#: 本轮 ⛔ 不改该表；新模板登记在此，由 :data:`ALL_TEMPLATE_PLACEHOLDERS` 合并成
#: 有效登记表——加载 / 渲染的校验机制完全一致）。
D4R2_TEMPLATE_PLACEHOLDERS: Final[dict[str, tuple[str, ...]]] = {
    TEMPLATE_INTENT_CLASSIFY: ("query",),
    TEMPLATE_CONSOLE_FALLBACK: ("query",),
}

#: 有效占位符登记表（加载 / 渲染统一入口；D4R1 冻结表 ∪ D4R2 增量表）
ALL_TEMPLATE_PLACEHOLDERS: Final[dict[str, tuple[str, ...]]] = {
    **TEMPLATE_PLACEHOLDERS,
    **D4R2_TEMPLATE_PLACEHOLDERS,
}

#: 打包（PyInstaller onedir）后的模板根；dev 态为 ``backend/app/templates``
_TEMPLATES_PACKAGE_PATH: Final[Path] = (
    Path(__file__).resolve().parents[2] / "templates"
)


class PromptTemplateError(Exception):
    """prompt 模板类错误基类（缺失 / 不可读 / 占位符不全）。"""


class PromptTemplateNotFoundError(PromptTemplateError):
    """模板文件不存在或不可读（⛔ 不静默回退到空 prompt）。"""


class PromptPlaceholderError(PromptTemplateError):
    """模板缺少必填占位符，或渲染时未提供对应取值。"""


def templates_dir() -> Path:
    """返回模板目录（打包态 = PyInstaller 解包目录下的 ``app/templates``）。"""
    frozen_root = getattr(sys, "_MEIPASS", None)
    if isinstance(frozen_root, str) and frozen_root:
        return Path(frozen_root) / "app" / "templates"
    return _TEMPLATES_PACKAGE_PATH


def _template_path(name: str) -> Path:
    """模板名 → 绝对路径（未知模板名即报错，⛔ 不猜文件名）。"""
    filename = TEMPLATE_FILENAMES.get(name)
    if filename is None:
        raise PromptTemplateNotFoundError(f"未知 prompt 模板：{name}")
    return templates_dir() / filename


@lru_cache(maxsize=None)
def load_template(name: str) -> str:
    """读取并缓存模板全文（UTF-8）。

    Args:
        name: :data:`TEMPLATE_FILENAMES` 里的模板名。

    Returns:
        模板全文（保留换行与全部占位符）。

    Raises:
        PromptTemplateNotFoundError: 模板名未知、文件缺失或不可读。
        PromptPlaceholderError: 模板缺少 :data:`TEMPLATE_PLACEHOLDERS` 声明的占位符。
    """
    path = _template_path(name)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PromptTemplateNotFoundError(
            f"prompt 模板缺失或不可读：{name}（{path}）"
        ) from exc
    required = ALL_TEMPLATE_PLACEHOLDERS[name]
    missing = [key for key in required if f"{{{key}}}" not in text]
    if missing:
        raise PromptPlaceholderError(
            f"prompt 模板 {name} 缺少占位符：{'、'.join('{' + key + '}' for key in missing)}"
        )
    return text


def render_template(name: str, **values: str) -> str:
    """渲染模板：把 ``{占位符}`` 替换为给定取值（标准库 ``str.replace``，⛔ 不用 format）。

    Raises:
        PromptTemplateNotFoundError: 见 :func:`load_template`。
        PromptPlaceholderError: 缺少某个占位符的取值，或渲染后仍有占位符残留。
    """
    text = load_template(name)
    for key in ALL_TEMPLATE_PLACEHOLDERS[name]:
        if key not in values:
            raise PromptPlaceholderError(f"渲染 prompt 模板 {name} 时缺少取值：{key}")
        text = text.replace(f"{{{key}}}", values[key])
    leftover = [key for key in ALL_TEMPLATE_PLACEHOLDERS[name] if f"{{{key}}}" in text]
    if leftover:  # pragma: no cover - replace 已覆盖，保底防模板形态漂移
        raise PromptPlaceholderError(
            f"prompt 模板 {name} 渲染后仍残留占位符：{'、'.join(leftover)}"
        )
    return text


__all__ = [
    "ALL_TEMPLATE_PLACEHOLDERS",
    "D4R2_TEMPLATE_PLACEHOLDERS",
    "TEMPLATE_CONSOLE_CHAT",
    "TEMPLATE_CONSOLE_FALLBACK",
    "TEMPLATE_DICT_REWRITE",
    "TEMPLATE_FILENAMES",
    "TEMPLATE_INTENT_CLASSIFY",
    "TEMPLATE_PLACEHOLDERS",
    "PromptPlaceholderError",
    "PromptTemplateError",
    "PromptTemplateNotFoundError",
    "load_template",
    "render_template",
    "templates_dir",
]