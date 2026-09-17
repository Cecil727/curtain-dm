"""R3 一次性 LIVE 实测：真 key 流式对话（含 thinking）+ 假 key / 未配置探活（非常驻进程）。

用途：给排期验收门提供证据——「真 key 流式对话通；假 key probe 秒级返回明确错误」，
并（R3 新增）为 **PRD v2.11「思维链可见性」的契约层**取证（thinking 事件）。

做法（架构文档 §4.2 的 core 层能力实测，不经过任何 HTTP 端点）：

1. 真 key 流式对话：进程内直调 ``LlmClient.chat_stream``，统计 ``token`` 事件条数，
   断言收到 ``done`` 终止事件并打印 ``finishReason`` / ``usage``；
2. 假 key probe：用一段明显无效的假凭据调 ``LlmClient.probe``，断言
   ``LLM_INVALID_KEY`` 且耗时 < 8s（秒级明确错误）；
3. 未配置 probe：端点配置为 ``None`` / 缺 Key 两种形态，断言 ``LLM_NOT_CONFIGURED``；
4. **真 key thinking 事件（R3 新增）**：同一条真 key 流上断言 ``thinking`` delta ≥ 1 条、
   首条 ``thinking`` **先于**首条 ``token``、终局为 ``done{finishReason:"stop"}``
   （推理型模型 ``reasoning_content`` → ``content`` 的实测证据）。

Key 读取顺序（明文不出现在脚本代码 / 仓库文件 / stdout）：

1. 环境变量 ``CURTAIN_LLM_API_KEY``；
2. 仓库外文件 ``C:\\Users\\shiyaolin\\.openclaw\\workspace\\Curtain\\test_APIKey.txt``
   （只读；本脚本是唯一允许读仓库外路径的例外）。

输出只打印 ``has_key=true`` 与前后 4 位掩码（``mask_secret``），任何分支都不打印明文
（思维链内容同样只统计条数与顺序，不打印全文）。

可选环境变量覆盖（显式覆盖，不是静默回退）：``CURTAIN_LLM_BASE_URL`` /
``CURTAIN_LLM_MODEL``；缺省用 PRD §1.5 预制默认值（DeepSeek + deepseek-flash）。

用法（cwd = 仓库根或 backend/，两者等价）::

    backend\\.venv\\Scripts\\python.exe backend\\scripts\\live_llm_check.py

退出码：``0`` 全通过 / ``1`` 有段失败 / ``2`` 未找到可用 Key（段 1·2·4 跳过）。
"""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

# backend/ 目录（本文件位于 backend/scripts/ 下）；同时用作 import 根
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core import config as config_core  # noqa: E402 - sys.path 注入后再导入
from app.core.llm import (  # noqa: E402 - 同上
    ERROR_CODE_INVALID_KEY,
    ERROR_CODE_NETWORK_ERROR,
    ERROR_CODE_NOT_CONFIGURED,
    FINISH_REASON_STOP,
    PROBE_TOTAL_TIMEOUT_SECONDS,
    LlmClient,
    LlmStreamEvent,
    mask_secret,
)

# 真 key 环境变量名
KEY_ENV_VAR = "CURTAIN_LLM_API_KEY"

# 仓库外 Key 文件（只读例外；内容永不打印、永不入库）
KEY_FILE_PATH = Path(r"C:\Users\shiyaolin\.openclaw\workspace\Curtain\test_APIKey.txt")

# 明显无效的假凭据（形态合法但绝不会被上游接受）
FAKE_KEY = "sk-curtain-dummy-invalid-key-000000000000"

# 真 key 流式测试的提示词与生成上限。
# ⚠️ deepseek-flash 是推理型模型：先流式吐思维链（reasoning_content，仅内部可见），
# 再吐用户可见答案（content）。因此 max_tokens 要给足（思维链也计入 completion tokens），
# 否则会出现「finishReason=length 且零 token 事件」——本脚本用「大预算 + 短答案」拿到多段增量。
STREAM_PROMPT = "请用一句话（不超过 30 字）回答：本地跑团助手最大的好处是什么？"
STREAM_MAX_TOKENS = 1024

#: 段 4（thinking 事件）的生成上限。
#: ⚠️ deepseek-flash 的思维链与正文**共同**计入 completion tokens，预算给小了会「思维链吃光预算
#: → done(length) 零正文」；这里直接沿用 R3 的 chat 任务默认口径
#: （``generation.consoleMaxTokens`` = 8192，PRD v2.10），既是契约证据也是真实配置的证据。
THINKING_MAX_TOKENS = 8192

#: 段 4 的提示词（与段 1 相同：短答案 + 充裕预算 = 典型的 thinking* → token* → done 流序）
THINKING_PROMPT = STREAM_PROMPT

# 基准 URL / 模型的环境变量覆盖名
BASE_URL_ENV_VAR: Final[str] = "CURTAIN_LLM_BASE_URL"
MODEL_ENV_VAR: Final[str] = "CURTAIN_LLM_MODEL"


@dataclass(frozen=True, slots=True)
class SectionResult:
    """单段实测结果（``detail`` 已脱敏，可安全打印）。"""

    title: str
    passed: bool
    detail: str
    skipped: bool = False


@dataclass(frozen=True, slots=True)
class Credentials:
    """本次实测要用的凭据与端点参数（``source`` 只写环境变量名 / 文件名）。"""

    api_key: str | None
    base_url: str
    model: str
    source: str


def mask(key: str) -> str:
    """前后 4 位掩码（复用 core 层唯一出口，不在此另写一套）。"""
    return mask_secret(key)


def parse_credentials(raw: str) -> tuple[str | None, dict[str, str]]:
    """解析凭据文件：支持「单行裸 Key」与「``api_key: xxx`` 多行小配置」两种形态。

    多行形态按 ``字段: 值`` 逐行取 ``api_key`` / ``base_url`` / ``model``（未知字段忽略）。
    多行内容**绝不能整段当作 Key**——那样会带着换行进 Authorization 头（httpx 会抛
    ``LocalProtocolError`` 并回显头值 = 明文泄漏）。

    Returns:
        ``(api_key, 其他字段)``；无法识别时为 ``(None, {})``。
    """
    meaningful = [
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not meaningful:
        return None, {}
    fields: dict[str, str] = {}
    for line in meaningful:
        name, separator, value = line.partition(":")
        field_name = name.strip().lower().replace("-", "_").replace(" ", "_")
        if separator and value.strip() and field_name in {
            "api_key",
            "apikey",
            "key",
            "base_url",
            "baseurl",
            "model",
        }:
            fields[field_name] = value.strip()
    if fields:
        api_key = fields.get("api_key") or fields.get("apikey") or fields.get("key")
        return api_key, fields
    if len(meaningful) == 1:
        return meaningful[0], {}
    return None, {}


def resolve_credentials() -> Credentials:
    """解析凭据：环境变量优先，其次仓库外凭据文件，最后 PRD 默认端点参数。

    单行 Key 形态才允许直接当 Key 用；解析出的 Key 若含空白 / 换行则视为不可用
    （⛔ 不打印任何片段，只报来源）。
    """
    env_key = os.environ.get(KEY_ENV_VAR)
    file_fields: dict[str, str] = {}
    source = f"env {KEY_ENV_VAR}"
    api_key: str | None = None
    if env_key is not None and env_key.strip():
        api_key = env_key.strip()
    else:
        try:
            raw = KEY_FILE_PATH.read_text(encoding="utf-8")
        except OSError as exc:
            return Credentials(
                api_key=None,
                base_url=os.environ.get(BASE_URL_ENV_VAR, config_core.DEFAULT_BASE_URL),
                model=os.environ.get(MODEL_ENV_VAR, config_core.DEFAULT_MODEL),
                source=f"文件不可读（{type(exc).__name__}）：{KEY_FILE_PATH.name}",
            )
        api_key, file_fields = parse_credentials(raw)
        source = f"文件 {KEY_FILE_PATH.name}"

    if api_key is not None and any(char.isspace() for char in api_key):
        return Credentials(
            api_key=None,
            base_url=os.environ.get(BASE_URL_ENV_VAR, config_core.DEFAULT_BASE_URL),
            model=os.environ.get(MODEL_ENV_VAR, config_core.DEFAULT_MODEL),
            source=f"{source}（解析出的 Key 含空白 / 换行，视为不可用）",
        )

    base_url = (
        os.environ.get(BASE_URL_ENV_VAR)
        or file_fields.get("base_url")
        or file_fields.get("baseurl")
        or config_core.DEFAULT_BASE_URL
    )
    model = os.environ.get(MODEL_ENV_VAR) or file_fields.get("model") or config_core.DEFAULT_MODEL
    return Credentials(api_key=api_key, base_url=base_url, model=model, source=source)


def endpoint_for(credentials: Credentials, key: str) -> config_core.LlmEndpointConfig:
    """按解析结果构造端点配置（key 可换成假凭据以测错误路径）。"""
    return config_core.LlmEndpointConfig(
        base_url=credentials.base_url, model=credentials.model, api_key=key
    )


@dataclass(frozen=True, slots=True)
class StreamObservation:
    """一次真 key 流式观测（⛔ 脱敏：思维链只留条数与位次，不留全文）。"""

    token_deltas: tuple[str, ...]
    thinking_count: int
    first_thinking_position: int | None
    first_token_position: int | None
    terminal: LlmStreamEvent | None

    @property
    def text(self) -> str:
        """正文全文（用户可见部分）。"""
        return "".join(self.token_deltas)

    @property
    def thinking_precedes_token(self) -> bool:
        """首条 ``thinking`` 是否**先于**首条 ``token``（推理型模型的典型流序）。"""
        return (
            self.first_thinking_position is not None
            and self.first_token_position is not None
            and self.first_thinking_position < self.first_token_position
        )


def describe_terminal(terminal: LlmStreamEvent | None) -> str:
    """把终局事件压成一行可打印摘要（error 只带五码 + 已脱敏 message）。"""
    if terminal is None:
        return "无终止事件（契约违例：done / error 必居其一）"
    if terminal.kind == "error":
        return (
            f"终止事件 error：errorCode={terminal.data['errorCode']} "
            f"message={terminal.data['message']}"
        )
    return (
        f"finishReason={terminal.finish_reason} "
        f"usage={None if terminal.usage is None else terminal.usage.to_data()}"
    )


async def observe_stream(
    endpoint: config_core.LlmEndpointConfig, *, prompt: str, max_tokens: int
) -> StreamObservation:
    """跑一次流式对话并观测 ``thinking`` / ``token`` / 终局事件。"""
    client = LlmClient(endpoint, page="global")
    token_deltas: list[str] = []
    thinking_count = 0
    first_thinking_position: int | None = None
    first_token_position: int | None = None
    terminal: LlmStreamEvent | None = None
    position = 0
    async for event in client.chat_stream(
        [{"role": "user", "content": prompt}], max_tokens=max_tokens
    ):
        if event.kind == "thinking":
            thinking_count += 1
            if first_thinking_position is None:
                first_thinking_position = position
            position += 1
        elif event.kind == "token":
            token_deltas.append(event.delta)
            if first_token_position is None:
                first_token_position = position
            position += 1
        else:
            # done / error = 终局（契约保证互斥且各至多一次）
            terminal = event
            break
    return StreamObservation(
        token_deltas=tuple(token_deltas),
        thinking_count=thinking_count,
        first_thinking_position=first_thinking_position,
        first_token_position=first_token_position,
        terminal=terminal,
    )


async def stream_once(endpoint: config_core.LlmEndpointConfig) -> SectionResult:
    """段 1：跑一次真 key 流式对话并统计 token 条数 / 终止事件。"""
    observation = await observe_stream(
        endpoint, prompt=STREAM_PROMPT, max_tokens=STREAM_MAX_TOKENS
    )
    text = observation.text
    preview = text.replace("\n", " ")[:40]
    if observation.terminal is None or observation.terminal.kind == "error":
        return SectionResult(
            "真 key 流式对话", False, describe_terminal(observation.terminal)
        )
    return SectionResult(
        "真 key 流式对话",
        len(observation.token_deltas) > 0,
        (
            f"delta 条数={len(observation.token_deltas)} 文本长度={len(text)} "
            f"首段预览=「{preview}」 thinking 条数={observation.thinking_count} "
            f"{describe_terminal(observation.terminal)}"
        ),
    )


async def check_stream(endpoint: config_core.LlmEndpointConfig) -> SectionResult:
    """段 1：真 key 流式对话（网络抖动允许重试一次，仍失败如实报告）。"""
    result = await stream_once(endpoint)
    if result.passed or ERROR_CODE_NETWORK_ERROR not in result.detail:
        return result
    print("      （网络抖动，按口径重试一次）")
    retry = await stream_once(endpoint)
    return SectionResult(
        retry.title,
        retry.passed,
        f"第 1 次：{result.detail} / 第 2 次：{retry.detail}",
    )


async def thinking_once(endpoint: config_core.LlmEndpointConfig) -> SectionResult:
    """段 4 的单次观测：断言 thinking ≥1 条、先于首条 token、终局 done(stop)。"""
    observation = await observe_stream(
        endpoint, prompt=THINKING_PROMPT, max_tokens=THINKING_MAX_TOKENS
    )
    terminal = observation.terminal
    if terminal is None or terminal.kind == "error":
        return SectionResult("真 key thinking 事件", False, describe_terminal(terminal))
    passed = (
        observation.thinking_count >= 1
        and observation.thinking_precedes_token
        and terminal.finish_reason == FINISH_REASON_STOP
    )
    return SectionResult(
        "真 key thinking 事件",
        passed,
        (
            f"thinking 条数={observation.thinking_count}（要求 ≥1）"
            f"｜首条 thinking 位次={observation.first_thinking_position}"
            f"｜首条 token 位次={observation.first_token_position}"
            f"（先于={observation.thinking_precedes_token}）"
            f"｜token 条数={len(observation.token_deltas)}"
            f"｜maxTokens={THINKING_MAX_TOKENS}"
            f"｜{describe_terminal(terminal)}"
        ),
    )


async def check_thinking_stream(endpoint: config_core.LlmEndpointConfig) -> SectionResult:
    """段 4：真 key thinking 事件（PRD v2.11 契约证据；网络抖动允许重试一次）。"""
    result = await thinking_once(endpoint)
    if result.passed or ERROR_CODE_NETWORK_ERROR not in result.detail:
        return result
    print("      （网络抖动，按口径重试一次）")
    retry = await thinking_once(endpoint)
    return SectionResult(
        retry.title,
        retry.passed,
        f"第 1 次：{result.detail} / 第 2 次：{retry.detail}",
    )


async def check_fake_key_probe() -> SectionResult:
    """段 2：假 key 探活必须在秒级返回明确错误码（用同一个真实端点）。"""
    credentials = resolve_credentials()
    budget_ms = int(PROBE_TOTAL_TIMEOUT_SECONDS * 1000)
    outcome = await LlmClient(endpoint_for(credentials, FAKE_KEY), page="global").probe()
    detail = (
        f"ok={outcome.ok} errorCode={outcome.error_code} latencyMs={outcome.latency_ms}"
        f"（限时 {budget_ms}ms，达标={outcome.latency_ms < budget_ms}）"
        f" baseUrl={credentials.base_url} model={credentials.model} message={outcome.message}"
    )
    passed = (
        outcome.ok is False
        and outcome.error_code == ERROR_CODE_INVALID_KEY
        and outcome.latency_ms < budget_ms
    )
    if outcome.ok is True:
        detail += " —— 假 key 竟然成功：说明上游未鉴权，需人工核查"
    return SectionResult("假 key probe（秒级明确错误）", passed, detail)


async def check_unconfigured_probe() -> SectionResult:
    """段 3：未配置探活必须报 ``LLM_NOT_CONFIGURED``（两种形态：无端点 / 无 Key）。"""
    missing_endpoint = await LlmClient(None, page="prepare").probe()
    empty_key_endpoint = config_core.LlmEndpointConfig.model_construct(
        base_url=config_core.DEFAULT_BASE_URL, model=config_core.DEFAULT_MODEL, api_key=None
    )
    missing_key = await LlmClient(empty_key_endpoint, page="play").probe()
    passed = (
        missing_endpoint.error_code == ERROR_CODE_NOT_CONFIGURED
        and missing_endpoint.latency_ms < 100
        and missing_key.error_code == ERROR_CODE_NOT_CONFIGURED
    )
    return SectionResult(
        "未配置 probe",
        passed,
        (
            f"无端点 → errorCode={missing_endpoint.error_code} "
            f"latencyMs={missing_endpoint.latency_ms}；"
            f"无 Key → errorCode={missing_key.error_code} message={missing_key.message}"
        ),
    )


async def run_all(credentials: Credentials) -> list[SectionResult]:
    """按顺序跑四段（无 Key 时段 1·2·4 标记 SKIPPED，段 3 零网络照跑）。"""
    results: list[SectionResult] = []
    if credentials.api_key is None:
        reason = f"未找到可用 Key（{credentials.source}）—— 段 1·2·4 跳过"
        results.append(SectionResult("真 key 流式对话", False, reason, skipped=True))
        results.append(SectionResult("假 key probe（秒级明确错误）", False, reason, skipped=True))
    else:
        print(
            f"[1/4] 真 key 流式对话｜来源={credentials.source}｜has_key=true"
            f"｜key={mask(credentials.api_key)}｜baseUrl={credentials.base_url}"
            f"｜model={credentials.model}"
        )
        results.append(await check_stream(endpoint_for(credentials, credentials.api_key)))
        print(f"[2/4] 假 key probe｜key={mask(FAKE_KEY)}（假凭据）")
        results.append(await check_fake_key_probe())
    print("[3/4] 未配置 probe（零网络）")
    results.append(await check_unconfigured_probe())
    if credentials.api_key is None:
        results.append(
            SectionResult(
                "真 key thinking 事件",
                False,
                f"未找到可用 Key（{credentials.source}）—— 段 4 跳过",
                skipped=True,
            )
        )
    else:
        print(
            f"[4/4] 真 key thinking 事件（PRD v2.11 契约证据）"
            f"｜key={mask(credentials.api_key)}｜maxTokens={THINKING_MAX_TOKENS}"
        )
        results.append(
            await check_thinking_stream(endpoint_for(credentials, credentials.api_key))
        )
    return results


def main() -> int:
    """CLI 入口：打印四段结果与总结，返回退出码。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    credentials = resolve_credentials()
    print("=== 《帷幕》D2-R3 live_llm_check（core 层直调，零常驻进程）===")
    results = asyncio.run(run_all(credentials))

    print()
    failed = 0
    for index, result in enumerate(results, start=1):
        mark = "SKIPPED" if result.skipped else ("PASS" if result.passed else "FAIL")
        if not result.passed and not result.skipped:
            failed += 1
        print(f"  [{mark}] 段 {index}·{result.title}")
        print(f"          {result.detail}")

    print()
    if credentials.api_key is None:
        print(f"结论：未找到可用 Key（{credentials.source}），段 1·2·4 未执行（退出码 2）")
        return 2
    print(f"结论：{'全部通过' if failed == 0 else '有段失败'}（退出码 {0 if failed == 0 else 1}）")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
