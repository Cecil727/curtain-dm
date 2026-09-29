"""共享 HTTP 错误机制的防漂移锁（进程内执行，不起 server）。"""

from pathlib import Path

from fastapi.exceptions import RequestValidationError

from app.api.contracts import (
    ApiError,
    ApiErrorResponse,
    ERROR_CODE_CONFIG_INVALID,
    describe_request_error,
    error_response,
)
from app.api.modules import console, dict as dict_module, llm, retrieval, system, tasks

MODULES = (console, dict_module, llm, retrieval, system, tasks)


def test_error_mechanism_has_one_definition() -> None:
    for module in MODULES:
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "def _error_response(" not in source
        assert "def _describe_request_error(" not in source
        assert "class _ApiError(" not in source
        assert "from app.api.modules.system import" not in source

    assert ERROR_CODE_CONFIG_INVALID == "CONFIG_INVALID"
    assert llm.ERROR_CODE_CONFIG_INVALID is ERROR_CODE_CONFIG_INVALID
    assert not hasattr(system, "ApiErrorResponse")
    assert all(module.ApiErrorResponse is ApiErrorResponse for module in MODULES if module is not system)
    assert all(module._ApiError is ApiError for module in MODULES if module is not llm)


def test_error_response_uses_exact_top_level_aliases() -> None:
    response = error_response(409, "PROFILE_REQUIRED", "请先选择档案")
    assert response.status_code == 409
    assert response.body == '{"errorCode":"PROFILE_REQUIRED","message":"请先选择档案"}'.encode("utf-8")
    assert ApiErrorResponse.model_fields["error_code"].alias == "errorCode"


def test_validation_description_never_echoes_input() -> None:
    exc = RequestValidationError(
        [
            {
                "loc": ("body", "apiKey"),
                "msg": "取值非法",
                "type": "value_error",
                "input": "secret-value",
            }
        ]
    )
    assert describe_request_error(exc) == "请求体不符合契约（body.apiKey：取值非法）"
    assert "secret-value" not in describe_request_error(exc)
    assert describe_request_error(RequestValidationError([])) == "请求体不符合契约"