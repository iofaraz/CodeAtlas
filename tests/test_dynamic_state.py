"""Focused tests for the durable Phase 8 allocator state."""

import json
import multiprocessing
import os
import sqlite3
from pathlib import Path

import pytest

from search_engine.dynamic_state import (
    BaseIdentityMismatchError,
    DynamicStateError,
    DynamicStateStore,
    IdempotencyConflictError,
    InvalidStateInputError,
    StateDatabaseCorruptError,
    StateDatabaseMissingError,
)
from search_engine.indexing.lexicon import Lexicon
from search_engine.preprocessing.pipeline import document_to_dict
from search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)


def _make_root(root: Path, *, doc_id: int = 9) -> Path:
    document = document_to_dict(
        preprocess_submission(
            validate_submission({"title": "Base alpha", "body": "Corpus body"}),
            doc_id=doc_id,
        )
    )
    documents_path = root / "data" / "processed" / "documents.jsonl"
    documents_path.parent.mkdir(parents=True)
    documents_path.write_text(json.dumps(document, ensure_ascii=False) + "\n", encoding="utf-8")
    Lexicon.build([document]).save(root)
    return root


def _prepared(title: str = "A new title", body: str = "A new body", *, key=None):
    submission = validate_submission(
        {"title": title, "body": body, **({"idempotency_key": key} if key else {})}
    )
    return prepare_submission_content(submission)


def _reserve_document_process(root: str, title: str, body: str, output):
    store = DynamicStateStore(root)
    output.put(store.claim_submission(_prepared(title, body)).document_id)


def _reserve_term_process(root: str, term: str, output):
    store = DynamicStateStore(root)
    output.put(store.reserve_term_ids([term])[term.lower()])


def _claim_then_exit(root: str):
    DynamicStateStore(root).claim_submission(_prepared("Crash persisted", "Reserved"))
    os._exit(0)


def _spawn_reservations(target, arguments, count=4):
    context = multiprocessing.get_context("spawn")
    output = context.Queue()
    processes = [context.Process(target=target, args=(*arguments, output)) for _ in range(count)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
        assert process.exitcode == 0
    values = [output.get(timeout=5) for _ in processes]
    output.close()
    return values


def test_bootstrap_uses_existing_document_and_lexicon_maxima(tmp_path):
    root = _make_root(tmp_path / "root")
    store = DynamicStateStore(root)

    assert store.high_water_marks() == (9, 4)
    connection = store._connect()
    assert connection.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert connection.execute("PRAGMA synchronous").fetchone()[0] == 2
    connection.close()
    assert store.reserve_term_ids(["zed", "Alpha", "middle"]) == {
        "alpha": 1,
        "middle": 5,
        "zed": 6,
    }
    assert store.get_allocated_term_id("zEd") == 6


def test_document_ids_are_monotonic_burned_and_persist_across_reopen(tmp_path):
    root = _make_root(tmp_path / "root")
    first_store = DynamicStateStore(root)
    first = first_store.claim_submission(_prepared())
    failed = first_store.fail_operation(first.operation_id, {"error": "injected"})
    second_store = DynamicStateStore(root)
    second = second_store.claim_submission(_prepared("Another", "Different"))

    assert failed.state == "failed"
    assert first.document_id == 10
    assert second.document_id == 11
    assert second_store.high_water_marks()[0] == 11


def test_same_idempotency_key_replays_operation_and_conflicts_on_request_change(tmp_path):
    store = DynamicStateStore(_make_root(tmp_path / "root"))
    first = store.claim_submission(_prepared(key="retry-1"))
    replay = store.claim_submission(_prepared(key="retry-1"))

    assert replay.operation_id == first.operation_id
    assert replay.document_id == first.document_id
    assert replay.replayed
    with pytest.raises(IdempotencyConflictError):
        store.claim_submission(_prepared("Changed title", "A new body", key="retry-1"))


def test_duplicate_content_does_not_reserve_another_document_id(tmp_path):
    store = DynamicStateStore(_make_root(tmp_path / "root"))
    one = store.claim_submission(_prepared("Same", "Body"))
    two = store.claim_submission(_prepared("Same", "Body", key="second-key"))
    metadata_only = prepare_submission_content(
        validate_submission(
            {"title": "Same", "body": "Body", "metadata": {"score": 17}}
        )
    )
    three = store.claim_submission(metadata_only)

    assert two.operation_id == one.operation_id
    assert two.document_id == one.document_id
    assert three.state == "pending"
    assert three.duplicate
    assert three.document_id == one.document_id
    assert store.high_water_marks()[0] == 10


def test_base_corpus_duplicate_returns_existing_id_without_reservation(tmp_path):
    root = _make_root(tmp_path / "root")
    store = DynamicStateStore(root)
    duplicate = store.claim_submission(_prepared("Base alpha", "Corpus body"))

    assert duplicate.state == "duplicate"
    assert duplicate.document_id == 9
    assert store.high_water_marks()[0] == 9


def test_publication_state_helper_joins_callers_sqlite_transaction(tmp_path):
    store = DynamicStateStore(_make_root(tmp_path / "root"))
    claim = store.claim_submission(_prepared())

    connection = store._transaction()
    store.mark_operation_published_in_transaction(
        connection, claim.operation_id, {"status": "indexed", "doc_id": claim.document_id}
    )
    store._rollback_close(connection)
    assert store.get_operation(claim.operation_id).state == "pending"

    connection = store._transaction()
    store.mark_operation_published_in_transaction(
        connection, claim.operation_id, {"status": "indexed", "doc_id": claim.document_id}
    )
    store._commit_close(connection)
    assert store.get_operation(claim.operation_id).state == "published"
    assert store.claim_submission(_prepared()).state == "duplicate"


def test_same_term_concurrent_processes_receive_one_id(tmp_path):
    root = str(_make_root(tmp_path / "root"))
    values = _spawn_reservations(_reserve_term_process, (root, "newterm"))

    assert values == [5, 5, 5, 5]
    assert DynamicStateStore(root).high_water_marks()[1] == 5


def test_document_ids_are_unique_across_concurrent_processes(tmp_path):
    root = str(_make_root(tmp_path / "root"))
    context = multiprocessing.get_context("spawn")
    output = context.Queue()
    processes = [
        context.Process(
            target=_reserve_document_process,
            args=(root, f"title-{index}", f"body-{index}", output),
        )
        for index in range(5)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(30)
        assert process.exitcode == 0
    ids = [output.get(timeout=5) for _ in processes]

    assert sorted(ids) == [10, 11, 12, 13, 14]


def test_committed_reservation_survives_abrupt_process_exit(tmp_path):
    root = str(_make_root(tmp_path / "root"))
    process = multiprocessing.get_context("spawn").Process(
        target=_claim_then_exit, args=(root,)
    )
    process.start()
    process.join(30)
    assert process.exitcode == 0

    next_claim = DynamicStateStore(root).claim_submission(_prepared("After", "Restart"))
    assert next_claim.document_id == 11


def test_concurrent_duplicate_submissions_resolve_to_one_operation(tmp_path):
    root = str(_make_root(tmp_path / "root"))
    values = _spawn_reservations(
        _reserve_document_process, (root, "same title", "same body")
    )

    assert values == [10, 10, 10, 10]
    assert DynamicStateStore(root).high_water_marks()[0] == 10


def test_database_rollback_does_not_leave_partial_operation_or_consume_id(tmp_path):
    root = _make_root(tmp_path / "root")
    store = DynamicStateStore(root)
    connection = sqlite3.connect(store.database_path)
    connection.execute(
        "CREATE TRIGGER reject_reservation BEFORE INSERT ON document_reservations "
        "BEGIN SELECT RAISE(ABORT, 'injected failure'); END"
    )
    connection.commit()
    connection.close()

    with pytest.raises(sqlite3.IntegrityError):
        store.claim_submission(_prepared())
    assert store.high_water_marks()[0] == 9
    connection = sqlite3.connect(store.database_path)
    assert connection.execute("SELECT COUNT(*) FROM operations").fetchone()[0] == 0
    connection.close()


def test_missing_database_after_initialization_fails_closed(tmp_path):
    root = _make_root(tmp_path / "root")
    store = DynamicStateStore(root)
    store.database_path.unlink()

    with pytest.raises(StateDatabaseMissingError):
        DynamicStateStore(root)


def test_corrupt_database_fails_closed(tmp_path):
    root = _make_root(tmp_path / "root")
    store = DynamicStateStore(root)
    store.database_path.write_bytes(b"not a sqlite database")

    with pytest.raises(StateDatabaseCorruptError):
        DynamicStateStore(root)


def test_base_identity_mismatch_fails_closed(tmp_path):
    root = _make_root(tmp_path / "root")
    DynamicStateStore(root)
    document = document_to_dict(
        preprocess_submission(
            validate_submission({"title": "Base alpha", "body": "changed corpus"}),
            doc_id=9,
        )
    )
    corpus = root / "data" / "processed" / "documents.jsonl"
    corpus.write_text(json.dumps(document) + "\n", encoding="utf-8")
    Lexicon.build([document]).save(root)

    with pytest.raises(BaseIdentityMismatchError):
        DynamicStateStore(root)


def test_bootstrap_rejects_valid_lexicon_with_incorrect_document_frequency(tmp_path):
    root = _make_root(tmp_path / "root")
    lexicon = Lexicon.load(root)
    term_id = lexicon.get_term_id("corpus")
    assert term_id is not None
    lexicon.document_frequency[term_id] = 2
    lexicon.save(root)

    with pytest.raises(DynamicStateError, match="document frequency"):
        DynamicStateStore(root)
    assert not (root / "state" / "dynamic-content.sqlite3").exists()


def test_bootstrap_rejects_valid_lexicon_missing_corpus_terms(tmp_path):
    root = _make_root(tmp_path / "root")
    unrelated = document_to_dict(
        preprocess_submission(
            validate_submission({"title": "other vocabulary", "body": "unrelated text"}),
            doc_id=10,
        )
    )
    Lexicon.build([unrelated]).save(root)

    with pytest.raises(DynamicStateError, match="absent from base Lexicon"):
        DynamicStateStore(root)
    assert not (root / "state" / "dynamic-content.sqlite3").exists()


def test_bootstrap_rejects_corpus_token_fields_inconsistent_with_text(tmp_path):
    root = _make_root(tmp_path / "root")
    corpus = root / "data" / "processed" / "documents.jsonl"
    document = json.loads(corpus.read_text(encoding="utf-8"))
    document["body_tokens"] = ["different", "tokens"]
    corpus.write_text(json.dumps(document) + "\n", encoding="utf-8")
    Lexicon.build([document]).save(root)

    with pytest.raises(DynamicStateError, match="body_tokens do not match body"):
        DynamicStateStore(root)


def test_invalid_reservation_inputs_are_rejected(tmp_path):
    store = DynamicStateStore(_make_root(tmp_path / "root"))

    with pytest.raises(InvalidStateInputError):
        store.reserve_term_ids(["valid", " "])
    with pytest.raises(InvalidStateInputError):
        store.reserve_term_ids([True])
