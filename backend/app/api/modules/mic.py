"""麦克风内存锁的同步 JSON 契约；规则全部委托 core.mic。"""
from typing import Annotated, Literal

from fastapi import APIRouter, Body
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.api.contracts import ApiErrorResponse, ContractApiRoute
from app.core.mic import MicTarget, mic_lock
from app.core.npc_scope import DEFAULT_NPC_SCOPE, NpcSessionScope


class MicModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class MicConsoleTarget(MicModel):
    kind: Literal["console"]


class MicNpcTarget(MicModel):
    kind: Literal["npc"]
    npc_id: str = Field(min_length=1)
    scope: NpcSessionScope = Field(default=DEFAULT_NPC_SCOPE, exclude_if=lambda value: value == DEFAULT_NPC_SCOPE)

    @field_validator("npc_id")
    @classmethod
    def validate_npc_id(cls, value: str) -> str:
        MicTarget("npc", value)
        return value


Target = Annotated[MicConsoleTarget | MicNpcTarget, Field(discriminator="kind")]


class MicStatusResponse(MicModel):
    holder: Target | None
    revision: int = Field(ge=0)


class MicAcquireResponse(MicStatusResponse):
    evicted: Target | None


class MicRoute(ContractApiRoute):
    default_validation_error_code = "MIC_INVALID"


router = APIRouter(prefix="/api/mic", tags=["mic"], route_class=MicRoute)
INVALID_RESPONSE = {422: {"model": ApiErrorResponse, "description": "MIC_INVALID：麦克风目标非法"}}


def to_core(target: Target) -> MicTarget:
    if isinstance(target, MicNpcTarget):
        return MicTarget(target.kind, target.npc_id, target.scope)
    return MicTarget(target.kind)


def to_api(target: MicTarget | None) -> Target | None:
    if target is None:
        return None
    if target.kind == "console":
        return MicConsoleTarget(kind="console")
    return MicNpcTarget(kind="npc", npc_id=target.npc_id, scope=target.scope)


@router.get("/status", response_model=MicStatusResponse)
async def status() -> MicStatusResponse:
    result = await mic_lock.status()
    return MicStatusResponse(holder=to_api(result.holder), revision=result.revision)


@router.post("/acquire", response_model=MicAcquireResponse, responses=INVALID_RESPONSE)
async def acquire(payload: Annotated[Target, Body()]) -> MicAcquireResponse:
    result = await mic_lock.acquire(to_core(payload))
    return MicAcquireResponse(holder=to_api(result.holder), revision=result.revision,
                              evicted=to_api(result.evicted))


@router.post("/release", response_model=MicStatusResponse, responses=INVALID_RESPONSE)
async def release(payload: Annotated[Target, Body()]) -> MicStatusResponse:
    result = await mic_lock.release(to_core(payload))
    return MicStatusResponse(holder=to_api(result.holder), revision=result.revision)
