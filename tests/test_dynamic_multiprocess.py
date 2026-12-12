"""Windows spawn-safe checks for shared-root dynamic state and publication."""
import json
import logging
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from search_engine.dynamic_state import DynamicStateStore
from search_engine.indexing.generation_publication import GenerationPublisher
from search_engine.indexing.delta_index import DeltaGenerationSnapshot, DeltaIndexBuilder
from search_engine.indexing.lexicon import Lexicon
from search_engine.preprocessing.pipeline import document_to_dict
from search_engine.preprocessing.submission import preprocess_submission, validate_submission
from search_engine.preprocessing.submission import prepare_submission_content
from search_engine.submission_service import DocumentSubmissionService


def _write_base(root: Path) -> None:
    root.mkdir(parents=True)
    docs = [document_to_dict(preprocess_submission(
        validate_submission({"title": "base alpha", "body": "base content"}), doc_id=5
    ))]
    path = root / "data" / "processed" / "documents.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(doc) + "\n" for doc in docs), encoding="utf-8")
    Lexicon.build(docs).save(root)


def _submit(args):
    root, payload = args
    state = DynamicStateStore(root)
    service = DocumentSubmissionService(state, GenerationPublisher(state))
    result = service.submit(payload)
    return result.status_code, result.body


def _reserve_terms(args):
    root, terms = args
    store = DynamicStateStore(root)
    return store.reserve_term_ids(terms)


def _reserve_then_exit(args):
    root, = args
    store = DynamicStateStore(root)
    prepared = prepare_submission_content(validate_submission({"title": "burn id", "body": "crash"}))
    store.claim_submission(prepared)


def _promote_then_exit(root, staging, generation_id, operation_id):
    store = DynamicStateStore(root)
    publisher = GenerationPublisher(store)
    parent = publisher.load_active()
    staged = DeltaGenerationSnapshot.load(
        root, staging, generation_id=generation_id, parent_generation=parent
    )
    import search_engine.indexing.generation_publication as publication
    import os
    original_replace = os.replace

    def replace_and_exit(source, destination):
        original_replace(source, destination)
        if Path(destination).parent == publisher.generations_directory:
            os._exit(73)

    publication.os.replace = replace_and_exit
    publisher.publish(
        staged, operation_id=operation_id,
        expected_parent_generation_id=parent.generation_id,
    )


def test_process_concurrent_distinct_and_identical_submissions(tmp_path):
    root = tmp_path / "shared"
    _write_base(root)
    payloads = [
        {"title": "parallel redfox", "body": "first process body"},
        {"title": "parallel bluejay", "body": "second process body"},
        {"title": "same process title", "body": "same process content"},
        {"title": "same process title", "body": "same process content"},
    ]
    with ProcessPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_submit, [(str(root), item) for item in payloads]))

    ids = [body["doc_id"] for _, body in outcomes]
    assert len(set(ids[:2])) == 2
    assert ids[2] == ids[3]
    state = DynamicStateStore(root)
    active = GenerationPublisher(state).load_active()
    assert len(active.document_store.doc_ids()) == 4


def test_process_concurrent_new_terms_share_consistent_ids(tmp_path):
    root = tmp_path / "shared"
    _write_base(root)
    requests = [(str(root), ["new_shared_term", "other_term"]),
                (str(root), ["new_shared_term", "third_term"])]
    with ProcessPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(_reserve_terms, requests))
    assert results[0]["new_shared_term"] == results[1]["new_shared_term"]
    assert results[0]["other_term"] != results[1]["third_term"]


def test_process_exit_after_reservation_burns_document_id(tmp_path):
    root = tmp_path / "shared"
    _write_base(root)
    with ProcessPoolExecutor(max_workers=1) as pool:
        pool.submit(_reserve_then_exit, (str(root),)).result()
    state = DynamicStateStore(root)
    service = DocumentSubmissionService(state, GenerationPublisher(state))
    result = service.submit({"title": "after crash", "body": "new allocation"})
    assert result.body["doc_id"] == 7


def test_process_exit_after_artifact_promotion_is_invisible_and_recoverable(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="search_engine.submission_service")
    root = tmp_path / "shared"
    _write_base(root)
    state = DynamicStateStore(root)
    publisher = GenerationPublisher(state)
    parent = publisher.load_active()
    claim = state.claim_submission(prepare_submission_content(
        validate_submission({"title": "promoted but hidden", "body": "recover after exit"})
    ))
    document = document_to_dict(preprocess_submission(
        validate_submission({"title": "promoted but hidden", "body": "recover after exit"}),
        doc_id=claim.document_id,
    ))
    terms = set(document["title_tokens"] + document["body_tokens"] + document["tag_tokens"])
    generation_id = "process-crash-generation"
    staged = DeltaIndexBuilder().build(
        [document], reserved_term_ids=state.reserve_term_ids(terms),
        parent_generation=parent, generation_id=generation_id,
        output_staging_directory=root / "state" / "staging" / generation_id,
    )
    context = multiprocessing.get_context("spawn")
    process = context.Process(target=_promote_then_exit, args=(
        str(root), str(staged.generation_directory), generation_id, claim.operation_id
    ))
    process.start()
    process.join(30)
    assert process.exitcode == 73
    assert publisher.active_generation_id() == "base"
    assert claim.document_id not in publisher.load_active().document_store.doc_ids()

    recovery = publisher.recover(lambda _generation_id: parent)
    assert recovery["validated_unpublished"] == (generation_id,)
    outcome = DocumentSubmissionService(state, publisher).submit(
        {"title": "promoted but hidden", "body": "recover after exit"}
    )
    assert outcome.status_code == 200
    assert claim.document_id in publisher.load_active().document_store.doc_ids()
    assert claim.operation_id in caplog.text
    assert generation_id in caplog.text
    assert "recovery succeeded" in caplog.text
