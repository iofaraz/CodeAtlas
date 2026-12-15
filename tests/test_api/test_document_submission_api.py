"""Document submission HTTP contracts and bounded request parsing."""
import asyncio
import json
import threading
from collections import Counter
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.app.api.documents import _read_bounded_body, router
from backend.app.api.search import router as search_router, get_search_service
from backend.search_engine.autocomplete.router import build_autocomplete_router
from backend.search_engine.autocomplete.autocomplete_service import GenerationAwareAutocompleteService
from backend.search_engine.dynamic_state import DynamicStateStore
from backend.search_engine.indexing.generation_publication import GenerationPublisher
from backend.search_engine.indexing.lexicon import Lexicon
from backend.search_engine.indexing.barrels import BarrelMetadata
from backend.search_engine.preprocessing.pipeline import document_to_dict
from backend.search_engine.query import LexiconLookup, QueryProcessor
from backend.search_engine.search import (
    CandidateRetriever,
    DocumentStore,
    Ranker,
    ResultHydrator,
    SearchService,
)
from backend.search_engine.preprocessing.submission import (
    MAX_REQUEST_BYTES,
    preprocess_submission,
    validate_submission,
)
from backend.search_engine.submission_service import SubmissionIndexingError


def _root(path):
    path.mkdir(parents=True)
    doc = document_to_dict(
        preprocess_submission(validate_submission({"title": "base title", "body": "base body"}), doc_id=6)
    )
    documents = path / "data" / "processed" / "documents.jsonl"
    documents.parent.mkdir(parents=True)
    documents.write_text(json.dumps(doc) + "\n", encoding="utf-8")
    Lexicon.build([doc]).save(path)
    state = DynamicStateStore(path)
    return state, GenerationPublisher(state)


@pytest.fixture
def client(tmp_path):
    state, publisher = _root(tmp_path / "root")
    app = FastAPI()
    app.state.search_service = SimpleNamespace(generation_publisher=publisher)
    app.include_router(router)
    return TestClient(app)


def test_structured_and_text_routes_return_indexed_with_semantic_pending(client):
    structured = client.post(
        "/api/documents",
        json={"title": "structured zebra", "body": "structured document body"},
    )
    text = client.post(
        "/api/documents/text",
        json={"title": "text yak", "text": "plain text body", "tags": ["python"]},
    )

    assert structured.status_code == 201
    assert text.status_code == 201
    assert structured.json()["status"] == "indexed"
    assert structured.json()["search_visibility"]["autocomplete"] == "ready"
    assert structured.json()["search_visibility"]["semantic"] == "pending_full_lsa_refresh"
    assert text.json()["doc_id"] != structured.json()["doc_id"]


def test_submission_indexing_runs_off_the_asgi_event_loop():
    from types import SimpleNamespace

    app = FastAPI()
    thread_ids = {}

    @app.middleware("http")
    async def record_event_loop_thread(request, call_next):
        thread_ids["event_loop"] = threading.get_ident()
        return await call_next(request)

    class RecordingSubmissionService:
        def submit(self, _payload, *, mode):
            thread_ids["indexing"] = threading.get_ident()
            return SimpleNamespace(
                status_code=201,
                body={"status": "indexed", "mode": mode},
            )

    app.state.submission_service = RecordingSubmissionService()
    app.include_router(router)

    response = TestClient(app).post(
        "/api/documents", json={"title": "example", "body": "content"}
    )

    assert response.status_code == 201
    assert thread_ids["indexing"] != thread_ids["event_loop"]


def test_http_errors_use_stable_error_envelopes(client):
    invalid_json = client.post(
        "/api/documents", content=b"{invalid", headers={"content-type": "application/json"}
    )
    wrong_type = client.post(
        "/api/documents", content=b"{}", headers={"content-type": "text/plain"}
    )
    missing_type = client.post("/api/documents", content=b"{}")
    invalid_field = client.post(
        "/api/documents", json={"title": "valid", "body": "body", "doc_id": 7}
    )
    too_large = client.post(
        "/api/documents",
        content=b" " * (MAX_REQUEST_BYTES + 1),
        headers={"content-type": "application/json"},
    )

    assert (invalid_json.status_code, invalid_json.json()["error"]["code"]) == (400, "invalid_json")
    assert (wrong_type.status_code, wrong_type.json()["error"]["code"]) == (415, "unsupported_media_type")
    assert (missing_type.status_code, missing_type.json()["error"]["code"]) == (415, "unsupported_media_type")
    assert (invalid_field.status_code, invalid_field.json()["error"]["code"]) == (422, "validation_error")
    assert (too_large.status_code, too_large.json()["error"]["code"]) == (413, "request_too_large")


@pytest.mark.parametrize("payload", [[], "not-an-object", 17, True, None])
@pytest.mark.parametrize("path", ["/api/documents", "/api/documents/text"])
def test_json_arrays_and_scalars_return_bad_request(client, path, payload):
    if payload is None:
        response = client.post(
            path,
            content=b"null",
            headers={"content-type": "application/json"},
        )
    else:
        response = client.post(path, json=payload)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_request_shape"


def test_idempotency_replay_and_conflict(client):
    first = client.post(
        "/api/documents",
        json={"title": "one request", "body": "some body", "idempotency_key": "key-1"},
    )
    replay = client.post(
        "/api/documents",
        json={"title": "one request", "body": "some body", "idempotency_key": "key-1"},
    )
    conflict = client.post(
        "/api/documents",
        json={"title": "another request", "body": "some body", "idempotency_key": "key-1"},
    )

    assert first.status_code == 201
    assert replay.status_code == 200
    assert replay.json()["doc_id"] == first.json()["doc_id"]
    assert (conflict.status_code, conflict.json()["error"]["code"]) == (409, "idempotency_key_reused")


def test_terminal_recovery_failure_is_not_reported_as_retryable(client, caplog):
    class FailedSubmissionService:
        def submit(self, *_args, **_kwargs):
            raise SubmissionIndexingError("failed-operation", 7, pending=False)

    client.app.state.submission_service = FailedSubmissionService()
    response = client.post(
        "/api/documents",
        json={"title": "private retry title", "body": "private retry body", "idempotency_key": "private-key"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "index_commit_failed"
    assert "new idempotency key" in response.json()["error"]["message"]
    assert "failed-operation" in caplog.text
    assert "indexing_unavailable" in caplog.text
    assert "private retry body" not in caplog.text
    assert "private-key" not in caplog.text


class _EmptyBasePostingStorage:
    def load_barrels_for_terms(self, _term_ids, _metadata):
        return {0: []}


def test_public_submission_search_and_autocomplete_workflow_is_idempotent(tmp_path):
    root = tmp_path / "workflow-root"
    _state, publisher = _root(root)
    base_lexicon = Lexicon.load(root)
    search_service = SearchService(
        query_processor=QueryProcessor(),
        lexicon_lookup=LexiconLookup(),
        candidate_retriever=CandidateRetriever(),
        ranker=Ranker(),
        result_hydrator=ResultHydrator(),
        lexicon=base_lexicon,
        barrel_storage=_EmptyBasePostingStorage(),
        barrel_metadata=BarrelMetadata(10),
        document_store=DocumentStore(root / "data" / "processed" / "documents.jsonl"),
        total_documents=1,
        generation_publisher=publisher,
    )
    autocomplete = GenerationAwareAutocompleteService(
        publisher, normalizer=QueryProcessor().normalize
    )
    app = FastAPI()
    app.state.search_service = search_service
    app.include_router(router)
    app.include_router(search_router)
    app.dependency_overrides[get_search_service] = lambda: search_service
    app.include_router(build_autocomplete_router(lambda: autocomplete))
    http = TestClient(app)
    payload = {
        "title": "uniqueapiworkflow repeatterm",
        "body": "uniqueapiworkflow repeatterm repeatterm",
    }

    submitted = http.post("/api/documents", json=payload)
    assert submitted.status_code == 201
    document_id = submitted.json()["doc_id"]
    first_search = http.get("/api/search", params={"q": "uniqueapiworkflow"})
    first_autocomplete = http.get("/api/autocomplete", params={"q": "uniqueapi"})
    assert first_search.status_code == 200
    assert [row["doc_id"] for row in first_search.json()["results"]] == [document_id]
    assert first_autocomplete.status_code == 200
    assert "uniqueapiworkflow" in first_autocomplete.json()["suggestions"]

    with publisher.capture_snapshot() as snapshot:
        term_id = snapshot.combined_lexicon.get_term_id("repeatterm")
        assert term_id is not None
        assert snapshot.combined_lexicon.get_document_frequency(term_id) == 1
        before = snapshot.load_delta_postings([term_id])[term_id]["postings"]
        assert len(before) == 1
        assert before[0]["body_tf"] == 2

    duplicate = http.post("/api/documents", json=payload)
    assert duplicate.status_code == 200
    assert duplicate.json()["doc_id"] == document_id
    assert duplicate.json()["duplicate"] is True
    assert publisher.load_active().document_store.document_count == 2
    with publisher.capture_snapshot() as snapshot:
        term_id = snapshot.combined_lexicon.get_term_id("repeatterm")
        after = snapshot.load_delta_postings([term_id])[term_id]["postings"]
        assert snapshot.combined_lexicon.get_document_frequency(term_id) == 1
        assert after == before


def test_stream_limit_rejects_missing_or_misleading_content_length():
    async def read(chunks, headers):
        queue = list(chunks)

        async def receive():
            if queue:
                body = queue.pop(0)
                return {"type": "http.request", "body": body, "more_body": bool(queue)}
            return {"type": "http.request", "body": b"", "more_body": False}

        request = Request(
            {"type": "http", "method": "POST", "path": "/", "headers": headers},
            receive,
        )
        return await _read_bounded_body(request)

    for headers in ([], [(b"content-length", b"1")]):
        with pytest.raises(OverflowError):
            asyncio.run(read([b"x" * 80_000, b"y" * (MAX_REQUEST_BYTES - 80_000 + 1)], headers))
    assert asyncio.run(read([b"{}"], [])) == b"{}"
