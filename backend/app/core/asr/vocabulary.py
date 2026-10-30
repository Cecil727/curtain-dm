"""有界术语提示；调用方注入模组词，模型层不读取档案或背诵测试答案。"""
from collections.abc import Callable, Iterable
import unicodedata

MAX_TERMS = 64
MAX_TERM_LENGTH = 32
MAX_PROMPT_TOKENS = 180
PRODUCT_TERMS = (
    "帷幕", "备团", "模组", "总控台", "检定", "豁免", "NPC", "DM", "AC", "HP", "DC",
    "API", "ASR", "RAG", "CPU", "GPU", "Whisper", "OpenViking",
)


def normalize_terms(terms: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for term in terms:
        if not isinstance(term, str):
            continue
        if any(ord(c) < 32 for c in term):
            continue
        term = unicodedata.normalize("NFKC", term).strip()
        if not term or len(term) > MAX_TERM_LENGTH or any(ord(c) < 32 for c in term):
            continue
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            result.append(term)
        if len(result) == MAX_TERMS:
            break
    return result


def build_prompt(terms: Iterable[str], token_count: Callable[[str], int] | None = None) -> str:
    # 包含产品词；保留完整词项，绝不从末端截断而丢掉产品名或半个人名。
    prompt = "简体中文语音。术语："
    for term in normalize_terms((*PRODUCT_TERMS, *terms)):
        candidate = prompt + term + "、"
        if len(candidate) > 180 or (token_count and token_count(candidate.rstrip("、") + "。") > MAX_PROMPT_TOKENS):
            continue
        prompt = candidate
    return prompt.rstrip("、") + "。"
