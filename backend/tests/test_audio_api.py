"""音频进程内 API、公开配置与生成契约防护。"""
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.core.audio import service
from test_audio_assets import audio_library


@pytest.mark.parametrize("payload", [
    {}, {"category": ""}, {"category": "战斗", "freeText": " "},
    {"category": "战斗", "freeText": "字" * 201}, {"category": "战斗", "topK": 0},
    {"category": "战斗", "topK": 11}, {"category": "战斗", "topK": True},
    {"category": "战斗", "unknown": 1}, {"category": "战斗", "localOnly": "true"}, {"category": "战斗", "tagL2": " "},
])
def test_api_structural_422(client, payload):
    response = client.post("/api/audio/search", json=payload)
    assert response.status_code == 422
    assert set(response.json()) == {"errorCode", "message"}
    assert response.json()["errorCode"] == "AUDIO_INVALID"


def test_api_unknown_category(client, audio_library):
    response = client.post("/api/audio/search", json={"category": "不存在"})
    assert response.status_code == 422 and response.json()["errorCode"] == "AUDIO_INVALID"


@pytest.mark.parametrize("method,path", [("get", "/api/audio/presets"), ("post", "/api/audio/search")])
def test_api_missing_500(client, tmp_path, monkeypatch, method, path):
    monkeypatch.setenv("CURTAIN_RESOURCES_DIR", str(tmp_path / "absent"))
    response = getattr(client, method)(path, **({"json": {"category": "战斗"}} if method == "post" else {}))
    assert response.status_code == 500
    assert response.json() == {"errorCode": "AUDIO_LIBRARY_NOT_FOUND", "message": "曲库未就绪，请重装应用"}
    assert not (tmp_path / "absent").exists()


def test_api_presets_and_track_camelcase(client, audio_library, monkeypatch):
    response = client.get("/api/audio/presets")
    assert response.status_code == 200
    assert set(response.json()) == {"presets", "library"}
    manifest = audio_library[1]
    assert response.json()["library"] == {key: manifest[key] for key in ("version", "cardTotal", "byCategory", "builtAt")}
    from app.db import DB_KIND_AUDIO, db_connect
    from app.core.rag.retrieval import SearchHit
    with db_connect(DB_KIND_AUDIO) as conn:
        row = conn.execute("SELECT doc_id,meta FROM documents ORDER BY rowid LIMIT 1").fetchone()
    hit = SearchHit(1, row["doc_id"], 0, "正文", "路径", 0.033, frozenset({"vec", "fts"}))
    monkeypatch.setattr(service.retrieval, "search", lambda *args, **kwargs: [hit])
    llm = AsyncMock(side_effect=AssertionError("preset-only LLM"))
    monkeypatch.setattr(service, "complete", llm)
    response = client.post("/api/audio/search", json={"category": "战斗", "tagL2": "Boss战"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"tracks", "fallback", "rewrite"}
    assert body["rewrite"] is None and not body["fallback"]["triggered"]
    assert body["tracks"][0]["url"] == json.loads(row["meta"])["url"]
    assert "tagL2" in body["tracks"][0] and "queryScene" in body["tracks"][0]
    llm.assert_not_called()


def test_api_invalid_rewrite_maps_502(client, audio_library, monkeypatch):
    monkeypatch.setattr(service, "complete", AsyncMock(return_value="invalid JSON"))
    response = client.post("/api/audio/search", json={"category": "战斗", "freeText": "女声"})
    assert response.status_code == 502
    assert set(response.json()) == {"errorCode", "message"}
    assert response.json()["errorCode"] == "LLM_UPSTREAM_ERROR"


@pytest.mark.parametrize("value", [-1, 11, 1.1, None, "1", True, "nan"])
def test_min_hybrid_hits_invalid(client, value):
    assert client.put("/api/system/config", json={"audioMinHybridHits": value}).status_code == 422


@pytest.mark.parametrize("minimum", [0, 1, 10])
def test_min_hybrid_hits_public_readback(client, minimum):
    response = client.put("/api/system/config", json={"audioMinHybridHits": minimum})
    assert response.status_code == 200 and response.json()["audioMinHybridHits"] == minimum
    assert client.get("/api/system/config").json()["audioMinHybridHits"] == minimum


def test_generated_contract_guard():
    from app.main import app
    root = Path(__file__).resolve().parents[2]
    checked = json.loads((root / "backend/openapi.json").read_text(encoding="utf-8"))
    assert checked == app.openapi()
    assert "/api/audio/presets" in checked["paths"] and "/api/audio/search" in checked["paths"]
    schema = checked["components"]["schemas"]
    request = schema["AudioSearchRequest"]
    assert request["additionalProperties"] is False
    assert set(request["properties"]) == {"category", "tagL2", "freeText", "topK", "localOnly"}
    assert schema["AppConfigPatch"]["properties"]["audioMinHybridHits"]["anyOf"][0]["type"] == "integer"
    assert "audioScoreThreshold" not in schema["AppConfigPatch"]["properties"]
    generated = (root / "frontend/src/api/schema.d.ts").read_text(encoding="utf-8")
    assert '"/api/audio/presets"' in generated and '"/api/audio/search"' in generated
    assert "AudioSearchResponse:" in generated and "searchUrl:" in generated



def test_api_local_search_with_style_works_without_configured_llm(client, audio_library, monkeypatch):
    from app.core import config

    llm = AsyncMock(side_effect=AssertionError("local-only cloud request"))
    monkeypatch.setattr(service, "complete", llm)
    monkeypatch.setattr(service.retrieval, "embed_query", lambda text: [1.0] + [0.0] * 511)
    assert config.get_public_config().llm.global_.has_api_key is False

    body = client.post("/api/audio/search", json={
        "category": "战斗", "tagL2": "Boss战", "freeText": "地牢女声", "localOnly": True, "topK": 10,
    })
    assert body.status_code == 200
    result = body.json()
    assert result["tracks"] and result["fallback"]["triggered"] is False
    assert result["rewrite"]["featureWords"] == ["地牢", "女声"]
    assert result["fallback"]["items"][0]["searchUrl"].startswith("https://search.bilibili.com/")
    llm.assert_not_called()
