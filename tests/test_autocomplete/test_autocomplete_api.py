"""GET /api/autocomplete through FastAPI's TestClient."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from search_engine.autocomplete.autocomplete_service import AutocompleteService
from search_engine.autocomplete.router import build_autocomplete_router
from search_engine.autocomplete.trie import Trie


def make_service():
    trie = Trie()
    for word, df in [("binary", 10), ("binary-search", 8), ("binary-tree", 12), ("tree", 7)]:
        trie.insert(word, df)
    return AutocompleteService(trie, normalizer=lambda s: s.strip().lower())


def make_client(get_service):
    app = FastAPI()
    app.include_router(build_autocomplete_router(get_service))
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client():
    service = make_service()
    return make_client(lambda: service)


def test_response_format(client):
    response = client.get("/api/autocomplete", params={"q": "bin", "limit": 5})
    assert response.status_code == 200
    assert response.json() == {
        "query": "bin",
        "suggestions": ["binary-tree", "binary", "binary-search"],
    }


def test_default_limit_and_limit_respected(client):
    assert len(client.get("/api/autocomplete", params={"q": "bin", "limit": 2}).json()["suggestions"]) == 2
    assert len(client.get("/api/autocomplete", params={"q": "b"}).json()["suggestions"]) <= 5


def test_mixed_case_query_echoed_and_normalized(client):
    body = client.get("/api/autocomplete", params={"q": "TREE"}).json()
    assert body == {"query": "TREE", "suggestions": ["tree"]}


def test_empty_and_unknown_prefix(client):
    assert client.get("/api/autocomplete", params={"q": ""}).json()["suggestions"] == []
    assert client.get("/api/autocomplete", params={"q": "zzz"}).json()["suggestions"] == []


@pytest.mark.parametrize("params", [
    {}, {"q": "a", "limit": 0}, {"q": "a", "limit": -1}, {"q": "a", "limit": 51},
    {"q": "a", "limit": "x"}, {"q": "a" * 101},
])
def test_invalid_requests_return_422(client, params):
    assert client.get("/api/autocomplete", params=params).status_code == 422


def test_service_unavailable_returns_503_without_leaking(client):
    def broken():
        raise RuntimeError("/secret/path/trie.jsonl missing")

    response = make_client(broken).get("/api/autocomplete", params={"q": "a"})
    assert response.status_code == 503
    assert "secret" not in response.text and "Traceback" not in response.text


def test_unexpected_lookup_failure_returns_500_without_leaking():
    class Boom:
        def suggest(self, prefix, limit):
            raise RuntimeError("/secret/internal")

    response = make_client(lambda: Boom()).get("/api/autocomplete", params={"q": "a"})
    assert response.status_code == 500
    assert "secret" not in response.text


def test_deterministic_responses(client):
    first = client.get("/api/autocomplete", params={"q": "b"}).json()
    assert all(client.get("/api/autocomplete", params={"q": "b"}).json() == first for _ in range(3))
