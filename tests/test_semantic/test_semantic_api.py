import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.api import search as keyword_api  # noqa: E402
from backend.app.api import semantic_search as api  # noqa: E402
from backend.search_engine.search.models import SearchResult  # noqa: E402
from backend.search_engine.semantic.models import SemanticSearchResult  # noqa: E402


class Keyword:
    def search(self, query, limit=10):
        return [SearchResult(1, 2.0, "k", "b", [])]


class Semantic:
    def search(self, query, limit=10):
        return [SemanticSearchResult(2, 0.5, "s", "b", [])]


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(api.router)
    application.dependency_overrides[keyword_api.get_search_service] = Keyword
    return application


@pytest.mark.parametrize(
    "mode, ids, sources",
    [("semantic", [2], ["semantic"]), ("hybrid", [1, 2], ["hybrid", "hybrid"])],
)
def test_modes(app, mode, ids, sources):
    app.state.semantic_retriever = Semantic()
    body = TestClient(app).get("/api/semantic-search", params={"q": "tree", "mode": mode}).json()
    assert [r["doc_id"] for r in body["results"]] == ids
    assert [r["source"] for r in body["results"]] == sources


@pytest.mark.parametrize("params", [{"q": "x", "mode": "keyword"}, {"q": " "}, {"q": "x", "limit": 0}])
def test_invalid_requests(app, params):
    assert TestClient(app).get("/api/semantic-search", params=params).status_code == 422


def test_missing_index_gives_503_without_details(app, monkeypatch):
    def fail(service):
        raise RuntimeError("secret/path")

    monkeypatch.setattr(api, "build_semantic_retriever", fail)
    response = TestClient(app).get("/api/semantic-search", params={"q": "tree"})
    assert response.status_code == 503 and "secret" not in response.text
