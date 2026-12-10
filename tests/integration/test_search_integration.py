r"""Opt-in end-to-end keyword-search tests using generated project data.

Run in PowerShell with:

    $env:CODEATLAS_RUN_INTEGRATION = "1"
    backend\.venv\Scripts\python.exe -m pytest tests/integration/test_search_integration.py -v
"""

import math
import os
import re
import uuid

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("CODEATLAS_RUN_INTEGRATION") != "1",
    reason="Set CODEATLAS_RUN_INTEGRATION=1 to run full-data search integration tests",
)


@pytest.fixture(scope="session")
def search_service():
    """Load the real data and index artifacts once for the test session."""
    from backend.app.api.search import build_search_service

    service = build_search_service()
    assert service.document_store.document_count > 0
    assert service.lexicon.term_to_id
    assert service.barrel_metadata.barrel_count > 0
    return service


@pytest.fixture(scope="session")
def client(search_service):
    """Use the production FastAPI app with the session-scoped real service."""
    from fastapi.testclient import TestClient

    from backend.app.api.search import get_search_service
    from backend.app.main import app

    dependency = get_search_service
    previous_override = app.dependency_overrides.get(dependency)
    app.dependency_overrides[dependency] = lambda: search_service

    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        if previous_override is None:
            app.dependency_overrides.pop(dependency, None)
        else:
            app.dependency_overrides[dependency] = previous_override


@pytest.fixture(scope="session")
def known_terms(search_service):
    """Choose frequent plain-text terms from the loaded Lexicon."""
    terms = [
        (
            search_service.lexicon.document_frequency[term_id],
            term,
        )
        for term_id, term in search_service.lexicon.id_to_term.items()
        if len(term) >= 4 and re.fullmatch(r"[a-z][a-z0-9_]*", term)
    ]
    terms.sort(key=lambda item: (-item[0], item[1]))
    assert len(terms) >= 2
    return [term for _frequency, term in terms[:2]]


def assert_result_integrity(payload, service):
    assert set(payload) == {"query", "total", "results"}
    assert payload["total"] == len(payload["results"])

    document_ids = [result["doc_id"] for result in payload["results"]]
    assert len(document_ids) == len(set(document_ids))
    for result in payload["results"]:
        assert set(result) == {"doc_id", "score", "title", "body", "tags"}
        assert isinstance(result["doc_id"], int)
        assert isinstance(result["score"], (int, float))
        assert math.isfinite(result["score"])
        assert isinstance(result["title"], str)
        assert isinstance(result["body"], str)
        assert isinstance(result["tags"], list)
        assert all(isinstance(tag, str) for tag in result["tags"])

        original = service.document_store.get(result["doc_id"])
        assert original is not None
        assert result["title"] == original["title"]
        assert result["body"] == original["body"]
        assert result["tags"] == original["tags"]


def test_successful_search_returns_actual_documents(client, search_service, known_terms):
    query = known_terms[0]

    response = client.get("/api/search", params={"q": query})

    assert response.status_code == 200
    payload = response.json()
    assert payload["query"] == query
    assert payload["total"] > 0
    assert_result_integrity(payload, search_service)


def test_multiple_term_search_preserves_rank_order(
    client, search_service, known_terms
):
    query = " ".join(known_terms)

    response = client.get("/api/search", params={"q": query})

    assert response.status_code == 200
    payload = response.json()
    assert payload["query"] == query
    assert payload["total"] > 0
    assert_result_integrity(payload, search_service)

    results = payload["results"]
    for previous, current in zip(results, results[1:]):
        assert previous["score"] >= current["score"]
        if previous["score"] == current["score"]:
            assert previous["doc_id"] <= current["doc_id"]


def test_result_limit_is_respected(client, search_service, known_terms):
    response = client.get(
        "/api/search",
        params={"q": known_terms[0], "limit": 3},
    )

    assert response.status_code == 200
    payload = response.json()
    assert len(payload["results"]) <= 3
    assert_result_integrity(payload, search_service)


def test_unknown_query_returns_empty_results(client, search_service):
    unknown_term = f"codeatlasunknown{uuid.uuid4().hex}"
    assert search_service.lexicon.get_term_id(unknown_term) is None

    response = client.get("/api/search", params={"q": unknown_term})

    assert response.status_code == 200
    assert response.json() == {
        "query": unknown_term,
        "total": 0,
        "results": [],
    }


@pytest.mark.parametrize("query", ["", " ", " \t\n "])
def test_empty_query_uses_api_validation(client, query):
    response = client.get("/api/search", params={"q": query})

    assert response.status_code == 422
