"""D4R1：检索 HTTP 面契约（``/api/retrieval/*``，拍板 #3/#8）。

覆盖：search 契约形状（camelCase / context 有无）/ 422 RETRIEVAL_INVALID /
501 NOT_IMPLEMENTED / 409 PROFILE_REQUIRED / 500 CORPUS_NOT_FOUND /
scope=module 合法空态与档案间零串台 / corpus-meta 三方对账（端点 vs manifest）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import config as config_core


def _post_search(client: TestClient, **payload: Any) -> Any:
    return client.post("/api/retrieval/search", json=payload)


# ---------------------------------------------------------------------------
# scope=global（随包只读资产）
# ---------------------------------------------------------------------------


def test_search_global_hit_contract(client: TestClient, synth_corpus_resources: Any) -> None:
    """命中字段 = 契约五件套（camelCase）；未请求 includeContext 时无 context 键。"""
    response = _post_search(client, query="\u706b\u7403\u672f", topK=3)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"hits"}
    assert body["hits"], "\u5408\u6210\u8bed\u6599\u5e94\u547d\u4e2d\u706b\u7403\u672f"
    hit = body["hits"][0]
    assert set(hit) == {"docId", "titlePath", "score", "channel", "scope"}
    assert hit["scope"] == "global"
    assert hit["channel"] in {"fts", "vec", "hybrid"}
    assert isinstance(hit["score"], (int, float))


def test_search_global_include_context(client: TestClient, synth_corpus_resources: Any) -> None:
    """includeContext=true 时附 small-to-big 上下文（含来源行）。"""
    response = _post_search(client, query="\u501f\u673a\u653b\u51fb", includeContext=True)
    assert response.status_code == 200
    body = response.json()
    assert body["context"]
    assert "[背景知识]" in body["context"]
    assert "\u6765\u6e90\uff1a" in body["context"]


def test_search_scope_npc_not_implemented(client: TestClient) -> None:
    """scope=npc → 501 NOT_IMPLEMENTED（结构化占位，Day 6 交付）。"""
    response = _post_search(client, query="\u4efb\u610f", scope="npc")
    assert response.status_code == 501
    assert response.json()["errorCode"] == "NOT_IMPLEMENTED"


@pytest.mark.parametrize(
    "payload",
    [
        {"query": "   "},
        {"query": ""},
        {"query": "\u706b\u7403\u672f", "topK": 0},
        {"query": "\u706b\u7403\u672f", "topK": 21},
        {"query": "\u706b\u7403\u672f", "scope": "unknown"},
        {"query": "\u706b\u7403\u672f", "unexpected": 1},
        {"query": "x" * 4001},
        {},
    ],
)
def test_search_invalid_request_shape(client: TestClient, payload: dict[str, Any]) -> None:
    """请求体非法 → 422 RETRIEVAL_INVALID（顶层错误体，无 detail 外壳）。"""
    response = _post_search(client, **payload)
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "RETRIEVAL_INVALID"


def test_search_global_missing_corpus_is_500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """全局资产缺失 → 500 CORPUS_NOT_FOUND（\u26d4 不静默空态）。"""
    monkeypatch.setenv(config_core.RESOURCES_DIR_ENV_VAR, str(tmp_path / "no-resources"))
    from app.main import app  # \u5ef6\u8fdf\u5bfc\u5165\uff1a\u8def\u7531\u6ce8\u518c\u4e00\u6b21\u5373\u53ef

    with TestClient(app) as probe_client:
        response = _post_search(probe_client, query="\u706b\u7403\u672f")
    assert response.status_code == 500
    assert response.json()["errorCode"] == "CORPUS_NOT_FOUND"


# ---------------------------------------------------------------------------
# scope=module（档案级；合法空态 + 零串台）
# ---------------------------------------------------------------------------


def test_search_module_requires_active_profile(client: TestClient) -> None:
    """无激活档案 → 409 PROFILE_REQUIRED（既有口径，\u26d4 不新增码）。"""
    response = _post_search(client, query="\u4efb\u610f", scope="module")
    assert response.status_code == 409
    assert response.json()["errorCode"] == "PROFILE_REQUIRED"


def test_search_module_missing_db_is_legal_empty_state(client: TestClient) -> None:
    """模组库文件不存在 = 合法空态（空 hits，非错误）；includeContext 给空串。"""
    config_core.create_profile("\u7a7a\u6863\u6848\u7532")
    config_core.set_active_profile("\u7a7a\u6863\u6848\u7532")
    response = _post_search(client, query="\u706b\u7403\u672f", scope="module", includeContext=True)
    assert response.status_code == 200
    body = response.json()
    assert body == {"hits": [], "context": ""}


def test_module_scope_no_cross_talk_with_global(
    client: TestClient, synth_corpus_resources: Any
) -> None:
    """单库作用域：模组库命中只出 module scope；全局查询不串模组文档。"""
    from app.core.rag.store import DocumentInput, register_documents
    from app.db import DB_KIND_MODULE_KB

    profile = "\u68c0\u7d22\u6863\u6848\u7532"
    config_core.create_profile(profile)
    config_core.set_active_profile(profile)
    register_documents(
        [
            DocumentInput(
                doc_id="module-orchid",
                text="\u7d2b\u6676\u82b1\uff1a\u672c\u6a21\u7ec4\u7279\u6709\u690d\u7269\uff0c\u53ea\u5728\u5e7d\u6697\u5ce1\u8c37\u751f\u957f\u3002",
                title_path="\u7d2b\u6676\u82b1\u4e4b\u8c1c > \u7d2b\u6676\u82b1",
            )
        ],
        db_kind=DB_KIND_MODULE_KB,
        profile=profile,
    )

    module_response = _post_search(client, query="\u7d2b\u6676\u82b1", scope="module")
    assert module_response.status_code == 200
    module_hits = module_response.json()["hits"]
    assert module_hits
    assert {hit["scope"] for hit in module_hits} == {"module"}
    assert module_hits[0]["docId"] == "module-orchid"

    global_response = _post_search(client, query="\u7d2b\u6676\u82b1", scope="global")
    assert global_response.status_code == 200
    assert all(hit["docId"] != "module-orchid" for hit in global_response.json()["hits"])


# ---------------------------------------------------------------------------
# corpus-meta（manifest 主源）
# ---------------------------------------------------------------------------


def test_corpus_meta_matches_manifest(client: TestClient, synth_corpus_resources: Any) -> None:
    """端点出参 = manifest 主源（三方对账的 HTTP 侧）。"""
    response = client.get("/api/retrieval/corpus-meta")
    assert response.status_code == 200
    body = response.json()
    manifest = synth_corpus_resources.manifest
    assert body == {
        "corpusVersion": manifest["corpus_version"],
        "docCount": manifest["doc_count"],
        "chunkCount": manifest["chunk_count"],
        "builtAt": manifest["built_at"],
        "sourceStatement": manifest["source_statement"],
        "navPageCount": manifest["nav_page_count"],
        "aliasCount": manifest["alias_count"],
        "spellMetaCount": manifest["spell_meta_count"],
        "navEdgesCount": manifest["nav_edges_count"],
    }
    assert body["docCount"] == synth_corpus_resources.doc_count


@pytest.mark.parametrize(
    "manifest_text",
    [
        None,
        "{ not json",
        json.dumps({"corpus_version": "x"}),
        json.dumps(["not", "an", "object"]),
    ],
)
def test_corpus_meta_missing_or_broken_is_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest_text: str | None
) -> None:
    """manifest 缺失 / 非法 JSON / 必有字段缺失 → 500 CORPUS_NOT_FOUND。"""
    resources_root = tmp_path / "resources"
    corpus_dir = resources_root / config_core.CORPUS_GPL_DIRNAME
    corpus_dir.mkdir(parents=True, exist_ok=True)
    if manifest_text is not None:
        (corpus_dir / "manifest.json").write_text(manifest_text, encoding="utf-8")
    monkeypatch.setenv(config_core.RESOURCES_DIR_ENV_VAR, str(resources_root))

    from app.main import app

    with TestClient(app) as probe_client:
        response = probe_client.get("/api/retrieval/corpus-meta")
    assert response.status_code == 500
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "CORPUS_NOT_FOUND"

def test_hit_payload_keeps_null_title_path() -> None:
    """命中的 ``titlePath`` 即使为 null 也必须出现（⫔ 不能因 exclude_none 整体消失）。"""
    from app.api.modules import retrieval as retrieval_api

    hit = retrieval_api.RetrievalHitPayload(
        **{"docId": "doc-1", "titlePath": None, "score": 0.5, "channel": "fts", "scope": "global"}
    )
    dumped = hit.model_dump(by_alias=True, exclude_unset=True)
    assert "titlePath" in dumped and dumped["titlePath"] is None
