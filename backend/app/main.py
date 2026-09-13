"""《帷幕》后端应用入口：FastAPI 组装 + 健康检查。

后续模块 router 按架构文档 4.1 在此聚合注册；
本文件只做组装，不承载业务逻辑。
"""

from fastapi import FastAPI
from pydantic import BaseModel

APP_VERSION = "0.1.0"
SERVICE_NAME = "curtain-backend"


class HealthResponse(BaseModel):
    """健康检查响应契约。"""

    status: str
    service: str
    version: str


app = FastAPI(title="Curtain Backend", version=APP_VERSION)


@app.get("/api/health", response_model=HealthResponse, tags=["health"])
async def health() -> HealthResponse:
    """返回服务健康状态，供前端探活与打包脚本自检。"""
    return HealthResponse(status="ok", service=SERVICE_NAME, version=APP_VERSION)
