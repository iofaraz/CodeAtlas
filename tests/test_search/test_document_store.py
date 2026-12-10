"""Tests for Phase 5 document storage and lookup."""

import json

import pytest

from backend.search_engine.search import DocumentStore


def write_documents(path, documents):
    path.write_text(
        "".join(json.dumps(document) + "\n" for document in documents),
        encoding="utf-8",
    )


def test_loads_multiple_documents_and_preserves_every_field(tmp_path):
    records = [
        {
            "doc_id": 1,
            "title": "Original Title",
            "tags": ["Python", "Search"],
            "metadata": {"views": 12, "accepted": None},
        },
        {"doc_id": 2, "arbitrary": [True, 3.5, "value"]},
    ]
    path = tmp_path / "documents.jsonl"
    write_documents(path, records)

    store = DocumentStore(path)

    assert store.document_count == 2
    assert store.get(1) == records[0]
    assert store.get(2) == records[1]


def test_get_returns_none_for_missing_document(tmp_path):
    path = tmp_path / "documents.jsonl"
    write_documents(path, [{"doc_id": 1}])
    store = DocumentStore(path)

    assert store.get(10) is None


def test_get_many_preserves_requested_order_and_skips_missing_ids(tmp_path):
    path = tmp_path / "documents.jsonl"
    write_documents(path, [{"doc_id": 1}, {"doc_id": 2}, {"doc_id": 3}])
    store = DocumentStore(path)

    assert store.get_many([3, 10, 1]) == [
        {"doc_id": 3},
        {"doc_id": 1},
    ]


def test_get_many_returns_each_document_once(tmp_path):
    path = tmp_path / "documents.jsonl"
    write_documents(path, [{"doc_id": 1}, {"doc_id": 2}])
    store = DocumentStore(path)

    assert store.get_many([2, 1, 2, 3, 1]) == [
        {"doc_id": 2},
        {"doc_id": 1},
    ]


def test_empty_document_file_has_zero_documents(tmp_path):
    path = tmp_path / "documents.jsonl"
    path.write_text("", encoding="utf-8")

    store = DocumentStore(path)

    assert store.document_count == 0
    assert store.get_many([]) == []


def test_rejects_duplicate_document_ids_with_line_context(tmp_path):
    path = tmp_path / "documents.jsonl"
    write_documents(path, [{"doc_id": 2}, {"doc_id": 2}])

    with pytest.raises(ValueError, match=r":2: duplicate doc_id 2"):
        DocumentStore(path)


@pytest.mark.parametrize(
    "doc_id",
    [
        pytest.param(True, id="boolean"),
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
        pytest.param(1.5, id="non-integer"),
        pytest.param("1", id="string"),
    ],
)
def test_rejects_invalid_document_ids_in_source(tmp_path, doc_id):
    path = tmp_path / "documents.jsonl"
    write_documents(path, [{"doc_id": doc_id}])

    with pytest.raises(ValueError, match=r":1: doc_id"):
        DocumentStore(path)


def test_rejects_malformed_json_with_source_line_context(tmp_path):
    path = tmp_path / "documents.jsonl"
    path.write_text('{"doc_id": 1}\n{"doc_id":\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r"documents\.jsonl:2: malformed JSON"):
        DocumentStore(path)


@pytest.mark.parametrize("record", [["not", "an", "object"], None, 42])
def test_rejects_non_object_json_records(tmp_path, record):
    path = tmp_path / "documents.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"documents\.jsonl:1: JSON record must be an object"):
        DocumentStore(path)


def test_missing_file_raises_clear_exception(tmp_path):
    path = tmp_path / "missing.jsonl"

    with pytest.raises(FileNotFoundError, match="missing.jsonl"):
        DocumentStore(path)


@pytest.mark.parametrize(
    "doc_id",
    [
        pytest.param(True, id="boolean"),
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
        pytest.param(1.5, id="non-integer"),
        pytest.param("1", id="string"),
        pytest.param(None, id="none"),
    ],
)
def test_get_rejects_invalid_lookup_ids(tmp_path, doc_id):
    path = tmp_path / "documents.jsonl"
    path.write_text("", encoding="utf-8")
    store = DocumentStore(path)

    with pytest.raises(ValueError):
        store.get(doc_id)


def test_get_many_rejects_invalid_lookup_ids(tmp_path):
    path = tmp_path / "documents.jsonl"
    path.write_text("", encoding="utf-8")
    store = DocumentStore(path)

    with pytest.raises(ValueError, match="positive integer"):
        store.get_many([1, 0])


def test_document_count_property_is_read_only(tmp_path):
    path = tmp_path / "documents.jsonl"
    write_documents(path, [{"doc_id": 1}])
    store = DocumentStore(path)

    with pytest.raises(AttributeError):
        store.document_count = 0


def test_directory_path_raises_clear_read_error(tmp_path):
    with pytest.raises(
        OSError, match="Cannot read documents JSONL file"
    ) as exc_info:
        DocumentStore(tmp_path)
    assert str(tmp_path) in str(exc_info.value)
