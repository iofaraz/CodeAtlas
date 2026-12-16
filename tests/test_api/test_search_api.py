"""Tests for the keyword search API endpoint."""

import asyncio
import json
from dataclasses import dataclass
from unittest.mock import Mock
from urllib.parse import urlencode

import pytest

from backend.app.api import search as search_api
from backend.app.main import app
from backend.app.api.search import get_search_service
from backend.search_engine.search import SearchResult


@dataclass
class APIResponse:
    status_code: int
    content: bytes

    @property
    def text(self):
        return self.content.decode("utf-8")

    def json(self):
        return json.loads(self.content)


class ASGITestClient:
    """Issue lightweight HTTP requests without an external test client."""

    def get(self, path, params=None):
        query_string = urlencode(params or {}).encode("utf-8")
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": query_string,
            "root_path": "",
            "headers": [(b"host", b"testserver")],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        }
        messages = []
        request_sent = False

        async def receive():
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {
                    "type": "http.request",
                    "body": b"",
                    "more_body": False,
                }
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        async def invoke():
            try:
                await app(scope, receive, send)
            except Exception:
                if not any(
                    message["type"] == "http.response.start"
                    for message in messages
                ):
                    raise

        asyncio.run(invoke())
        response_start = next(
            message for message in messages if message["type"] == "http.response.start"
        )
        response_body = b"".join(
            message.get("body", b"")
            for message in messages
            if message["type"] == "http.response.body"
        )
        return APIResponse(response_start["status"], response_body)


@pytest.fixture
def search_service():
    service = Mock()
    app.dependency_overrides[get_search_service] = lambda: service
    yield service
    app.dependency_overrides.pop(get_search_service, None)


@pytest.fixture
def client():
    return ASGITestClient()


def test_search_returns_expected_response_fields_and_types(client, search_service):
    search_service.search.return_value = [
        SearchResult(11, 4.25, "First result", "First body", ["trees", "binary-tree"]),
        SearchResult(4, 3.5, "Second result", "Second body", ["algorithms"]),
    ]

    response = client.get(
        "/api/search",
        params={"q": "binary tree", "limit": 10},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload == {
        "query": "binary tree",
        "total": 2,
        "results": [
            {
                "doc_id": 11,
                "score": 4.25,
                "title": "First result",
                "body": "First body",
                "tags": ["trees", "binary-tree"],
            },
            {
                "doc_id": 4,
                "score": 3.5,
                "title": "Second result",
                "body": "Second body",
                "tags": ["algorithms"],
            },
        ],
    }
    assert set(payload) == {"query", "total", "results"}
    assert set(payload["results"][0]) == {
        "doc_id",
        "score",
        "title",
        "body",
        "tags",
    }
    assert isinstance(payload["results"][0]["doc_id"], int)
    assert isinstance(payload["results"][0]["score"], float)
    assert isinstance(payload["results"][0]["title"], str)
    assert isinstance(payload["results"][0]["body"], str)
    assert isinstance(payload["results"][0]["tags"], list)
    search_service.search.assert_called_once_with("binary tree", 10)


def test_search_exposes_direct_author_profile_url(client, search_service):
    search_service.search.return_value = [
        SearchResult(
            17, 4.25, "Question", "Body", [],
            source_url="https://cs.stackexchange.com/questions/17",
            author_display_name="Ada",
            author_profile_url="https://cs.stackexchange.com/users/123",
        )
    ]

    response = client.get("/api/search", params={"q": "question"})

    assert response.status_code == 200
    result = response.json()["results"][0]
    assert result["source_url"] == "https://cs.stackexchange.com/questions/17"
    assert result["author_display_name"] == "Ada"
    assert result["author_profile_url"] == "https://cs.stackexchange.com/users/123"


def test_search_returns_empty_results_when_no_documents_match(client, search_service):
    search_service.search.return_value = []

    response = client.get("/api/search", params={"q": "no matching terms"})

    assert response.status_code == 200
    assert response.json() == {
        "query": "no matching terms",
        "total": 0,
        "results": [],
    }
    search_service.search.assert_called_once_with("no matching terms", 10)


def test_missing_query_returns_422_without_searching(client, search_service):
    response = client.get("/api/search")

    assert response.status_code == 422
    search_service.search.assert_not_called()


@pytest.mark.parametrize("query", ["", " ", " \t\n "])
def test_empty_or_whitespace_query_returns_422(client, search_service, query):
    response = client.get("/api/search", params={"q": query})

    assert response.status_code == 422
    search_service.search.assert_not_called()


@pytest.mark.parametrize("limit", ["0", "-1", "not-an-int", "1.5", "true"])
def test_invalid_limit_returns_422(client, search_service, limit):
    response = client.get("/api/search", params={"q": "binary tree", "limit": limit})

    assert response.status_code == 422
    search_service.search.assert_not_called()


def test_negative_offset_returns_422_without_searching(client, search_service):
    response = client.get("/api/search", params={"q": "binary tree", "offset": -1})

    assert response.status_code == 422
    search_service.search.assert_not_called()


def test_search_endpoint_returns_total_and_passes_offset_for_search_service():
    from backend.search_engine.search import SearchPageResult, SearchResult, SearchService

    service = Mock(spec=SearchService)
    service.search_page.return_value = SearchPageResult(
        results=[
            SearchResult(
                doc_id=11,
                score=1.5,
                title="Balanced tree",
                body="Tree details",
                tags=["trees"],
            )
        ],
        total=25,
    )
    app.dependency_overrides[get_search_service] = lambda: service
    try:
        response = ASGITestClient().get(
            "/api/search", params={"q": "tree", "limit": 10, "offset": 10}
        )
    finally:
        app.dependency_overrides.pop(get_search_service, None)

    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 25
    assert [item["doc_id"] for item in payload["results"]] == [11]
    service.search_page.assert_called_once_with("tree", 10, 10)


def test_search_service_failure_returns_generic_500_without_traceback(
    search_service,
):
    search_service.search.side_effect = RuntimeError("private internal details")

    response = ASGITestClient().get(
        "/api/search", params={"q": "binary tree"}
    )

    assert response.status_code == 500
    assert "private internal details" not in response.text
    assert "Traceback" not in response.text


def test_search_service_is_initialized_once_and_cached(monkeypatch):
    service = Mock()
    service.search.return_value = []
    factory = Mock(return_value=service)
    monkeypatch.setattr(search_api, "build_search_service", factory)
    previous_service = app.state.search_service
    app.state.search_service = None
    app.dependency_overrides.pop(get_search_service, None)

    try:
        test_client = ASGITestClient()
        first = test_client.get("/api/search", params={"q": "first"})
        second = test_client.get("/api/search", params={"q": "second"})
    finally:
        app.state.search_service = previous_service

    assert first.status_code == second.status_code == 200
    factory.assert_called_once_with()
    assert service.search.call_count == 2
