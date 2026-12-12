"""Document submission orchestration tests over isolated SQLite/index roots."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from search_engine.autocomplete.autocomplete_service import GenerationAwareAutocompleteService
from search_engine.indexing.barrels import (
    DEFAULT_METADATA_FILENAME,
    BarrelGenerator,
    BarrelMetadata,
    BarrelStorage,
)
from search_engine.dynamic_state import DynamicStateStore, IdempotencyConflictError
from search_engine.indexing.delta_index import DeltaGenerationSnapshot, DeltaIndexBuilder
from search_engine.indexing.forward_index import ForwardIndex
from search_engine.indexing.generation_publication import GenerationPublisher
from search_engine.indexing.inverted_index import InvertedIndex
from search_engine.indexing.lexicon import Lexicon
from search_engine.preprocessing.pipeline import document_to_dict
from search_engine.preprocessing.submission import (
    prepare_submission_content,
    preprocess_submission,
    validate_submission,
)
from search_engine.query import QueryProcessor
from search_engine.query import LexiconLookup
from search_engine.search import (
    CandidateRetriever,
    DocumentStore,
    Ranker,
    ResultHydrator,
    SearchService,
)
from search_engine.submission_service import DocumentSubmissionService
from search_engine.submission_service import SubmissionIndexingError


def _document(doc_id, title, body):
    return document_to_dict(
        preprocess_submission(validate_submission({"title": title, "body": body}), doc_id=doc_id)
    )


def _root(path):
    path.mkdir(parents=True)
    docs = [_document(5, "base alpha", "base content"), _document(12, "base beta", "more base")]
    target = path / "data" / "processed" / "documents.jsonl"
    target.parent.mkdir(parents=True)
    target.write_text("".join(json.dumps(doc) + "\n" for doc in docs), encoding="utf-8")
    Lexicon.build(docs).save(path)
    return path


@pytest.fixture
def setup_service(tmp_path):
    root = _root(tmp_path / "root")
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    service = DocumentSubmissionService(state, publisher)
    return root, state, publisher, service


def test_structured_and_text_submissions_publish_with_preprocessed_documents(setup_service):
    root, _state, publisher, service = setup_service
    structured = service.submit({"title": "Zebra topic", "body": "zebra content"})
    plain = service.submit(
        {"title": "Kappa topic", "text": "plain text body", "tags": ["Fresh Tag"]},
        mode="text",
    )

    assert structured.status_code == plain.status_code == 201
    snapshot = publisher.load_active()
    assert snapshot.document_store.get_many([structured.body["doc_id"]])[structured.body["doc_id"]]["title"] == "Zebra topic"
    stored = snapshot.document_store.get_many([plain.body["doc_id"]])[plain.body["doc_id"]]
    assert stored["body"] == "plain text body"
    assert stored["tags"] == ["fresh tag"]
    assert structured.body["search_visibility"]["keyword"] == "ready"
    assert structured.body["search_visibility"]["autocomplete"] == "ready"
    assert structured.body["search_visibility"]["semantic"] == "pending_full_lsa_refresh"

    autocomplete = GenerationAwareAutocompleteService(
        publisher, normalizer=QueryProcessor().normalize
    )
    assert "zebra" in autocomplete.suggest("ze", limit=10)
    assert "fresh tag" in autocomplete.suggest("fresh", limit=10)
    assert "fresh tag" in autocomplete.suggest("fre", limit=10)


def test_duplicate_content_and_idempotency_replay_do_not_insert_again(setup_service):
    _root_path, state, publisher, service = setup_service
    payload = {"title": "same title", "body": "same body", "idempotency_key": "req-1"}
    first = service.submit(payload)
    replay = service.submit(payload)
    duplicate = service.submit({"title": "same title", "body": "same body"})

    assert first.status_code == 201
    assert replay.status_code == 200
    assert duplicate.status_code == 200
    assert replay.body["operation_id"] == first.body["operation_id"]
    assert duplicate.body["duplicate"] is True
    assert duplicate.body["doc_id"] == first.body["doc_id"]
    assert len(publisher.load_active().document_store.doc_ids()) == 3
    assert state.high_water_marks()[0] == first.body["doc_id"]

    with pytest.raises(IdempotencyConflictError):
        service.submit({"title": "different", "body": "content", "idempotency_key": "req-1"})


def test_concurrent_identical_submissions_resolve_to_one_document(setup_service):
    _root_path, _state, publisher, service = setup_service
    payload = {"title": "parallel same", "body": "identical content"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: service.submit(payload), range(2)))

    assert {outcome.status_code for outcome in outcomes} <= {200, 201, 202}
    ids = {outcome.body["doc_id"] for outcome in outcomes}
    assert len(ids) == 1
    assert len(publisher.load_active().document_store.doc_ids()) == 3


def test_concurrent_distinct_submissions_rebase_and_both_publish(setup_service):
    _root_path, _state, publisher, service = setup_service
    payloads = [
        {"title": "parallel fox", "body": "first distinct"},
        {"title": "parallel yak", "body": "second distinct"},
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(service.submit, payloads))

    assert all(outcome.status_code == 201 for outcome in outcomes)
    docs = publisher.load_active().document_store.doc_ids()
    assert len(docs) == 4
    assert len(set(docs)) == 4


def test_stale_parent_retry_reuses_reserved_id(setup_service, monkeypatch):
    _root_path, state, publisher, service = setup_service
    original_publish = publisher.publish
    injected = False

    def publish_with_intervening_insert(staged, **kwargs):
        nonlocal injected
        if not injected:
            injected = True
            other = state.claim_submission(prepare_submission_content(
                validate_submission({"title": "intervening", "body": "different"})
            ))
            parent = publisher.load_active()
            doc = _document(other.document_id, "intervening", "different")
            terms = set(doc["title_tokens"] + doc["body_tokens"] + doc["tag_tokens"])
            staged_other = DeltaIndexBuilder().build(
                [doc], reserved_term_ids=state.reserve_term_ids(terms),
                parent_generation=parent, generation_id="intervening-generation",
                output_staging_directory=state.data_root / "state" / "staging" / "intervening-generation",
            )
            original_publish(
                staged_other, operation_id=other.operation_id,
                expected_parent_generation_id=parent.generation_id,
            )
        return original_publish(staged, **kwargs)

    monkeypatch.setattr(publisher, "publish", publish_with_intervening_insert)
    outcome = service.submit({"title": "stale submission", "body": "must rebase"})

    assert outcome.status_code == 201
    assert outcome.body["doc_id"] == 13
    assert len(publisher.load_active().document_store.doc_ids()) == 4


def test_keyword_search_sees_published_document_immediately(setup_service):
    root, _state, publisher, service = setup_service
    submitted = service.submit({"title": "rareword zebra", "body": "new searchable base content"})
    assert submitted.status_code == 201
    visible = publisher.load_active()
    term_id = visible.combined_lexicon.get_term_id("rareword")
    df_before_duplicate = visible.combined_lexicon.get_document_frequency(term_id)
    autocomplete = GenerationAwareAutocompleteService(
        publisher, normalizer=QueryProcessor().normalize
    )
    assert "rareword" in autocomplete.suggest("rare", limit=10)
    duplicate = service.submit({"title": "rareword zebra", "body": "new searchable base content"})
    assert duplicate.status_code == 200
    assert duplicate.body["duplicate"] is True
    after_duplicate = publisher.load_active()
    assert after_duplicate.combined_lexicon.get_document_frequency(term_id) == df_before_duplicate
    docs_path = root / "data" / "processed" / "documents.jsonl"
    base_docs = [json.loads(line) for line in docs_path.read_text(encoding="utf-8").splitlines()]
    lexicon = Lexicon.load(root)
    forward = ForwardIndex.build(base_docs, lexicon)
    records = [
        {"doc_id": doc_id, "terms": [entry.to_dict() for entry in entries]}
        for doc_id, entries in forward.iter_documents()
    ]
    inverted = InvertedIndex()
    inverted.build_from_forward_records(records)
    inverted.save(root)
    inverted_directory = root / "indexes" / "inverted"
    barrel_directory = root / "indexes" / "barrels"
    BarrelGenerator(
        inverted_directory / "inverted_index.jsonl", barrel_directory, 100
    ).generate()
    base_store = DocumentStore(docs_path)
    search = SearchService(
        QueryProcessor(), LexiconLookup(), CandidateRetriever(), Ranker(), ResultHydrator(),
        lexicon, BarrelStorage(barrel_directory),
        BarrelMetadata.load(barrel_directory / DEFAULT_METADATA_FILENAME),
        base_store, base_store.document_count, publisher,
    )

    results = search.search("rareword")

    assert len(results) == 1
    assert results[0].title == "rareword zebra"
    assert results[0].doc_id not in {5, 12}


def test_failed_build_is_invisible_and_idempotent_retry_reuses_id(setup_service):
    _root_path, state, publisher, service = setup_service

    class BrokenBuilder:
        def build(self, *args, **kwargs):
            raise OSError("simulated staging failure")

    service.builder = BrokenBuilder()
    payload = {"title": "retry later", "body": "pending indexed content", "idempotency_key": "retry-1"}
    with pytest.raises(SubmissionIndexingError) as failure:
        service.submit(payload)
    first_id = failure.value.document_id
    assert publisher.load_active().document_store.doc_ids() == [5, 12]
    pending = state.get_operation(failure.value.operation_id)
    assert pending.state == "pending"

    service.builder = DeltaIndexBuilder()
    replay = service.submit(payload)

    assert replay.status_code == 200
    assert replay.body["doc_id"] == first_id
    assert first_id in publisher.load_active().document_store.doc_ids()


def test_invalid_interrupted_generation_fails_once_and_releases_content_claim(
    setup_service, monkeypatch
):
    root, state, publisher, service = setup_service
    payload = {
        "title": "recover invalid artifact",
        "body": "keep reservation permanently",
        "idempotency_key": "invalid-artifact-retry",
    }
    prepared = prepare_submission_content(validate_submission(payload))
    claim = state.claim_submission(prepared)
    parent = publisher.load_active()
    document = _document(claim.document_id, payload["title"], payload["body"])
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    generation_id = "interrupted-invalid-generation"
    staged = DeltaIndexBuilder().build(
        [document],
        reserved_term_ids=state.reserve_term_ids(terms),
        parent_generation=parent,
        generation_id=generation_id,
        output_staging_directory=root / "state" / "staging" / generation_id,
    )
    original_mark = state.mark_operation_published_in_transaction
    monkeypatch.setattr(
        state,
        "mark_operation_published_in_transaction",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("simulated interruption")),
    )
    with pytest.raises(RuntimeError, match="simulated interruption"):
        publisher.publish(
            staged,
            operation_id=claim.operation_id,
            expected_parent_generation_id=parent.generation_id,
        )
    monkeypatch.setattr(state, "mark_operation_published_in_transaction", original_mark)
    artifact = (
        publisher.generations_directory
        / generation_id
        / "data"
        / "processed"
        / "documents.jsonl"
    )
    artifact.write_text("corrupt artifact\n", encoding="utf-8")

    with pytest.raises(SubmissionIndexingError) as first_failure:
        service.submit(payload)
    assert first_failure.value.pending is False
    failed = state.get_operation(claim.operation_id)
    assert failed.state == "failed"
    assert failed.document_id == claim.document_id
    assert publisher.active_generation_id() == parent.generation_id
    assert claim.document_id not in publisher.load_active().document_store.doc_ids()

    generation = state._connect()
    try:
        record = generation.execute(
            "SELECT status,operation_id,retired_at FROM generations WHERE generation_id=?",
            (generation_id,),
        ).fetchone()
        assert record["status"] == "retired"
        assert record["operation_id"] is None
        assert record["retired_at"] is not None
    finally:
        generation.close()

    with pytest.raises(SubmissionIndexingError) as repeated:
        service.submit(payload)
    assert repeated.value.pending is False
    assert state.high_water_marks()[0] == claim.document_id

    # A new operation may retry the content, but the failed operation's ID is burned.
    retried = service.submit({"title": payload["title"], "body": payload["body"]})
    assert retried.status_code == 201
    assert retried.body["doc_id"] == claim.document_id + 1


def test_operation_already_being_processed_returns_202(setup_service):
    _root_path, state, _publisher, service = setup_service
    payload = {"title": "worker owns this", "body": "one processing lease"}
    from search_engine.preprocessing.submission import prepare_submission_content

    prepared = prepare_submission_content(validate_submission(payload))
    claim = state.claim_submission(prepared)
    with state.operation_worker(claim.operation_id) as acquired:
        assert acquired
        outcome = service.submit(payload)

    assert outcome.status_code == 202
    assert outcome.body["operation_id"] == claim.operation_id
