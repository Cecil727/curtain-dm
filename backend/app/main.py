"""《帷幕》后端应用入口：FastAPI 组装 + 健康检查。

后续模块 router 按架构文档 4.1 在此聚合注册；
本文件只做组装，不承载业务逻辑。
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.api.modules.asr import router as asr_router
from app.api.modules.mic import router as mic_router
from app.api.modules.audio import router as audio_router
from app.api.modules.console import router as console_router
from app.api.modules.dict import router as dict_router
from app.api.modules.llm import router as llm_router
from app.api.modules.prepare import router as prepare_router
from app.api.modules.npc import router as npc_router
from app.api.modules.presets import router as presets_router
from app.api.modules.retrieval import router as retrieval_router
from app.api.modules.system import router as system_router
from app.api.modules.tasks import router as tasks_router
from app.core.sidecar_identity import sidecar_identity
from app.db.bootstrap import business_lifespan

APP_VERSION = "0.1.0"
SERVICE_NAME = "curtain-backend"


class HealthResponse(BaseModel):
    """健康检查响应契约。"""

    status: str
    service: str
    version: str


app = FastAPI(title="Curtain Backend", version=APP_VERSION, lifespan=business_lifespan)
app.add_middleware(
    CORSMiddleware,
    # Windows 安装版由 WebView2 的 Tauri 资产来源直连 sidecar；开发版走 Vite 同源代理。
    allow_origins=["http://tauri.localhost"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Last-Event-ID"],
)

# 业务模块 router 聚合注册（架构文档 §4.1：新增模块 = 这里加一行）
app.include_router(asr_router)
app.include_router(mic_router)
app.include_router(audio_router)
app.include_router(system_router)
app.include_router(llm_router)
app.include_router(tasks_router)
app.include_router(retrieval_router)
app.include_router(console_router)
app.include_router(dict_router)
app.include_router(presets_router)
app.include_router(prepare_router)
app.include_router(npc_router)


@app.get("/api/health", response_model=HealthResponse, tags=["health"])
async def health() -> HealthResponse:
    """返回服务健康状态，供前端探活与打包脚本自检。"""
    return HealthResponse(status="ok", service=SERVICE_NAME, version=APP_VERSION)


@app.get("/api/health/identity", include_in_schema=False)
async def health_identity() -> dict[str, str]:
    """仅供本机桌面壳启动握手，避免复用另一份构建或数据目录。"""
    return {"status": "ok", "service": SERVICE_NAME, "version": APP_VERSION, **sidecar_identity()}
