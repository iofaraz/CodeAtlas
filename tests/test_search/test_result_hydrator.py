"""Tests for Phase 5 ranked-result hydration."""

import json

import pytest

from backend.search_engine.preprocessing.document import Document
from backend.search_engine.preprocessing.pipeline import document_to_dict
from backend.search_engine.search import (
    DocumentStore,
    MalformedDocumentError,
    MissingDocumentError,
    RankedDocument,
    ResultHydrator,
    SearchResult,
)


def write_documents(path, documents):
    path.write_text(
        "".join(json.dumps(document) + "\n" for document in documents),
        encoding="utf-8",
    )


def document_record(doc_id, **overrides):
    document = {
        "doc_id": doc_id,
        "title": f"Title {doc_id}",
        "body": f"Body {doc_id}",
        "tags": ["python", "search"],
        "extra": {"unchanged": True},
    }
    document.update(overrides)
    return document


@pytest.fixture
def hydrator():
    return ResultHydrator()


def make_store(tmp_path, documents):
    path = tmp_path / "documents.jsonl"
    write_documents(path, documents)
    return DocumentStore(path)


def test_hydrates_multiple_documents_and_preserves_ranking_order(
    hydrator, tmp_path, monkeypatch
):
    store = make_store(tmp_path, [document_record(2), document_record(8)])
    ranked = [RankedDocument(8, 4.25), RankedDocument(2, 1.5)]
    get_many = store.get_many
    requested_ids = []

    def record_get_many(doc_ids):
        requested_ids.extend(doc_ids)
        return get_many(doc_ids)

    monkeypatch.setattr(store, "get_many", record_get_many)

    results = hydrator.hydrate(ranked, store)

    assert requested_ids == [8, 2]
    assert results == [
        SearchResult(
            doc_id=8,
            score=4.25,
            title="Title 8",
            body="Body 8",
            tags=["python", "search"],
        ),
        SearchResult(
            doc_id=2,
            score=1.5,
            title="Title 2",
            body="Body 2",
            tags=["python", "search"],
        ),
    ]


def test_hydrates_empty_ranked_input(hydrator, tmp_path, monkeypatch):
    store = make_store(tmp_path, [])

    def unexpected_get_many(_doc_ids):
        pytest.fail("get_many should not be called for empty ranked input")

    monkeypatch.setattr(store, "get_many", unexpected_get_many)

    assert hydrator.hydrate([], store) == []


def test_missing_ranked_document_raises_dedicated_error(hydrator, tmp_path):
    store = make_store(tmp_path, [])

    with pytest.raises(MissingDocumentError, match="42") as exc_info:
        hydrator.hydrate([RankedDocument(42, 3.0)], store)

    assert exc_info.value.doc_id == 42


@pytest.mark.parametrize("field", ["doc_id", "title", "body", "tags"])
def test_missing_required_fields_raise_clear_error(hydrator, tmp_path, field):
    store = make_store(tmp_path, [document_record(1)])
    del store.get(1)[field]

    with pytest.raises(MalformedDocumentError, match=field):
        hydrator.hydrate([RankedDocument(1, 1.0)], store)


@pytest.mark.parametrize(
    "field, value",
    [
        ("doc_id", True),
        ("doc_id", 0),
        ("doc_id", "1"),
        ("title", 5),
        ("body", None),
        ("tags", "python"),
        ("tags", ["python", 3]),
    ],
)
def test_invalid_document_field_types_raise_clear_errors(
    hydrator, tmp_path, field, value
):
    store = make_store(tmp_path, [document_record(1)])
    store.get(1)[field] = value

    with pytest.raises(MalformedDocumentError, match=field):
        hydrator.hydrate([RankedDocument(1, 1.0)], store)


def test_tags_are_hydrated_as_a_list_of_strings(hydrator, tmp_path):
    store = make_store(tmp_path, [document_record(1, tags=["C++", "algorithms"])])

    result = hydrator.hydrate([RankedDocument(1, 0.75)], store)[0]

    assert result.tags == ["C++", "algorithms"]


def test_hydrates_actual_phase_two_serialized_document(hydrator, tmp_path):
    document = Document(
        doc_id=7,
        title="A serialized title",
        body="A serialized body",
        tags=["python", "jsonl"],
    )
    serialized_document = document_to_dict(document)
    assert "source" not in serialized_document
    store = make_store(tmp_path, [serialized_document])

    result = hydrator.hydrate([RankedDocument(7, 2.5)], store)

    assert result == [
        SearchResult(
            doc_id=7,
            score=2.5,
            title="A serialized title",
            body="A serialized body",
            tags=["python", "jsonl"],
        )
    ]


def test_hydration_does_not_modify_or_alias_stored_documents(hydrator, tmp_path):
    document = document_record(1)
    store = make_store(tmp_path, [document])
    stored_document = store.get(1)
    original = json.loads(json.dumps(stored_document))

    result = hydrator.hydrate([RankedDocument(1, 2.0)], store)[0]
    result.tags.append("changed")

    assert stored_document == original


def test_hydrate_rejects_invalid_input_types(hydrator, tmp_path):
    store = make_store(tmp_path, [])

    with pytest.raises(TypeError):
        hydrator.hydrate(None, store)
    with pytest.raises(TypeError):
        hydrator.hydrate(["not ranked"], store)
    with pytest.raises(TypeError):
        hydrator.hydrate([], object())
